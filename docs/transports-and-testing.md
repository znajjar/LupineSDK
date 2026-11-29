# Transports & Testing Guide

Lupine separates camera protocol logic from OS USB I/O behind the `PTPTransport` abstract base class (`lupine.transport.base`).

---

## Transport Discovery & Auto-Selection (`lupine.transport`)

All cross-platform helpers dispatch automatically based on `sys.platform`:

```python
from lupine import (
    default_transport,
    list_devices,
    find_sony_cameras,
    find_sony_camera,
    DeviceInfo,
)
```

| Function | Signature | Behavior |
| :--- | :--- | :--- |
| `list_devices` | `() -> list[DeviceInfo]` | Windows → `list_wpd_devices()`; Linux/macOS → `list_usb_devices()` |
| `find_sony_cameras` | `(vid: str = "054c", pid: str \| None = None, name_contains: str \| None = None) -> list[DeviceInfo]` | Filters connected devices by USB VID (default Sony `054c`), optional PID, and optional substring match on `friendly_name` |
| `find_sony_camera` | `(vid: str = "054c", pid: str \| None = None, name_contains: str \| None = None) -> DeviceInfo \| None` | Returns the first match or `None` |
| `default_transport` | `(device_id: str \| None = None) -> PTPTransport` | Windows → `WPDPTPTransport(device_id=device_id)`; elsewhere → `USBPTPTransport(device_id=device_id)` |

### `DeviceInfo`

```python
@dataclass
class DeviceInfo:
    device_id: str      # OS-specific identifier (WPD PnP path or "usb:<vid>:<pid>:bus<BBB>:addr<AAA>")
    friendly_name: str  # e.g. "ILCE-7M3"
    manufacturer: str   # e.g. "Sony Corporation"
    description: str    # e.g. "ILCE-7M3"
```
`WPDDeviceInfo` is a legacy alias for `DeviceInfo`.

---

## `PTPTransport` Abstract Contract (`lupine.transport.base`)

Every transport implements `PTPTransport` and supports the context manager protocol (`with transport:` calls `open()` / `close()`):

```python
class PTPTransport(ABC):
    device_info: DeviceInfo

    @property
    def is_open(self) -> bool: ...
    def open(self) -> None: ...
    def close(self) -> None: ...

    def send_command(self, opcode: int, op_params: Sequence[int] = ()) -> tuple[int, list[int]]: ...
    def read_command(self, opcode: int, op_params: Sequence[int] = ()) -> tuple[int, bytes, list[int]]: ...
    def write_command(self, opcode: int, data: bytes, op_params: Sequence[int] = ()) -> tuple[int, list[int]]: ...

    def get_supported_vendor_opcodes(self) -> list[int]: ...
    def get_device_metadata(self) -> dict[str, str]: ...

    # Optional async event hooks
    def subscribe_events(self, callback: EventCallback) -> Any: ...       # default raises NotImplementedError
    def unsubscribe_events(self, token: Any) -> None: ...
    def pump_events(self, timeout: float = 0.05) -> None: ...
```

Return conventions:
- `send_command` → `(response_code, response_params)`
- `read_command` → `(response_code, payload_bytes, response_params)`
- `write_command` → `(response_code, response_params)`

---

## Windows Transport: `WPDPTPTransport` (`lupine.transport.wpd`)

Uses Windows' built-in **Windows Portable Devices** COM API (`PortableDeviceApi.dll` / `PortableDeviceTypes.dll`) over the stock `wpdmtp.inf` driver via `comtypes` — no Zadig / WinUSB driver replacement is needed.

### Constructor & Platform Functions

```python
WPDPTPTransport(device_id: str | None = None, client_name: str = "LupineSDK")
list_wpd_devices() -> list[DeviceInfo]
decode_wpd_event_guid(
    guid_str: str,
    params: Sequence[int] = (),
    timestamp: float | None = None,
    source: str = "wpd",
) -> CameraEvent
```
- If `device_id` is `None`, auto-discovers the first Sony WPD device (`vid_054c`), raising `DeviceNotFoundError` if none is attached.
- Lazy-loads COM type libraries only when used, allowing pure-protocol and mock tests to import `lupine` cleanly on non-Windows platforms.

### Implementation Guarantees & Invariants

