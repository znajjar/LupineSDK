# Python API Reference

All symbols documented below can be imported directly from the top-level `lupine` package unless a submodule is explicitly noted.

```python
import lupine
print(lupine.__version__)  # "0.1.0"
```

---

## `LupineCamera` (`lupine.camera`)

High-level controller for Sony Alpha USB PC Remote sessions. `SonyAlpha3` is exported as a backwards-compatible alias (`SonyAlpha3 is LupineCamera`).

### Constructor & Classmethods

```python
LupineCamera(
    transport: PTPTransport | None = None,
    device_id: str | None = None,
    auto_reconnect: bool = False,
)
```

- **`transport`**: Explicit `PTPTransport` instance (`WPDPTPTransport`, `USBPTPTransport`, `MockPTPTransport`, or custom). When `None`, calls `default_transport(device_id=device_id)` (Windows → `WPDPTPTransport`, Linux/macOS → `USBPTPTransport`).
- **`device_id`**: Optional OS-specific device identifier passed to `default_transport()` when `transport` is `None`.
- **`auto_reconnect`**: When `True`, `get_all_properties()` catches `DisconnectedError`, invokes `reconnect()`, and retries the read once.

```python
LupineCamera.discover() -> list[dict[str, str]]
```
Discovers connected Sony cameras via the native OS transport. Each dictionary contains keys `"device_id"`, `"friendly_name"`, `"manufacturer"`, and `"description"`.

```python
LupineCamera.from_mock(
    backup_path: str | Path | None = None,
    **kwargs: Any,
) -> LupineCamera
```
Creates a `LupineCamera` backed by `MockPTPTransport`. If `backup_path` is provided, seeds the mock from that schema-v1 backup JSON via `MockPTPTransport.from_backup()`. Additional `kwargs` are forwarded to `LupineCamera(...)`.

### Attributes & Properties

| Attribute / Property | Type | Description |
| :--- | :--- | :--- |
| `transport` | `PTPTransport` | Underlying transport backend |
| `auto_reconnect` | `bool` | Whether `get_all_properties()` attempts automatic reconnect on `DisconnectedError` |
| `protocol_version` | `int` | Sony SDIO protocol version from `0x9202` (e.g. `0x00C8` on ILCE-7M3) |
| `event_bus` | `EventBus` | Pub/sub event bus bound to this camera |
| `device_info` | `DeviceInfo` | Metadata reported by `self.transport.device_info` |
| `is_connected` | `bool` | `True` when handshake completed and `self.transport.is_open` is `True` |

### Connection Lifecycle

```python
connect(ready_timeout: float = 5.0) -> None
```
Opens the transport, executes Sony's 3-phase `0x9201` handshake and `0x9202` capability query, sets `protocol_version`, and polls `0x9209` (every `0.15s` up to `ready_timeout`) until cold-wake PC Remote properties populate (`liveview_status == 1`, `white_balance != 0`, `iso != 0`, `shutter_speed != 0xFFFFFFFF`). No-op if already connected and open.

```python
disconnect() -> None
```
Stops any running `EventMonitor`, marks the camera disconnected, and closes the transport.

```python
reconnect(retries: int = 3, delay: float = 1.0) -> None
```
Calls `disconnect()`, then retries `connect()` up to `retries` times with `delay` seconds between attempts. Raises `DisconnectedError` if all attempts fail.

**Context manager:** `with LupineCamera() as cam:` calls `connect()` on entry and `disconnect()` on exit.

---

### Event Subscription & Monitoring

```python
on(event_kind: str, callback: EventCallback) -> Callable[[], None]
off(event_kind: str, callback: EventCallback) -> None
start_events(mode: EventMode = "hybrid", poll_interval: float = 0.25) -> EventMonitor
stop_events() -> None
monitor_events(mode: EventMode = "hybrid", poll_interval: float = 0.25) -> EventMonitor
```

- `on()` / `off()` delegate to `self.event_bus`. `on()` returns a zero-argument unsubscribe callable.
- Supported `event_kind` values: `"object_added"`, `"object_removed"`, `"property_changed"`, `"disconnected"`, `"vendor_event"`, `"unknown"`, or `"*"` (wildcard for all events).
- `start_events()` starts a managed `EventMonitor` attached to the camera (idempotent if already running); stopped automatically by `stop_events()` or `disconnect()`.
- `monitor_events()` returns a fresh `EventMonitor` context manager bound to `self.event_bus` (recommended for scoped `with cam.monitor_events(...):` usage).

---

### Property Reading, Direct Writing & Low-Level Control

```python
get_all_properties() -> dict[int, CameraProperty]
```
Fetches and decodes all extended Sony properties via opcode `0x9209`, updates the internal property cache, and returns `{code_int: CameraProperty}`. Honors `auto_reconnect`.

