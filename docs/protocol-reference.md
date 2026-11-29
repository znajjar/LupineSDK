# Sony SDIO / PTP Protocol Reference

This document details the low-level Sony SDIO/PTP protocol implemented in `lupine.protocol` (`opcodes.py`, `datatypes.py`, `properties.py`) as verified on **Sony Alpha 7 III (`ILCE-7M3` firmware `v4.01`)**.

---

## Connection Handshake Sequence

After opening the OS transport (WPD session on Windows, or PTP `OpenSession` `0x1002` + `GetDeviceInfo` `0x1001` on libusb), `LupineCamera.connect()` performs Sony's 3-phase SDIO handshake:

```mermaid
sequenceDiagram
    participant Host as LupineCamera
    participant Cam as Sony ILCE-7M3

    Host->>Cam: 0x9201 SDIO_Connect(1, 0, 0) [GETDATA]
    Cam-->>Host: 0x2001 OK (+ empty/header data)
    Host->>Cam: 0x9201 SDIO_Connect(2, 0, 0) [GETDATA]
    Cam-->>Host: 0x2001 OK
    Host->>Cam: 0x9202 SDIO_GetExtDeviceInfo(0xC8) [GETDATA]
    Cam-->>Host: 0x2001 OK + ExtDeviceInfo (protocol_version=0x00C8, supported props)
    Host->>Cam: 0x9201 SDIO_Connect(3, 0, 0) [GETDATA]
    Cam-->>Host: 0x2001 OK
    loop Cold-wake readiness poll (up to ready_timeout=5.0s, every 0.15s)
        Host->>Cam: 0x9209 SDIO_GetAllExtDevicePropInfo() [GETDATA]
        Cam-->>Host: 0x2001 OK + 60 property descriptors
    end
```

> **Critical Sony Protocol Invariant:** `0x9201` (`SDIO_Connect`) **must** be executed with an inbound data phase (`read_command` / `GETDATA`), **not** `send_command` (`NODATA`). Executing `0x9201` without a data phase fails on Sony firmware (and `MockPTPTransport` enforces this by raising `PTPError`).

**Cold-wake readiness check:** Immediately after `SDIO_Connect(3)`, a waking camera may transiently report uninitialized placeholders (`liveview_status != 1`, `white_balance == 0`, `iso == 0`, or `shutter_speed == 0xFFFFFFFF`). `connect()` polls `0x9209` until all four settle or `ready_timeout` elapses.

---

## Opcodes, Response Codes, Event Codes & Virtual Handles (`lupine.protocol.opcodes`)

### Operation Codes

| Constant | Code | Direction | Purpose |
| :--- | :--- | :--- | :--- |
| `OC_GET_OBJECT_INFO` | `0x1008` | Device → Host | Query metadata for virtual object handle (`0xFFFFC001`) |
| `OC_GET_OBJECT` | `0x1009` | Device → Host | Read captured photo (`0xFFFFC001`) or LiveView JPEG (`0xFFFFC002`) |
| `OC_SDIO_CONNECT` | `0x9201` | Device → Host | 3-phase Sony PC Remote handshake (`[1,0,0]`, `[2,0,0]`, `[3,0,0]`) |
| `OC_SDIO_GET_EXT_DEVICE_INFO` | `0x9202` | Device → Host | Query Sony SDIO protocol version and supported extended property list (`[0xC8]`) |
| `OC_SDIO_SET_EXT_DEVICE_PROP_VALUE` | `0x9205` | Host → Device | Direct write to a writable configuration property (`params=[prop_code]`) |
| `OC_SDIO_CONTROL_DEVICE` | `0x9207` | Host → Device | Momentary button trigger (`UINT16`: `2`=press, `1`=release) or relative exposure dial step (`INT16`: `+1`/`-1`) |
| `OC_SDIO_GET_ALL_EXT_DEVICE_PROP_INFO` | `0x9209` | Device → Host | Bulk read of all 60 extended property descriptors, constraints, and current values |