- **Thread safety & COM apartments:** All COM operations are serialized with an `RLock`. Initializes COM as MTA (`COINIT_MULTITHREADED`) via `sys.coinit_flags = 0` when `comtypes` has not been imported yet, while tolerating threads already initialized as STA (`RPC_E_CHANGED_MODE`). Uses `PortableDeviceFTM` (Free-Threaded Marshaler) so the handle can be shared across threads (e.g. MJPEG server / `EventMonitor`).
- **MTP Extension pass-through:** Executes raw PTP opcodes using WPD `MTP_EXT` command IDs `11..17` (`GET_SUPPORTED_VENDOR_OPCODES`, `EXECUTE_COMMAND_WITHOUT_DATA_PHASE`, `EXECUTE_COMMAND_WITH_DATA_TO_READ`, `EXECUTE_COMMAND_WITH_DATA_TO_WRITE`, `READ_DATA`, `WRITE_DATA`, `END_DATA_TRANSFER`).
- **`OPTIMAL_TRANSFER_BUFFER_SIZE` invariant:** Strictly respects the driver's reported `WPD_PROPERTY_MTP_EXT_OPTIMAL_TRANSFER_BUFFER_SIZE` (falling back to `262144` bytes only if absent). Overriding this upward crashes Windows' `WUDFHost.exe` with `HRESULT 0x802A0002`.
- **Memory safety:** Always frees COM-allocated read buffers via `ole32.CoTaskMemFree` and sends `CMD_MTP_EXT_END_DATA_TRANSFER` in `finally`.
- **Disconnect HRESULT translation:** Translates `0x802A0002`, `0x80070141`, `0x8007001F`, `0x8007048F`, and `0x800700AA` into `DisconnectedError`.
- **Async push events (`IPortableDevice::Advise`):** Retains strong references to Python COM sink instances until `unsubscribe_events()` or `close()`. Decodes standard WPD event GUIDs (`WPD_EVENT_DEVICE_REMOVED`, `WPD_EVENT_OBJECT_ADDED`, `WPD_EVENT_OBJECT_REMOVED`) and Windows MTP vendor-extended event GUIDs `{XXXX0000-5738-4FF2-8445-BE3126691059}` where `XXXX` is the 16-bit Sony event code (`0xC201`, `0xC202`, `0xC203`).
- **`pump_events(timeout=0.05)`:** Sleeps cleanly on MTA threads; pumps Windows messages via `comtypes.client.PumpEvents(timeout)` when running on STA.
- **`read_wpd_object_resource(object_id: str) -> bytes`:** Helper to stream a standard WPD object's default resource stream via `IPortableDeviceResources::GetStream`.

---

## Linux / WSL2 / macOS Transport: `USBPTPTransport` (`lupine.transport.usb`)

Implements ISO 15740 USB Still Image Class (`bInterfaceClass=0x06`, `bInterfaceSubClass=0x01`, `bInterfaceProtocol=0x01`) PTP container framing directly over `pyusb` and `libusb-1.0` (with optional fallback to `libusb_package`).

### Constructor & Platform Functions

```python
USBPTPTransport(
    device_id: str | None = None,
    vid: int = 0x054C,
    pid: int | None = None,
    timeout_ms: int = 10000,
    usb_device: Any = None,
)
list_usb_devices(only_still_image: bool = True) -> list[DeviceInfo]
find_sony_usb_cameras(vid: str | int = "054c", pid: str | int | None = None, name_contains: str | None = None) -> list[DeviceInfo]
find_sony_usb_camera(vid: str | int = "054c", pid: str | int | None = None, name_contains: str | None = None) -> DeviceInfo | None
parse_ptp_device_info(data: bytes) -> PTPDeviceInfo
decode_ptp_event_container(data: bytes, timestamp: float | None = None, source: str = "usb") -> CameraEvent
pack_ptp_container(container_type: int, code: int, transaction_id: int, params: Sequence[int] = (), payload: bytes = b"") -> bytes
unpack_ptp_header(data: bytes) -> tuple[int, int, int, int]
```

- **`device_id` format:** `"usb:<vid_hex>:<pid_hex>:bus<BBB>:addr<AAA>"` (e.g. `"usb:054c:0c34:bus001:addr002"`). On reconnect, if the exact `bus`/`addr` changed after USB re-enumeration, `_locate_usb_device()` falls back to matching `VID`/`PID` on a Still Image interface.
- **`usb_device`:** Optional pre-constructed pyusb (or fake test) device object for dependency injection in tests.

### ISO 15740 Protocol Handling