```python
get_property(code_or_name: int | str, refresh: bool = True) -> CameraProperty
```
Looks up a property by integer code (e.g. `0xD21E`) or case-insensitive canonical name (e.g. `"iso"`, `"wb_gm_shift"`). Refreshes via `get_all_properties()` when `refresh=True` or cache is empty. Raises `KeyError` if not found.

```python
get_status() -> dict[str, Any]
```
Refreshes all properties and returns a formatted status dictionary with keys:
`"model"`, `"battery"`, `"mode"`, `"f_number"`, `"shutter_speed"`, `"iso"`, `"exposure_bias"`, `"white_balance"`, `"color_temperature"`, `"wb_ab_shift"`, `"wb_gm_shift"`, `"dro_hdr"`, `"compression"`, `"image_size"`, `"aspect_ratio"`, `"drive_mode"`, `"focus_mode"`, `"focus_area"`, `"picture_effect"`, `"liveview_status"`, `"objects_in_memory"` (`int`).

```python
set_property(
    code: int,
    value: Any,
    commit_delay: float = 0.0,
    wait_for_commit: bool = False,
    commit_timeout: float = 1.2,
) -> None
```
Writes a directly writable property via opcode `0x9205`:
- Raises `PropertyNotWritableError` if `prop.is_enabled != 1` or `prop.get_set != 1`.
- Raises `PropertyValidationError` if `value` is not in `prop.allowed_values` or outside `prop.value_range`.
- Raises `PTPError` if the camera returns a non-`0x2001` PTP response code.
- Optionally sleeps `commit_delay` seconds and/or polls `0x9209` (every `0.08s` up to `commit_timeout`) until the camera reflects `value`.

```python
control_device(
    code: int,
    value: int,
    datatype_override: int | None = None,
) -> None
```
Sends a Sony `SDIO_ControlDevice` command (`0x9207`) packed with `datatype_override`, or the cached property's datatype (defaulting to `0x0004` `UINT16` if unknown). Raises `PTPError` on non-OK response.

---

### Exposure Controls (Stepped via `0x9207`)

On the Sony A7 III, exposure parameters (`ISO`, `Shutter Speed`, `F-Number`, `Exposure Bias`, `Flash Compensation`) report `get_set == 0` and cannot be written directly via `0x9205`; they are controlled via relative `INT16` (`+1` / `-1`) dial steps sent through `0x9207`.

#### Generic Stepping Methods

```python
step_property(code: int, steps: int, step_timeout: float = 1.0) -> CameraProperty
```
Sends `abs(steps)` signed relative steps (`+1` or `-1` as `INT16`) to `code`, waiting after each step until `0x9209` reports a changed value (or `step_timeout` expires). Raises `PropertyNotWritableError` if `prop.is_enabled != 1`.

```python
step_to_value(
    code: int,
    target_val: int,
    max_steps: int = 60,
    step_timeout: float = 1.0,
    allow_closest: bool = False,
) -> CameraProperty
```
Moves `code` to `target_val`:
- If `prop.is_enabled != 1`, raises `PropertyNotWritableError`.
- If `prop.get_set == 0x01` (directly writable on a camera model that allows it), writes directly via `set_property(..., wait_for_commit=True)`.
- Otherwise requires `code in STEPPABLE_EXPOSURE_PROPS` (else `PropertyNotWritableError`).
- Validates `target_val in prop.allowed_values` when `allow_closest=False` (else `PropertyValidationError`).
- Automatically reverses dial direction if the first step moves away from the target or immediately hits a boundary, detects overshoot past non-stop values (stepping back to the closer stop), and raises `PropertySteppingError` on boundary stall, overshoot, or exceeding `max_steps` unless `allow_closest=True`.

#### Typed Exposure Setters & Step Helpers

| Method | Signature | Encoding / Notes |
| :--- | :--- | :--- |
| `set_iso` | `(iso: int \| str, allow_closest: bool = False) -> CameraProperty` | Accepts `"auto"` or integer ISO (e.g. `100`, `400`, `3200`) |
| `set_f_number` | `(f_stop: float, allow_closest: bool = False) -> CameraProperty` | Encoded as `round(f_stop * 100)` (e.g. `2.8` → `280`). Requires `M` or `A` mode |
| `set_shutter_speed` | `(shutter: str \| int \| float, allow_closest: bool = False) -> CameraProperty` | Accepts `"1/250"`, `"0.4"`, `2.0`, `"bulb"`, or raw Sony `uint32`. Requires `M` or `S` mode |
| `set_exposure_bias` | `(ev: float, allow_closest: bool = False) -> CameraProperty` | Encoded as `round(ev * 1000)` (e.g. `-0.3` → `-300`). Locked in `M` with fixed ISO |
| `set_flash_compensation` | `(ev: float, allow_closest: bool = False) -> CameraProperty` | Encoded as `round(ev * 1000)` |
| `step_iso` | `(steps: int) -> CameraProperty` | Signed relative ISO dial steps |
| `step_shutter` | `(steps: int) -> CameraProperty` | Signed relative shutter steps (`+1` faster, `-1` slower on A7 III) |
| `step_aperture` | `(steps: int) -> CameraProperty` | Signed relative aperture steps |
| `step_exposure_bias` | `(steps: int) -> CameraProperty` | Signed relative EV compensation steps |
| `step_flash_compensation` | `(steps: int) -> CameraProperty` | Signed relative flash compensation steps |