*(Additionally, `USBPTPTransport` uses standard PTP `0x1001` `GetDeviceInfo`, `0x1002` `OpenSession`, and `0x1003` `CloseSession`.)*

### Response Codes & Formatter

| Constant | Code | Label (`format_ptp_rc`) |
| :--- | :--- | :--- |
| `PTP_RC_OK` | `0x2001` | `0x2001 (OK)` |
| `PTP_RC_GENERAL_ERROR` | `0x2002` | `0x2002 (GeneralError)` |
| `PTP_RC_INVALID_OBJECT_HANDLE` | `0x2009` | `0x2009 (InvalidObjectHandle)` |
| `PTP_RC_ACCESS_DENIED` | `0x200F` | `0x200F (AccessDenied)` |
| `PTP_RC_DEVICE_BUSY` | `0x2019` | `0x2019 (DeviceBusy)` |
| `PTP_RC_INVALID_DEVICE_PROP_VALUE` | `0x201C` | `0x201C (InvalidDevicePropValue)` |

### Event Codes & Virtual Object Handles

| Constant | Value | Meaning |
| :--- | :--- | :--- |
| `EC_SONY_OBJECT_ADDED` | `0xC201` | Captured image ready in camera RAM |
| `EC_SONY_OBJECT_REMOVED` | `0xC202` | Object removed from camera RAM |
| `EC_SONY_PROPERTY_CHANGED` | `0xC203` | Device property value or availability changed |
| `PTP_OBJ_CAPTURED_IMAGE` | `0xFFFFC001` | Virtual PTP handle for next captured image in RAM (`WPD_OBJ_CAPTURED_IMAGE = "oFFFFC001"`) |
| `PTP_OBJ_LIVEVIEW` | `0xFFFFC002` | Virtual PTP handle for LiveView frame (`WPD_OBJ_LIVEVIEW = "oFFFFC002"`) |

---

## Binary Data Types & Codecs (`lupine.protocol.datatypes`)

### PTP Scalar & String Types (`PTP_FMT`)

| Code | Type | Struct Format | Size (bytes) |
| :--- | :--- | :--- | :--- |
| `0x0001` | `INT8` | `<b` | 1 |
| `0x0002` | `UINT8` | `<B` | 1 |
| `0x0003` | `INT16` | `<h` | 2 |
| `0x0004` | `UINT16` | `<H` | 2 |
| `0x0005` | `INT32` | `<i` | 4 |
| `0x0006` | `UINT32` | `<I` | 4 |
| `0x0007` | `INT64` | `<q` | 8 |
| `0x0008` | `UINT64` | `<Q` | 8 |
| `0xFFFF` | PTP String | 1-byte char count + UTF-16LE (NUL-terminated) | `1 + 2 * count` |

### Codec Functions

| Function | Signature | Description |
| :--- | :--- | :--- |
| `unpack_ptp_value` | `(datatype: int, buf: bytes, offset: int) -> tuple[Any, int]` | Decodes one value and returns `(value, next_offset)` |
| `pack_ptp_value` | `(datatype: int, value: Any) -> bytes` | Packs a Python value into little-endian PTP bytes |
| `parse_ext_device_info` | `(data: bytes) -> ExtDeviceInfo` | Parses `0x9202` payload (`<HI` version + count, followed by `uint16` property codes) into `ExtDeviceInfo(protocol_version: int, supported_properties: list[int])` |
| `parse_all_ext_device_props` | `(data: bytes) -> dict[int, CameraProperty]` | Parses `0x9209` stream (`<Q` count, then per-property `<HHBB` header, default, current, form flag `0`=none / `1`=range / `2`=enum) |
| `serialize_all_ext_device_props` | `(props: dict[int, CameraProperty]) -> bytes` | Inverse of `parse_all_ext_device_props` (round-trip exact) |
| `extract_jpeg` | `(payload: bytes) -> bytes` | Slices from first `0xFFD8` (SOI) through last `0xFFD9` (EOI) |
| `extract_liveview_jpeg` | `(raw: bytes) -> tuple[bytes, bytes]` | Parses Sony `0xFFFFC002` `<II` `(offset, size)` header and returns `(jpeg_bytes, header_bytes)` |
| `detect_image_format` | `(data: bytes) -> tuple[str, str]` | Magic-byte check: `0xFFD8` → `("JPEG", ".jpg")`; `II*\x00` or `MM\x00*` → `("ARW", ".arw")`; else `("BIN", ".bin")` |