- **Kernel driver detach & interface claim:** Detaches any active kernel driver on `open()` (reattaching on `close()`), discovers Bulk OUT, Bulk IN, and Interrupt IN endpoints, and claims the PTP interface.
- **Session management & recovery:** Sends `OpenSession` (`0x1002`, `tx_id=0`, `session_id=1`). If the camera responds `0x201E (SessionAlreadyOpen)` due to a prior unclean exit, automatically sends `CloseSession` (`0x1003`) and retries `OpenSession`. Reads standard `GetDeviceInfo` (`0x1001`) into `PTPDeviceInfo` (`standard_version`, `vendor_extension_id`, `vendor_extension_version`, `vendor_extension_desc`, `functional_mode`, `operations_supported`, `events_supported`, `device_properties_supported`, `capture_formats`, `image_formats`, `manufacturer`, `model`, `device_version`, `serial_number`) to populate `get_device_metadata()` and `get_supported_vendor_opcodes()` (filtering opcodes `>= 0x9000`). Sends `CloseSession` on `close()`.
- **USB framing & ZLP compliance:**
  - 12-byte little-endian container header `<IHHI`: `(total_length, container_type, code, transaction_id)`.
  - Bulk OUT sends a Zero-Length Packet (ZLP) whenever a container ends on an exact `wMaxPacketSize` boundary.
  - Bulk IN reads the initial packet at `wMaxPacketSize` so short Data containers never coalesce with the following Response container, skips trailing ZLPs cleanly, rounds subsequent reads to multiples of `wMaxPacketSize` (capped at `262144` bytes) to prevent `EOVERFLOW`, handles unbounded `0xFFFFFFFF` transfers, and clears halted endpoints (`EPIPE`) via `clear_halt()`.
  - Handles immediate Response containers on `read_command()` when a camera rejects a read (e.g. `0x200F AccessDenied` on LiveView) without sending a Data container.
- **Native Interrupt-IN push events:** When `subscribe_events()` is called, spawns a daemon thread (`LupineUSBInterruptEvents`) reading the Interrupt-IN endpoint (`200ms` timeout loop). Decodes PTP Event containers (`type == 4`) into `CameraEvent` (`source="usb"`) covering both Sony codes (`0xC201`, `0xC202`, `0xC203`) and standard PTP codes (`0x4002`, `0x4003`, `0x4006`). Emits `kind="disconnected"` automatically on `ENODEV`/`ENOENT`/`ESHUTDOWN`/`EPROTO`.

---

## Offline Simulator: `MockPTPTransport` (`lupine.transport.mock`)

Deterministic, thread-safe in-memory simulation of the Sony ILCE-7M3 PTP/SDIO stack for unit tests, CI pipelines, and UI/workflow development without physical hardware.

### Constructor & Factory

```python
MockPTPTransport(
    properties: dict[int, CameraProperty] | None = None,
    ext_device_info: bytes | None = None,
    metadata: dict[str, str] | None = None,
    sample_jpeg: bytes | None = None,
    sample_arw: bytes | None = None,
    liveview_jpeg: bytes | None = None,
)

MockPTPTransport.from_backup(
    backup_path: str | Path,
    sample_jpeg: bytes | None = None,
) -> MockPTPTransport
```

When constructed via `from_backup()`, prefers decoding the authentic raw `0x9209` and `0x9202` binary blobs from `raw_payloads_base64` (falling back to the JSON `properties` dict if absent).

### Simulation Controls & Inspection Attributes