---

### Color, White Balance & Configuration Setters (`0x9205`)

All enum setters accept either a case-insensitive string alias, a string numeric literal (e.g. `"0x8012"`), or a raw integer Sony PTP code. See [Protocol Reference — Enum Maps & Aliases](protocol-reference.md#enum-maps--aliases) for every valid alias. Unknown aliases raise `ValueError`; disallowed values in current camera state raise `PropertyValidationError` or `PropertyNotWritableError`.

| Method | Signature | Behavior & Notes |
| :--- | :--- | :--- |
| `set_white_balance` | `(wb: int \| str) -> None` | Writes `0x5005` (`commit_delay=0.15`, `wait_for_commit=True`). Aliases: `"auto"`, `"daylight"`, `"shade"`, `"cloudy"`, `"incandescent"`, `"flash"`, `"kelvin"`, `"custom1"`..`"custom3"`, `"underwater"`, etc. |
| `set_color_temperature` | `(kelvin: int) -> None` | Rounds to nearest 100K (`2500..9900`, else `PropertyValidationError`). Automatically switches `white_balance` to `0x8012` (`Color Temp / Filter`) first if needed, then writes `0xD20F`. |
| `set_wb_ab_shift` | `(shift: str \| float \| int) -> None` | Amber-Blue shift (`"A0.5"`, `"A2"`, `"B1.5"`, `"0"`, or float `-7.0..+7.0` where `+` = Amber, `-` = Blue). Writes `0xD21C` (`commit_delay=0.2`, `wait_for_commit=True`). |
| `set_wb_gm_shift` | `(shift: str \| float \| int) -> None` | Green-Magenta shift (`"M1"`, `"M1.5"`, `"G0.5"`, `"0"`, or float `-7.0..+7.0` where `+` = Magenta, `-` = Green). Writes `0xD210` (`commit_delay=0.2`, `wait_for_commit=True`). |
| `set_wb_shift` | `(ab: str \| float \| int \| None = None, gm: str \| float \| int \| None = None) -> None` | Convenience wrapper applying `ab` and/or `gm` sequentially with commit spacing. |
| `set_dro` | `(dro: str \| int) -> None` | Writes `0xD201`. Aliases: `"off"`, `"auto"`, `"dro_auto"`, `"lv1"`..`"lv5"`, `"hdr_auto"`, `"hdr_1ev"`..`"hdr_6ev"`. |
| `set_compression` | `(compression: str \| int) -> None` | Writes `0x5004`. Aliases: `"jpeg_std"`, `"jpeg_fine"`, `"jpeg_xfine"`, `"raw"`, `"raw+jpeg_std"`, `"raw+jpeg_fine"`, `"raw+jpeg_xfine"`, etc. |
| `set_image_size` | `(size: str \| int) -> None` | Writes `0xD203`. Aliases: `"l"`/`"large"`/`"24m"`, `"m"`/`"medium"`/`"10m"`, `"s"`/`"small"`/`"6m"`. |
| `set_aspect_ratio` | `(ratio: str \| int) -> None` | Writes `0xD211`. Aliases: `"3:2"`, `"3_2"`, `"16:9"`, `"16_9"`. |
| `set_drive_mode` | `(mode: str \| int) -> None` | Writes `0x5013`. Aliases: `"single"`, `"cont_hi+"`, `"cont_hi"`, `"cont_mid"`, `"cont_lo"`, `"timer_2s"`, `"timer_5s"`, `"timer_10s"`, `"timer_10s_3x"`, `"timer_10s_5x"`, `"wb_bracket_lo"`, `"wb_bracket_hi"`. |
| `set_focus_area` | `(area: str \| int) -> None` | Writes `0xD22C`. Aliases: `"wide"`, `"zone"`, `"center"`, `"spot_s"`, `"spot_m"`, `"spot_l"`, `"expand_spot"`. |
| `set_picture_effect` | `(effect: str \| int) -> None` | Writes `0xD21B`. Aliases: `"off"`, `"toy_normal"`, `"pop_color"`, `"retro"`, `"high_contrast_mono"`, `"rich_mono"`, etc. |
| `set_focus_point` | `(x: int, y: int) -> None` | Writes `0xD232` packed as `((x & 0xFFFF) << 16) \| (y & 0xFFFF)` (`commit_delay=0.15`). Requires flexible spot focus area so `0xD232` is enabled. |

---

### Momentary Camera Controls (`0x9207`)

| Method | Signature | Description |
| :--- | :--- | :--- |
| `autofocus` | `(hold_seconds: float = 0.5) -> None` | Half-presses shutter (`0xD2C1 = 2`), sleeps `hold_seconds`, releases (`1`) in `finally`. |
| `focus_step` | `(step: int) -> None` | Nudges lens focus in MF/DMF mode (`0xD2D1`). `step` must be non-zero integer in `-7..+7` (negative = near, positive = far), else raises `PropertyValidationError`. |
| `toggle_af_mf` | `(hold_seconds: float = 0.2) -> None` | Presses and releases `0xD2C3` (`2` → sleep → `1`). |
| `set_ae_lock` | `(locked: bool) -> None` | Sends `0xD2C9` (`2` to engage AE Lock, `1` to release). |
| `toggle_movie_record` | `(hold_seconds: float = 0.25) -> None` | Presses and releases `0xD2C8` to start or stop movie recording. |
| `zoom_step` | `(direction: int, duration: float = 0.3) -> None` | Sends `0xD2C5` (`2` if `direction > 0` else `1`; no-op if `0`); if `duration > 0`, sleeps `duration` then sends `1`. For power-zoom lenses. |
| `focus_magnifier` | `(enable: bool = True) -> None` | Pulses `0xD2CB` (enable) or `0xD2CC` (cancel): `2`, sleep `0.15s`, `1`. |
| `remote_key` | `(direction: Literal["up", "down", "left", "right"]) -> None` | Pulses D-pad key `0xD2CD..0xD2D0` (`2`, sleep `0.1s`, `1`). Raises `PropertyValidationError` for invalid directions. |

---

### Still Image Capture & Return Models

#### `CapturedFile` & `CaptureResult`

```python
@dataclass
class CapturedFile:
    data: bytes          # Raw image bytes
    format: str          # "JPEG", "ARW", or "BIN"
    extension: str       # ".jpg", ".arw", or ".bin"
    path: Path | None = None  # Saved file path, or None if not written to disk

@dataclass
class CaptureResult:
    files: list[CapturedFile]
    elapsed_seconds: float = 0.0
```

`CaptureResult` properties and dunder methods:
- `bool(result)` → `True` if at least one file was downloaded, `False` otherwise.
- `result.primary` → `files[0]` or `None`.
- `result.jpeg` → First `CapturedFile` with `format == "JPEG"`, or `None`.
- `result.raw` → First `CapturedFile` with `format == "ARW"`, or `None`.
- `result.data` → Convenience `bytes | None`: prefers `result.jpeg.data` (even in RAW+JPEG mode where `.arw` is downloaded first), else `files[0].data`, else `None`.

#### `capture()`

```python
capture(
    output_path: str | Path | None = None,
    autofocus: bool = True,
    af_wait: float = 0.5,
    timeout: float = 12.0,
    drain_all: bool = True,
    raise_on_timeout: bool = False,
) -> CaptureResult
```

1. Asserts shutter half-press (`S1` = `0xD2C1`) before full-press (`S2` = `0xD2C2`) so Focus Priority / DMF does not drop presses (`af_wait` if `autofocus=True`, else `0.1s`).
2. When the camera is not in pure `MF` (`focus_mode != 0x0001`), holds `S2` briefly (up to `1.5s`) while waiting for focus confirmation (`0xD213 != 1`) or `object_in_memory` change before releasing `S2` and `S1`.
3. Waits up to `timeout` seconds for `0xD215` (`object_in_memory`) to signal ready objects (`(val & 0x8000) and (val & 0x7FFF) > 0`).
   - If timed out: raises `CaptureTimeoutError` when `raise_on_timeout=True`; otherwise returns empty `CaptureResult(files=[], elapsed_seconds=...)`.
4. Downloads captured object(s) via `0x1008` (`GetObjectInfo`) + `0x1009` (`GetObject`) on handle `0xFFFFC001`.
   - When `drain_all=True` (default) and camera is in a RAW+JPEG compression mode (`18`, `19`, or `20`), drains both `.arw` and `.jpg` objects sequentially and waits briefly (up to `1.5s`) for `0xD215` to return to `0`.
   - When `output_path` is provided:
     - Single file with suffix (e.g. `"shot.jpg"`): writes directly to `output_path`.
     - Multiple files (RAW+JPEG) with suffix (e.g. `"shot.jpg"`): swaps extension per file (`shot.arw`, `shot.jpg`).
     - Path without suffix (e.g. `"shot"`): appends each file's detected extension (`shot.arw`, `shot.jpg`).
     - Duplicate paths within one capture get `_{index}` appended to the stem.
     - Parent directories are created automatically.

#### `capture_bulb()`

```python
capture_bulb(
    duration_seconds: float,
    output_path: str | Path | None = None,
    autofocus: bool = False,
    af_wait: float = 0.5,
    timeout: float = 20.0,
    drain_all: bool = True,
) -> CaptureResult
```
Holds `S2` (`0xD2C2 = 2`) open for `duration_seconds` (must be `> 0`, else raises `ValueError`), releases `S2` and `S1` in `finally`, then waits up to `timeout` seconds and drains captured files identically to `capture()`. Camera shutter speed must already be set to `BULB` (`cam.set_shutter_speed("bulb")` in `M` mode). Returns an empty `CaptureResult` on timeout.

---

## LiveView & MJPEG Server (`lupine.liveview`)

### `LupineCamera` LiveView Methods

```python
get_liveview_frame(
    output_path: str | Path | None = None,
    retries: int = 6,
    retry_delay: float = 0.05,
) -> LiveViewFrame

liveview_stream(fps: float = 15.0) -> LiveViewStream
```
- `get_liveview_frame()` reads PTP object `0xFFFFC002` via `0x1009`, retrying automatically on transient `PTP_RC_ACCESS_DENIED` (`0x200F`) or `PTP_RC_DEVICE_BUSY` (`0x2019`). Extracts the embedded JPEG (`1024×680` on A7 III) and leading metadata header. If `output_path` is set, writes the JPEG bytes to disk.

### `LiveViewFrame`

```python
@dataclass
class LiveViewFrame:
    jpeg: bytes
    timestamp: float
    header: bytes = b""
    width: int | None = None
    height: int | None = None

    def to_pil(self) -> PIL.Image.Image: ...
```

### `LiveViewStream`

```python
LiveViewStream(camera: LupineCamera, fps: float = 15.0)
```
Raises `ValueError` if `fps <= 0`.

- **Iteration (`for frame in stream:`):** Yields `LiveViewFrame` instances paced at `1.0 / fps` until `stream.stop()` is called or the loop breaks.
- **Context manager (`with cam.liveview_stream() as stream:`):** Resets stop flag on entry and calls `stop()` on exit.
- **`stop() -> None`**: Signals frame iteration and active `/stream.mjpg` handlers to exit cleanly.
- **`create_mjpeg_server(host: str = "127.0.0.1", port: int = 8080) -> ThreadingHTTPServer`**: Returns a configured HTTP server (pass `port=0` for an ephemeral OS port) exposing:

| HTTP Endpoint | Content-Type | Response |
| :--- | :--- | :--- |
| `GET /` or `GET /index.html` | `text/html; charset=utf-8` | Built-in HTML LiveView viewer with snapshot download and auto-refreshing status panel |
| `GET /stream.mjpg` | `multipart/x-mixed-replace; boundary=frame` | Continuous MJPEG frame stream (automatically skips transient `AccessDenied`/`DeviceBusy` PTP responses) |
| `GET /snapshot.jpg` | `image/jpeg` | Single fresh LiveView JPEG frame |
| `GET /status.json` | `application/json` | Live JSON output of `camera.get_status()` |

- **`serve_mjpeg(host: str = "127.0.0.1", port: int = 8080) -> None`**: Blocks in `server.serve_forever()` until `KeyboardInterrupt` or `stop()`, then cleans up and closes the server.

---

## Event System (`lupine.events`, `lupine.transport.base`)

### `CameraEvent`

```python
@dataclass
class CameraEvent:
    kind: str                         # "object_added" | "object_removed" | "property_changed"
                                      # | "disconnected" | "vendor_event" | "unknown"
    event_code: int | None = None     # e.g. 0xC201, 0xC202, 0xC203
    event_guid: str | None = None     # Populated by Windows WPD push events
    params: list[int] = field(default_factory=list)
    timestamp: float = 0.0
    source: str = "wpd"               # "wpd" | "usb" | "poll" | "mock"
    data: dict[str, Any] = field(default_factory=dict)
```

For `source="poll"` `"property_changed"` events, `event.data` includes:
`"code"` (hex string), `"code_int"`, `"name"`, `"old_value"`, `"new_value"`, `"old_formatted"`, `"new_formatted"`, and `event.params == [code_int]`.

For `source="poll"` or `source="usb"` `"disconnected"` events triggered by a transport exception, `event.data` includes `"error"`.

### `EventBus`

Thread-safe (`RLock`) pub/sub dispatcher with callback exception isolation (an exception raised in one listener never stops other listeners).

```python
bus = EventBus()
unsub = bus.on(event_kind: str, callback: EventCallback) -> Callable[[], None]
bus.off(event_kind: str, callback: EventCallback) -> None
unsub = bus.once(event_kind: str, callback: EventCallback) -> Callable[[], None]
bus.emit(event: CameraEvent) -> None
```
- Duplicate registration of the same `(event_kind, callback)` pair is ignored.
- Listeners registered on `"*"` receive every emitted event in addition to kind-specific listeners.

### `EventMonitor`

```python
EventMode = Literal["auto", "wpd", "usb", "push", "poll", "hybrid"]

EventMonitor(
    camera: LupineCamera,
    bus: EventBus | None = None,
    mode: EventMode = "hybrid",
    poll_interval: float = 0.25,
    dedup_window: float = 0.25,
)
```

| `mode` | Native Transport Push (`subscribe_events`) | Property-Diff Polling (`0x9209`) | If Transport Raises `NotImplementedError` |
| :--- | :---: | :---: | :--- |
| `"hybrid"` *(default)* | Yes | Yes (deduplicated within `dedup_window`) | Falls back to polling |
| `"auto"` | Yes | No | Silently ignores |
| `"wpd"` / `"usb"` / `"push"` | Yes | No | Re-raises `NotImplementedError` |
| `"poll"` | No | Yes | N/A |

Methods & properties:
- `start() -> None`: Snapshots baseline properties, subscribes to native push if enabled, and starts the background daemon thread (`LupineEventMonitor`).
- `stop(timeout: float = 2.0) -> None`: Stops and joins the background thread **before** calling `transport.unsubscribe_events()` so WPD `Unadvise` cannot race the worker loop.
- `poll_once() -> list[CameraEvent]`: Performs one property-diff cycle synchronously, skipping `prop.is_control` properties and any property code already pushed within `dedup_window`. Emits `"disconnected"` and signals stop if `DisconnectedError` is raised.
- `is_running: bool`: Whether the monitor is active.
- Context manager (`with cam.monitor_events(mode="hybrid", poll_interval=0.25) as mon:`): Calls `start()` on entry and `stop()` on exit.

---

## Automation Workflows (`lupine.automation`)

### `timelapse()`

```python
timelapse(
    camera: LupineCamera,
    count: int,
    interval_seconds: float,
    output_dir: str | Path = "timelapse",
    prefix: str = "tl",
    autofocus: bool = False,
    on_capture: Callable[[int, CaptureResult], None] | None = None,
) -> list[CaptureResult]
```
Captures `count` (`> 0`, else `ValueError`) frames saved as `{output_dir}/{prefix}_{idx:04d}.jpg` (1-indexed). Pacing is measured from the start of each capture so slow transfers do not add extra drift unless capture duration exceeds `interval_seconds`. Invokes `on_capture(idx, result)` after each frame.

### `focus_stack()`

```python
focus_stack(
    camera: LupineCamera,
    count: int,
    step_size: int = 2,
    output_dir: str | Path = "focus_stack",
    prefix: str = "fs",
    settle_seconds: float = 0.35,
    on_capture: Callable[[int, CaptureResult], None] | None = None,
) -> list[CaptureResult]
```
Captures `count` (`> 0`) frames with `autofocus=False` saved as `{output_dir}/{prefix}_{idx:04d}.jpg`. Between frames (total `count - 1` times), calls `camera.focus_step(step_size)` (non-zero integer `-7..+7`, else `ValueError`) and sleeps `settle_seconds`. Camera lens/body should be in MF or DMF mode.

### `exposure_bracket()`

```python
exposure_bracket(
    camera: LupineCamera,
    ev_offsets: Sequence[float] = (-1.0, 0.0, 1.0),
    output_dir: str | Path = "bracket",
    prefix: str = "eb",
    autofocus: bool = False,
    restore_after: bool = True,
    on_capture: Callable[[int, float, CaptureResult], None] | None = None,
) -> list[CaptureResult]
```
Steps `exposure_bias` (`allow_closest=True`) through `ev_offsets`, sleeps `0.15s`, and saves `{output_dir}/{prefix}_{idx:02d}_{tag}ev.jpg` (e.g. `eb_01_m1_0ev.jpg`, `eb_02_p0_0ev.jpg`, `eb_03_p1_0ev.jpg`). Restores the original exposure bias in `finally` when `restore_after=True`.

### `wb_shift_bracket()`

```python
wb_shift_bracket(
    camera: LupineCamera,
    presets: Sequence[tuple[str, str | float, str | float, str | int]] | None = None,
    output_dir: str | Path = "wb_bracket",
    make_contact_sheet: bool = True,
    restore_after: bool = True,
) -> dict[str, Any]
```
Captures a color/WB A/B comparison series. Each preset tuple is `(name, ab_shift, gm_shift, dro_mode)`. Default 4 presets:
1. `("stock", "0", "0", "auto")`
2. `("mild_magenta", "0", "M1", "auto")`
3. `("warm_natural", "A0.5", "M1.5", "auto")`
4. `("warm_natural_dro_off", "A0.5", "M1.5", "off")`

For each preset: forces `white_balance="auto"`, applies `ab`, `gm`, and `dro`, sleeps `0.35s`, captures `{idx:02d}_{name}.jpg` (autofocus on shot 1 only), computes RGB mean & `green_tint_ratio`, and inspects EXIF WB shift. Restores original `white_balance`, `wb_ab_shift`, `wb_gm_shift`, and `dro_hdr` in `finally` when `restore_after=True`. When `make_contact_sheet=True`, writes a 2-column annotated `contact_sheet.jpg` (`1200×800` per tile).

Return value:
```python
{
    "shots": [
        {
            "name": str,
            "path": str,
            "ab": str,
            "gm": str,
            "dro": str,
            "mean_rgb": [float, float, float],
            "green_tint_ratio": float,
            "exif_wb_shift": [float | None, float | None],
        },
        ...
    ],
    "contact_sheet": str | None,
}
```

---

## Configuration Backup, Diff & Restore (`lupine.backup`)

Available both as top-level functions and as convenience methods on `LupineCamera` (`cam.create_backup(...)`, `cam.diff_backup(...)`, `cam.restore_backup(...)`).

### `create_backup()`

```python
create_backup(camera: LupineCamera, output_path: str | Path) -> dict[str, Any]
```
Writes a **schema v1** JSON snapshot containing device metadata, supported vendor opcodes, `status_summary`, all 60 decoded `CameraProperty.to_dict()` entries keyed by `"0xXXXX"`, and base64-encoded raw payloads for `0x9202` and `0x9209` (`raw_payloads_base64`). Parent directories are created automatically.

Top-level JSON keys:
`"schema_version"` (`1`), `"created_at_utc"` (ISO-8601 UTC), `"scope_note"`, `"device"`, `"supported_vendor_opcodes"`, `"status_summary"`, `"property_count"`, `"writable_property_count"`, `"properties"`, `"raw_payloads_base64"`.

### `diff_backup()`

```python
diff_backup(camera: LupineCamera, backup_path: str | Path) -> list[dict[str, Any]]
```
Compares live camera properties against `backup_path` (skipping momentary control triggers where `is_control` is `True`). Returns a list of difference dicts:
```python
{
    "code": "0xD210",
    "name": "wb_gm_shift",
    "saved_value": 192,
    "saved_formatted": "0",
    "live_value": 186,           # None if missing on live camera
    "live_formatted": "M1.5",    # "<missing>" if missing on live camera
    "writable_now": True,
    "steppable_now": False,
}
```

### `restore_backup()`

```python
restore_backup(
    camera: LupineCamera,
    backup_path: str | Path,
    dry_run: bool = False,
    include_stepped: bool = False,
) -> dict[str, list[dict[str, Any]]]
```
Restores differing non-control properties from `backup_path`:
- Always skips momentary control triggers (`0xD2C1..0xD2D4`) and already-matching properties.
- Restores directly writable (`writable == True`) properties via `set_property()` followed by a `0.35s` commit pause.
- When `include_stepped=True`, also restores enabled `STEPPABLE_EXPOSURE_PROPS` (`ISO`, `Shutter`, `F-Number`, `EV`, `Flash Comp`) via `step_to_value()`.
- When `dry_run=True`, performs no writes and tags planned entries with `"dry_run": True`.
- Returns `{"restored": [...], "unchanged": [...], "skipped_readonly": [...], "failed": [...]}`.

---

## EXIF & Sony MakerNote Inspector (`lupine.exif`)

```python
inspect_image(image: str | Path | bytes) -> ExifReport
```
Accepts a file path (`str | Path`) or raw JPEG/TIFF `bytes`. Parses standard EXIF IFD0/ExifIFD tags directly from the embedded TIFF structure (with Pillow fallback), decodes the Sony MakerNote IFD (`0x927C`, supporting optional `SONY DSC ` 12-byte header), and computes RGB channel means and tint ratios.

### `ExifReport`

| Field | Type | Source / Meaning |
| :--- | :--- | :--- |
| `source` | `str` | File path string or `"<bytes>"` |
| `width`, `height` | `int` | Image dimensions in pixels |
| `make`, `model`, `software` | `str` | IFD0 `0x010F`, `0x0110`, `0x0131` (e.g. `"SONY"`, `"ILCE-7M3"`, `"ILCE-7M3 v4.01"`) |
| `lens_model` | `str` | ExifIFD `0xA434` (e.g. `"FE 28-70mm F3.5-5.6 OSS"`) |
| `exposure_time` | `str` | ExifIFD `0x829A` formatted (e.g. `"1/125s"`, `"0.40s"`) |
| `f_number` | `str` | ExifIFD `0x829D` formatted (e.g. `"f/4.0"`) |
| `iso` | `int \| None` | ExifIFD `0x8827` |
| `exposure_bias` | `str` | ExifIFD `0x9204` formatted (e.g. `"+0.0 EV"`) |
| `color_space` | `str` | ExifIFD `0xA001` (`"sRGB"`, `"AdobeRGB"`, `"Uncalibrated"`) |
| `creative_style` | `str` | Sony MakerNote `0xB020` (e.g. `"Standard"`, `"Neutral"`) |
| `contrast`, `saturation`, `sharpness` | `int \| None` | Sony MakerNote `0x2004`, `0x2005`, `0x2006` |
| `dro` | `str` | Sony MakerNote `0xB025` mapped via `SONY_DRO_MN_MAP` |
| `picture_effect` | `str` | Sony MakerNote `0x200E` mapped via `SONY_PICTURE_EFFECT_MN_MAP` |
| `wb_shift_ab`, `wb_shift_gm` | `float \| None` | Sony MakerNote `0x2026` (divided by `1000.0`), fallback `0x2014` |
| `color_temp_k` | `int \| None` | Sony MakerNote `0xB021` (if `> 0`) |
| `vignetting_correction`, `ca_correction`, `distortion_correction` | `str` | Sony MakerNote `0x2011`, `0x2012`, `0x2013` (`"Off"`, `"On"`, `"Auto"`) |
| `mean_rgb` | `tuple[float, float, float]` | Mean `(R, G, B)` across the RGB image (2 decimal places) |
| `green_tint_ratio` | `float` | `mean_g / ((mean_r + mean_b) / 2.0)` (4 decimal places; `> 1.0` indicates green bias) |
| `rb_ratio` | `float` | `mean_r / mean_b` (4 decimal places; higher = warmer) |

Method: `report.to_dict() -> dict[str, Any]` converts `ExifReport` to a JSON-serializable dictionary (`mean_rgb` converted to a `list`).

---

## Exception Hierarchy (`lupine.exceptions`)

```text
Exception
└── LupineError
    ├── TransportError
    │   ├── DeviceNotFoundError
    │   └── DisconnectedError
    ├── PTPError                          (.response_code: int | None)
    ├── PropertyError
    │   ├── PropertyNotWritableError
    │   ├── PropertyValidationError       (also subclasses ValueError)
    │   └── PropertySteppingError
    └── CaptureTimeoutError
```

| Exception | When Raised |
| :--- | :--- |
| `LupineError` | Base class for all SDK errors |
| `TransportError` | USB/WPD driver, permission (`EACCES`), timeout (`ETIMEDOUT`), missing `libusb`/`pyusb`, or closed transport errors |
| `DeviceNotFoundError` | No matching Sony camera found during auto-discovery or open |
| `DisconnectedError` | Camera unplugged, powered off, WPD session shut down (`0x802A0002`, etc.), USB `ENODEV`/`ESHUTDOWN`, or `reconnect()` exhausted |
| `PTPError` | Non-`0x2001` PTP response code (inspect `.response_code`), malformed PTP binary payload, or unreadable captured image |
| `PropertyNotWritableError` | Writing a read-only/disabled property or stepping a dial-locked exposure property |
| `PropertyValidationError` | Value out of range/enum bounds, invalid `focus_step` (`0` or outside `-7..+7`), invalid `remote_key`, or invalid Kelvin range (`2500..9900`). Also catches as `ValueError` |
| `PropertySteppingError` | Relative dial stepping hit a boundary, overshot a non-stop target (with `allow_closest=False`), or exceeded `max_steps` |
| `CaptureTimeoutError` | `capture(..., raise_on_timeout=True)` timed out waiting for `0xD215` object readiness |

> **Note:** Low-level parser helpers (`resolve_enum_alias`, `parse_wb_ab_shift`, `parse_wb_gm_shift`) and argument guards (`capture_bulb(duration<=0)`, `LiveViewStream(fps<=0)`, `timelapse(count<=0)`, `focus_stack(...)`) raise standard `ValueError`.

---

## Backwards Compatibility Shims

For code migrating from the earlier `alpha3` module layout:

- `lupine.SonyAlpha3` is an alias for `lupine.LupineCamera`.
- `lupine.WPDDeviceInfo` is an alias for `lupine.DeviceInfo`.
- `alpha3` (`alpha3/__init__.py`, `alpha3/camera.py`, `alpha3/wpd_transport.py`) re-exports `LupineCamera`, `SonyAlpha3`, `CameraProperty`, `PTPError`, `WPDDeviceInfo`, `WPDPTPTransport`, `find_sony_camera`, and `list_wpd_devices`.
- Top-level `cli.py` delegates directly to `lupine.cli:main`.