---

## `CameraProperty` Descriptor (`lupine.protocol.properties`)

```python
@dataclass
class CameraProperty:
    code: int
    name: str
    datatype: int
    get_set: int                                  # 0=RO, 1=RW (0x9205), bit 0x80 set = ControlDevice (0x9207)
    is_enabled: int                               # 0=disabled, 1=enabled, 2=display-only / dial-locked
    default: Any
    value: Any
    allowed_values: list[Any] | None = None       # Populated when form_flag == 2
    value_range: tuple[Any, Any, Any] | None = None  # (min, max, step) when form_flag == 1
```

Computed properties & methods:
- `is_control -> bool`: `bool(self.get_set & 0x80)` (`True` for momentary `0x9207` triggers `0xD2C1..0xD2D4`).
- `writable -> bool`: `self.get_set == 0x01 and self.is_enabled == 1` (directly writable via `0x9205`).
- `steppable -> bool`: `self.code in STEPPABLE_EXPOSURE_PROPS and self.is_enabled == 1` (steppable via `0x9207` `INT16`).
- `formatted -> str`: Human-readable string via `format_property_value(self.code, self.value)`.
- `to_dict() -> dict[str, Any]`: Schema-v1 backup dictionary representation.

---

## Complete ILCE-7M3 (`v4.01`) Property Map (60 Properties)

Access column reflects a typical `S (Shutter Priority)` baseline; exposure property availability changes with the physical mode dial.

### Standard PTP Properties (`0x5004..0x5013`)

| Code | Constant | Canonical Name (`PROPERTY_NAMES`) | Type | Access | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `0x5004` | `PROP_COMPRESSION` | `compression_setting` | `UINT8` | `RW` | JPEG / RAW / RAW+JPEG (`COMPRESSION_MAP`) |
| `0x5005` | `PROP_WHITE_BALANCE` | `white_balance` | `UINT16` | `RW` | Preset (`WHITE_BALANCE_MAP`); `0x8012` unlocks `0xD20F` |
| `0x5007` | `PROP_F_NUMBER` | `f_number` | `UINT16` | `STEP` | `f_stop * 100` (e.g. `400` = `f/4.0`); enabled in `M`/`A` |
| `0x500A` | `PROP_FOCUS_MODE` | `focus_mode` | `UINT16` | `RO` | `FOCUS_MODE_MAP` (`MF`, `AF-S`, `AF-C`, `AF-A`, `DMF`) |
| `0x500B` | `PROP_EXPOSURE_METERING` | `exposure_metering` | `UINT16` | `RO` | `EXPOSURE_METERING_MAP` |
| `0x500C` | `PROP_FLASH_MODE` | `flash_mode` | `UINT16` | `RO` | Disabled (`is_enabled=0`) when no flash attached |
| `0x500E` | `PROP_EXPOSURE_PROGRAM` | `exposure_program` | `UINT16` | `RO` | Physical mode dial (`EXPOSURE_PROGRAM_MAP`) |
| `0x5010` | `PROP_EXPOSURE_BIAS` | `exposure_bias` | `INT16` | `STEP` | Millistops (`ev * 1000`, e.g. `-300` = `-0.3 EV`); locked in `M` fixed ISO |
| `0x5013` | `PROP_STILL_CAPTURE_MODE` | `drive_mode` | `UINT16` | `RW` | Single, continuous, self-timer, bracket (`DRIVE_MODE_MAP`) |

### Sony Extended State & Configuration Properties (`0xD200..0xD250`)