| Member | Purpose |
| :--- | :--- |
| `handshake_phases: list[int]` | Records `0x9201` phases executed (expected `[1, 2, 3]`; calling `send_command(0x9201)` raises `PTPError` to enforce Sony's GETDATA invariant) |
| `command_log: list[tuple[str, int, tuple[int, ...], Any]]` | Chronological log of `(kind, opcode, params, payload_or_value)` calls |
| `focus_position_counter: int` | Cumulative sum of `0xD2D1` `focus_step` deltas |
| `on_capture_hook: Callable[[dict[int, CameraProperty]], bytes] \| None` | Optional callback to dynamically generate JPEG bytes based on simulated camera settings at capture time |
| `set_dial_mode(program_code: int) -> None` | Switches simulated mode dial (`0x0001` M, `0x0002` P, `0x0003` A, `0x0004` S) and updates `is_enabled` lock flags on `f_number`, `shutter_speed`, and `exposure_bias` |
| `simulate_disconnect() -> None` | Marks transport disconnected (subsequent commands raise `DisconnectedError`) and pushes a `CameraEvent(kind="disconnected", source="mock")` |
| `emit_event(event: CameraEvent) -> None` | Pushes a synthetic `CameraEvent` to all registered `subscribe_events` callbacks |

What `MockPTPTransport` simulates automatically:
- Direct property writes (`0x9205`) with `get_set`/`is_enabled`/`allowed_values`/`value_range` validation, emitting `0xC203` `property_changed` events, and unlocking `0xD20F` (`color_temperature`) when `white_balance` is set to `0x8012`.
- Relative exposure stepping (`0x9207`) for ISO, shutter speed (`+1` faster / `-1` slower), f-number, EV bias, and flash compensation.
- Shutter captures (`0xD2C2`: `2` → `1`) queuing single JPEG, single `.arw` (`compression == 16`), or dual `.arw` + `.jpg` (`compression in (18, 19, 20)`), updating `0xD215` (`0x8000 | count`), and emitting `0xC201` `object_added`.
- LiveView frames (`0xFFFFC002`) wrapped in a valid 16-byte `<II` Sony metadata header + `1024×680` JPEG.

---

## Implementing a Custom `PTPTransport`

To support another transport (e.g. PTP/IP over Wi-Fi or a remote RPC bridge), subclass `PTPTransport` and implement the required abstract methods:

```python
from typing import Sequence
from lupine import DeviceInfo, LupineCamera, PTPTransport

class MyCustomTransport(PTPTransport):
    def __init__(self) -> None:
        self.device_info = DeviceInfo("custom:0", "ILCE-7M3", "Sony", "Custom PTP")
        self._open = False

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self) -> None:
        self._open = True

    def close(self) -> None:
        self._open = False

    def send_command(self, opcode: int, op_params: Sequence[int] = ()) -> tuple[int, list[int]]:
        ...

    def read_command(self, opcode: int, op_params: Sequence[int] = ()) -> tuple[int, bytes, list[int]]:
        ...

    def write_command(self, opcode: int, data: bytes, op_params: Sequence[int] = ()) -> tuple[int, list[int]]:
        ...

    def get_supported_vendor_opcodes(self) -> list[int]:
        return [0x9201, 0x9202, 0x9205, 0x9207, 0x9209]

    def get_device_metadata(self) -> dict[str, str]:
        return {"device_id": self.device_info.device_id, "model": "ILCE-7M3"}

cam = LupineCamera(transport=MyCustomTransport())
```

---

## Running the Test Suite

### Offline Unit Tests (No Camera Required)

Uses `MockPTPTransport` seeded with real ILCE-7M3 fixtures (`tests/fixtures/a7iii_sample_backup.json` and `tests/fixtures/sample_sony.jpg`):

```bash
pytest -v -m "not hardware"
```

| Test Module | Coverage |
| :--- | :--- |
| `tests/test_protocol.py` | Real `0x9202`/`0x9209` round-trip serialization, WB shift calibration, shutter/ISO codecs, PTP strings, LiveView header extraction, enum aliases |
| `tests/test_camera.py` | Handshake invariant (`0x9201` GETDATA), writable setters, exposure stepping & dial locks, single JPEG & dual RAW+JPEG capture, BULB, momentary controls, LiveView retries |
| `tests/test_events.py` | WPD GUID decoding, `EventBus` pub/sub/`once`/exception isolation, hybrid `EventMonitor` deduplication & disconnect |
| `tests/test_automation_liveview.py` | `LiveViewStream` & MJPEG HTTP endpoints, `timelapse`, `focus_stack`, `exposure_bracket`, `wb_shift_bracket`, CLI `exif`, `alpha3` compat shim |
| `tests/test_backup_exif.py` | Backup/diff/restore (dry-run, writable, stepped) against real baseline, `inspect_image` Sony MakerNote & RGB metrics |
| `tests/test_usb_transport.py` | `PTPDeviceInfo` parsing, PTP event container decoding, end-to-end `USBPTPTransport` with stale-session recovery, immediate Response handling, Interrupt-IN push & disconnect, ZLP framing |

### Live Hardware Integration Tests (Sony A7 III Connected via USB)

`tests/test_hardware_live.py` is marked `@pytest.mark.hardware` and skipped unless `LUPINE_LIVE_TEST=1` is set. The module fixture snapshots your camera to `backups/pre_live_test_snapshot.json` before running and automatically restores all writable and stepped properties (then deletes the temporary snapshot) in `finally`.

**Linux / macOS / WSL2:**
```bash
LUPINE_LIVE_TEST=1 pytest tests/test_hardware_live.py -v -s
```

**Windows PowerShell:**
```powershell
$env:LUPINE_LIVE_TEST="1"; .\.venv\Scripts\python.exe -m pytest tests/test_hardware_live.py -v -s
```