| Code | Constant | Canonical Name (`PROPERTY_NAMES`) | Type | Access | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `0xD200` | `PROP_FLASH_COMP` | `flash_compensation` | `INT16` | `STEP` | Millistops (`ev * 1000`, `-3000..+3000`) |
| `0xD201` | `PROP_DRO_HDR` | `dro_hdr` | `UINT8` | `RW` | Off / DRO Auto / Lv1–5 / Auto HDR (`DRO_HDR_MAP`) |
| `0xD203` | `PROP_IMAGE_SIZE` | `image_size` | `UINT8` | `RW` | `1`=L (24M), `2`=M (10M), `3`=S (6M) |
| `0xD20D` | `PROP_SHUTTER_SPEED` | `shutter_speed` | `UINT32` | `STEP` | `(num << 16) \| den`, `0`=BULB, `0xFFFFFFFF`=`--`; enabled in `M`/`S` |
| `0xD20E` | `PROP_EXPOSURE_PROGRAM_EXT` | `exposure_program_ext` | `UINT8` | `RO` | Extended exposure program index |
| `0xD20F` | `PROP_COLOR_TEMP` | `color_temperature` | `UINT16` | `RW`* | `2500..9900` step `100` (*enabled only when `white_balance == 0x8012`) |
| `0xD210` | `PROP_WB_GM_SHIFT` | `wb_gm_shift` | `UINT8` | `RW` | Calibrated Green-Magenta shift (`164..220`, step `1`, center `192`) |
| `0xD211` | `PROP_ASPECT_RATIO` | `aspect_ratio` | `UINT8` | `RW` | `1`=`3:2`, `2`=`16:9` |
| `0xD212` | `PROP_ZOOM_POSITION` | `zoom_position` | `UINT8` | `RO` | Power-zoom position (`0..15`) |
| `0xD213` | `PROP_FOCUS_FOUND` | `focus_found` | `UINT8` | `RO` | AF status (`FOCUS_FOUND_MAP`: `1`=Not Focused, `2`=Focused, `6`=Locked, etc.) |
| `0xD214` | `PROP_REMAINING_SHOTS` | `remaining_shots_or_space` | `UINT32` | `RO` | Remaining buffer/card capacity indicator |
| `0xD215` | `PROP_OBJECT_IN_MEMORY` | `object_in_memory` | `UINT16` | `RO` | Bitmask: `0x8000 \| count` when captured object(s) are ready to download |
| `0xD217` | `PROP_PC_SAVE_DEST` | `pc_save_destination` | `UINT8` | `RO` | `1`=PC+Camera or PC Only, `2`=Camera Only (`PC_SAVE_DEST_MAP`) |
| `0xD218` | `PROP_BATTERY_LEVEL` | `battery_level` | `INT8` | `RO` | `0..100` (`%`), `-1` = AC / Unknown |
| `0xD219` | `PROP_SENSOR_CROP` | `sensor_crop` | `UINT8` | `RO` | `1`=Full Frame, `2`=APS-C / Super 35 (`SENSOR_CROP_MAP`) |
| `0xD21B` | `PROP_PICTURE_EFFECT` | `picture_effect` | `UINT16` | `RW` | Picture Effect (`PICTURE_EFFECT_MAP`) |
| `0xD21C` | `PROP_WB_AB_SHIFT` | `wb_ab_shift` | `UINT8` | `RW` | Calibrated Amber-Blue shift (`164..220`, step `2`, center `192`) |
| `0xD21D` | `PROP_FOCUS_MAGNIFIER_PHASE` | `focus_magnifier_phase` | `UINT8` | `RO` | Focus magnifier zoom phase (`0..2`) |
| `0xD21E` | `PROP_ISO` | `iso` | `UINT32` | `STEP` | Lower 24 bits: `0xFFFFFF`=Auto, else integer ISO (high byte flags Multi-Frame NR/extended) |
| `0xD21F` | `PROP_AF_AREA` | `af_area` | `UINT8` | `RO` | AF area state (`1`, `2`) |
| `0xD221` | `PROP_LIVEVIEW_STATUS` | `liveview_status` | `UINT8` | `RW` | `0`=Not ready, `1`=Ready, `2`=Busy (`LIVEVIEW_STATUS_MAP`) |
| `0xD222` | `PROP_LIVEVIEW_DISPLAY_EFFECT` | `liveview_display_effect` | `UINT16` | `RO` | LiveView display effect (`1`, `17`) |
| `0xD22C` | `PROP_FOCUS_AREA` | `focus_area` | `UINT16` | `RW` | Focus area mode (`FOCUS_AREA_MAP`) |
| `0xD22D` | — | `mediacard_status` | `UINT8` | `RO` | Media card status (`0`, `1`, `2`) |
| `0xD22E` | — | `liveview_frame_info` | `UINT16` | `RO` | LiveView frame metadata counter |
| `0xD22F` | — | `focus_position_state` | `UINT16` | `RO` | Focus position state |
| `0xD230` | — | `focus_frame_size` | `UINT32` | `RO` | Focus frame dimensions |
| `0xD231` | `PROP_LIVEVIEW_SETTING_EFFECT` | `liveview_setting_effect` | `UINT8` | `RW` | LiveView setting effect (`1`, `2`) |
| `0xD232` | `PROP_FOCUS_POSITION` | `focus_position` | `UINT32` | `RW`* | Packed `(x << 16) \| y` (*enabled in Flexible Spot focus area) |
| `0xD233` | — | `still_image_write_status` | `UINT8` | `RO` | Still image write busy/idle indicator (`0`, `1`) |
| `0xD235` | — | `media_slot1_status` | `UINT8` | `RO` | SD Slot 1 status (`0`, `1`) |
| `0xD236` | — | `media_slot2_status` | `UINT8` | `RO` | SD Slot 2 status (`0`, `1`) |
| `0xD24F` | — | `silent_shooting` | `UINT8` | `RW` | Silent shooting toggle (`1`, `2`) |
| `0xD250` | — | `pixel_shift_status` | `UINT8` | `RO` | Pixel shift multi-shooting status (`0`, `1`) |

### Sony Momentary `ControlDevice` (`0x9207`) Triggers (`0xD2C1..0xD2D4`)

All 17 triggers report `get_set & 0x80 != 0` (`is_control == True`). Unless noted, they accept `UINT16` (`2` = press/engage, `1` = release).

| Code | Constant | Canonical Name | Type | `get_set` | Notes |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `0xD2C1` | `PROP_SHUTTER_HALF_PRESS` | `shutter_half_press` | `UINT16` | `129` | S1 half-press (`2` press, `1` release) |
| `0xD2C2` | `PROP_SHUTTER_FULL_PRESS` | `shutter_full_press` | `UINT16` | `129` | S2 full-press (`2` press, `1` release) |
| `0xD2C3` | `PROP_AF_MF_TOGGLE` | `af_mf_toggle` | `UINT16` | `129` | Toggle AF/MF |
| `0xD2C5` | `PROP_ZOOM_CONTROL` | `zoom_control` | `UINT16` | `131` | Power-zoom drive (`2` / `1`) |
| `0xD2C7` | `PROP_STILL_CAPTURE_ALT` | `still_image_capture_alt` | `UINT16` | `129` | Alternate still capture trigger |
| `0xD2C8` | `PROP_MOVIE_RECORD` | `movie_record` | `UINT16` | `129` | Start/stop movie recording |
| `0xD2C9` | `PROP_AE_LOCK` | `ae_lock` | `UINT16` | `129` | AE Lock (`2` lock, `1` unlock) |
| `0xD2CB` | `PROP_FOCUS_MAGNIFIER` | `focus_magnifier` | `UINT16` | `129` | Activate/step Focus Magnifier |
| `0xD2CC` | `PROP_FOCUS_MAGNIFIER_CANCEL` | `focus_magnifier_cancel` | `UINT16` | `129` | Cancel Focus Magnifier |
| `0xD2CD` | `PROP_REMOTE_KEY_UP` | `remote_key_up` | `UINT16` | `129` | D-pad Up |
| `0xD2CE` | `PROP_REMOTE_KEY_DOWN` | `remote_key_down` | `UINT16` | `129` | D-pad Down |
| `0xD2CF` | `PROP_REMOTE_KEY_LEFT` | `remote_key_left` | `UINT16` | `129` | D-pad Left |
| `0xD2D0` | `PROP_REMOTE_KEY_RIGHT` | `remote_key_right` | `UINT16` | `129` | D-pad Right |
| `0xD2D1` | `PROP_FOCUS_STEP` | `focus_step` | `INT16` | `130` | MF/DMF focus nudge, range `-7..+7` (`-` near, `+` far) |
| `0xD2D2` | `PROP_AF_MF_HOLD` | `af_mf_hold` | `UINT16` | `129` | AF/MF Control Hold |
| `0xD2D3` | `PROP_CANCEL_PIXEL_SHIFT` | `cancel_pixel_shift` | `UINT16` | `129` | Cancel Pixel Shift |
| `0xD2D4` | `PROP_PIXEL_SHIFT_ALT` | `pixel_shift_control` | `UINT16` | `129` | Pixel Shift control |

---

## Value Encodings & Calibration

### Calibrated White Balance Shift Axes (`0xD21C` & `0xD210`)

Calibrated directly against Sony `ILCE-7M3` MakerNote tag `0x2026`:

| Axis | Property Code | Type | Range | Step | Center (`0`) | Sign Convention | Formula |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Amber–Blue (A–B)** | `0xD21C` (`PROP_WB_AB_SHIFT`) | `UINT8` | `164..220` | `2` (`0.5` unit) | `192` | `> 192` = Amber (`A`), `< 192` = Blue (`B`) | `raw = 192 + round(amber * 2) * 2` <br> `delta = (raw - 192) / 4.0` |
| **Green–Magenta (G–M)** | `0xD210` (`PROP_WB_GM_SHIFT`) | `UINT8` | `164..220` | `1` (`0.25` unit) | `192` | `< 192` = Magenta (`M`), `> 192` = Green (`G`) | `raw = 192 - round(magenta * 4)` <br> `delta = (192 - raw) / 4.0` |

> **Calibration note:** Some third-party PTP tables swap `0xD210` and `0xD21C`. On ILCE-7M3 firmware `v4.01`, `0xD210` has step size `1` (matching Sony's quarter-step G–M grid) and `0xD21C` has step size `2` (matching Sony's half-step A–B grid). Verified live via EXIF MakerNote `0x2026`.

Helper functions:
- `parse_wb_ab_shift(spec: str | float | int) -> int`: Accepts `"A0.5"`, `"A2"`, `"B1.5"`, `"0"`, `"none"`, `"off"`, or float in `-7.0..+7.0` (`+` = Amber, `-` = Blue). Raises `ValueError` outside `-7.0..+7.0`.
- `parse_wb_gm_shift(spec: str | float | int) -> int`: Accepts `"M1"`, `"M1.5"`, `"G0.5"`, `"0"`, `"none"`, `"off"`, or float in `-7.0..+7.0` (`+` = Magenta, `-` = Green). Raises `ValueError` outside `-7.0..+7.0`.

### Shutter Speed & ISO Encoding

- **`encode_shutter_speed(shutter: str | int | float) -> int`**:
  - `"bulb"` or `<= 0` → `0` (`BULB`).
  - Raw Sony `int > 0xFFFF` → passed through unchanged.
  - Fraction string `"N/D"` (e.g. `"1/250"`) → `((N & 0xFFFF) << 16) | (D & 0xFFFF)`.
  - Float `< 0.29` (i.e. `1/4s` and faster) → `(1 << 16) | round(1.0 / val)`.
  - Float `>= 0.29` (i.e. `0.3s` and slower) → `(round(val * 10) << 16) | 10` (e.g. `0.4s` → `0x0004000A`).
- **`shutter_to_seconds(raw_shutter: int) -> float`**: Decodes Sony `uint32` to seconds (`0` → `float("inf")`).
- **`encode_iso(iso: int | str) -> int`**: `"auto"` or `0xFFFFFF` → `0x00FFFFFF`; integer ISO → `val & 0xFFFFFF`.

### Exposure Dial Stepping Matrix (`STEPPABLE_EXPOSURE_PROPS`)

`STEPPABLE_EXPOSURE_PROPS = frozenset({0x5007, 0x5010, 0xD200, 0xD20D, 0xD21E})`.

| Physical Mode Dial | `f_number` (`0x5007`) | `shutter_speed` (`0xD20D`) | `iso` (`0xD21E`) | `exposure_bias` (`0x5010`) | `flash_compensation` (`0xD200`) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **M (Manual)** (`0x0001`) | Enabled | Enabled | Enabled | Locked* | Enabled |
| **A (Aperture Priority)** (`0x0003`) | Enabled | Locked | Enabled | Enabled | Enabled |
| **S (Shutter Priority)** (`0x0004`) | Locked | Enabled | Enabled | Enabled | Enabled |
| **P (Program Auto)** (`0x0002`) | Locked | Locked | Enabled | Enabled | Enabled |

*\*In Manual mode with Auto ISO, some firmware states allow Exposure Bias; Lupine checks the live `is_enabled == 1` flag reported by the camera rather than hardcoding mode rules.*

On ILCE-7M3, shutter step `+1` moves toward **faster** (shorter) shutter speeds and `-1` moves toward **slower** shutter speeds. `step_to_value()` also auto-reverses if the first step moves away from the target.

---

## Enum Maps & Aliases

All string aliases are resolved case-insensitively by `resolve_enum_alias()` (which also accepts integer codes or numeric strings such as `"0x8012"`).

### White Balance (`0x5005`)

| Code | Label (`WHITE_BALANCE_MAP`) | Aliases (`WHITE_BALANCE_ALIASES`) |
| :--- | :--- | :--- |
| `0x0002` | Auto | `auto`, `awb` |
| `0x0004` | Daylight | `daylight` |
| `0x0006` | Incandescent | `incandescent`, `tungsten` |
| `0x0007` | Flash | `flash` |
| `0x8001` | Fluorescent: Warm White | `fluor_warm` |
| `0x8002` | Fluorescent: Cool White | `fluor_cool` |
| `0x8003` | Fluorescent: Day White | `fluor_day_white` |
| `0x8004` | Fluorescent: Daylight | `fluor_daylight` |
| `0x8010` | Cloudy | `cloudy` |
| `0x8011` | Shade | `shade` |
| `0x8012` | Color Temp / Filter | `kelvin`, `ctemp` |
| `0x8020` | Custom 1 | `custom1` |
| `0x8021` | Custom 2 | `custom2` |
| `0x8022` | Custom 3 | `custom3` |
| `0x8030` | Underwater Auto | `underwater` |

### Compression / File Quality (`0x5004`)

| Code | Label (`COMPRESSION_MAP`) | Aliases (`COMPRESSION_ALIASES`) |
| :--- | :--- | :--- |
| `2` | JPEG Standard | `jpeg_std`, `jpeg_standard`, `std` |
| `3` | JPEG Fine | `jpeg_fine`, `fine` |
| `4` | JPEG Extra Fine | `jpeg_xfine`, `jpeg_extra_fine`, `xfine` |
| `16` | RAW | `raw` |
| `18` | RAW + JPEG Standard | `raw+jpeg_std`, `raw_jpeg_std` |
| `19` | RAW + JPEG Fine | `raw+jpeg_fine`, `raw_jpeg_fine`, `raw+jpeg`, `raw_jpeg` |
| `20` | RAW + JPEG Extra Fine | `raw+jpeg_xfine`, `raw_jpeg_xfine` |

### DRO / Auto HDR (`0xD201`)

| Code | Label (`DRO_HDR_MAP`) | Aliases (`DRO_HDR_ALIASES`) |
| :--- | :--- | :--- |
| `1` | Off | `off` |
| `31` | DRO Auto | `auto`, `dro_auto` |
| `17`..`21` | DRO Lv1 .. DRO Lv5 | `lv1`, `lv2`, `lv3`, `lv4`, `lv5` |
| `32` | Auto HDR Auto | `hdr_auto` |
| `33`..`38` | Auto HDR 1.0EV .. 6.0EV | `hdr_1ev`, `hdr_2ev`, `hdr_3ev`, `hdr_4ev`, `hdr_5ev`, `hdr_6ev` |

### Image Size (`0xD203`) & Aspect Ratio (`0xD211`)

| Property | Code | Label | Aliases |
| :--- | :--- | :--- | :--- |
| `image_size` | `1` / `2` / `3` | `L (24M)` / `M (10M)` / `S (6M)` | `l`, `large`, `24m` / `m`, `medium`, `10m` / `s`, `small`, `6m` |
| `aspect_ratio` | `1` / `2` | `3:2` / `16:9` | `3:2`, `3_2` / `16:9`, `16_9` |

### Drive Mode (`0x5013`)

Aliases (`DRIVE_MODE_ALIASES`): `single` (`0x0001`), `cont_hi` (`0x0002`), `cont_hi+`/`cont_hi_plus` (`0x8010`), `cont_lo` (`0x8012`), `cont_mid` (`0x8015`), `timer_5s` (`0x8003`), `timer_10s` (`0x8004`), `timer_2s` (`0x8005`), `timer_10s_3x` (`0x8008`), `timer_10s_5x` (`0x8009`), `wb_bracket_lo` (`0x8011`), `wb_bracket_hi` (`0x8021`). `DRIVE_MODE_MAP` also formats 2s/5s continuous self-timer, DRO bracket, and continuous EV bracket (`0x8311..0x8591`) codes.

### Focus Area (`0xD22C`)

| Code | Label (`FOCUS_AREA_MAP`) | Aliases (`FOCUS_AREA_ALIASES`) |
| :--- | :--- | :--- |
| `0x0001` | Wide | `wide` |
| `0x0002` | Zone | `zone` |
| `0x0003` | Center | `center` |
| `0x0101` | Flexible Spot: S | `spot_s`, `flexible_spot_s` |
| `0x0102` | Flexible Spot: M | `spot_m`, `flexible_spot_m` |
| `0x0103` | Flexible Spot: L | `spot_l`, `flexible_spot_l` |
| `0x0104` | Expand Flexible Spot | `expand_spot`, `expand_flexible_spot` |

### Picture Effect (`0xD21B`)

Aliases (`PICTURE_EFFECT_ALIASES`): `off` (`0x8000`), `toy_normal` (`0x8001`), `toy_cool` (`0x8002`), `toy_warm` (`0x8003`), `toy_green` (`0x8004`), `toy_magenta` (`0x8005`), `pop_color` (`0x8010`), `poster_color` (`0x8020`), `poster_bw` (`0x8021`), `retro` (`0x8030`), `soft_high_key` (`0x8040`), `partial_red` (`0x8050`), `partial_green` (`0x8051`), `partial_blue` (`0x8052`), `partial_yellow` (`0x8053`), `high_contrast_mono` (`0x8060`), `rich_mono` (`0x8090`).

---

## Known Sony ILCE-7M3 Firmware Limitations

Sony's `ILCE-7M3 v4.01` PC Remote USB firmware does **not** expose the following camera settings over PTP/SDIO:
- Custom Key / Button assignments, Fn Menu layout, and My Menu entries
- Creative Style selection and Contrast/Saturation/Sharpness sliders *(readable in captured JPEG EXIF MakerNotes via `inspect_image()`, but not writable via USB)*
- Picture Profiles (PP1–PP10 / S-Log / HLG)
- Wi-Fi / Bluetooth / Network configuration
- Physical dial overrides (Mode Dial `0x500E`, Focus Mode switch `0x500A`, Metering Mode `0x500B`, PC Save Destination `0xD217`)
