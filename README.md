# Lupine SDK

**Lupine** is a cross-platform Python SDK and CLI for programmatic USB control of **Sony Alpha cameras** (built and verified live on **Sony Alpha 7 III / `ILCE-7M3 v4.01`** on Windows, Linux/WSL2, and macOS).

- **Cross-platform native USB:** Automatically uses Windows' built-in **WPD/MTP** stack (`PortableDeviceApi.dll` / `wpdmtp.inf`, zero driver swap) on Windows, and direct **`libusb-1.0` (`pyusb`)** ISO 15740 USB Still Image Class (PTP) on Linux (including WSL2 via `usbipd-win`) and macOS.
- **Full Sony SDIO protocol:** Implements Sony's 3-phase `0x9201` handshake, `0x9202` capability info, `0x9209` bulk property decoding (all 60 properties), `0x9205` direct property writes, `0x9207` control & relative dial stepping (`ISO`, `Shutter`, `Aperture`, `EV`, `Flash Comp`), and direct `0x1008`/`0x1009` object transfers (JPEG, RAW `.arw`, and dual RAW+JPEG).
- **Native Async Push Events + Polling:** Listens to Windows `IPortableDevice::Advise` or USB Interrupt-IN PTP vendor events (`0xC201`, `0xC202`, `0xC203`, device disconnect) with automatic property-diff fallback and deduplication.
- **LiveView MJPEG Server, Automation, Backup/Restore, and Sony MakerNote EXIF Inspector.**

---

## Documentation

Full, precise documentation lives in [`docs/`](https://github.com/znajjar/LupineSDK/blob/main/docs/README.md):

| Guide | Topics |
| :--- | :--- |
| [Getting Started & Platform Setup](https://github.com/znajjar/LupineSDK/blob/main/docs/getting-started.md) | Camera menu setup, Windows/Linux/WSL2/macOS installation, `udev` & `usbipd-win`, troubleshooting |
| [Python API Reference](https://github.com/znajjar/LupineSDK/blob/main/docs/api-reference.md) | `LupineCamera`, capture models, LiveView/MJPEG, `EventBus`/`EventMonitor`, automation, backup/restore, EXIF inspector, exceptions |
| [CLI Reference](https://github.com/znajjar/LupineSDK/blob/main/docs/cli-reference.md) | Every `lupine` subcommand, flag, default, output format, and exit code |
| [Transports & Testing Guide](https://github.com/znajjar/LupineSDK/blob/main/docs/transports-and-testing.md) | `PTPTransport`, `WPDPTPTransport`, `USBPTPTransport`, `MockPTPTransport`, custom backends, pytest suites |
| [Sony SDIO / PTP Protocol Reference](https://github.com/znajjar/LupineSDK/blob/main/docs/protocol-reference.md) | Handshake, opcodes, codecs, all 60 ILCE-7M3 properties, WB calibration, enum aliases, firmware limits |

---

## Supported Platforms & Transports

| Platform | Default Transport | Underlying Driver / Library | Async Push Events |
| :--- | :--- | :--- | :--- |
| **Windows** | `WPDPTPTransport` | Native `PortableDeviceApi.dll` (`wpdmtp.inf`, no Zadig) | `IPortableDevice::Advise` |
| **Linux / WSL2** | `USBPTPTransport` | `pyusb` + `libusb-1.0` (ISO 15740 PTP) | USB Interrupt-IN (`0x83`) |
| **macOS** | `USBPTPTransport` | `pyusb` + `libusb-1.0` (ISO 15740 PTP) | USB Interrupt-IN |
| **Offline / CI** | `MockPTPTransport` | In-memory Sony A7 III protocol simulator | Simulated push + poll |

---

## Camera Setup

On your Sony A7 III:
1. **MENU → Network → Ctrl w/ Smartphone → Off**
2. **MENU → Setup → USB Connection → PC Remote**
3. *(To download captured photos over USB)* **MENU → Setup → PC Remote Settings → Still Img. Save Dest. → PC+Camera** or **PC Only**

---

## Installation

Install from PyPI as `lupine-sdk` (the Python module and CLI command are both `lupine`):

```bash
pip install lupine-sdk
```

### Windows
```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install lupine-sdk
```

After installation, `lupine` is available on the venv PATH (`.\.venv\Scripts\lupine.exe`).

### Linux / WSL2
Install `libusb-1.0` and add a `udev` rule so non-root users can open Sony USB cameras:
```bash
sudo apt install libusb-1.0-0
echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="054c", MODE="0666"' | sudo tee /etc/udev/rules.d/99-lupine-sony.rules
sudo udevadm control --reload-rules && sudo udevadm trigger

python3 -m venv .venv
.venv/bin/pip install lupine-sdk
```

> **WSL2 (`usbipd-win`) tip:** Force-bind the camera in **Administrator PowerShell** so Windows' `wpdmtp` driver does not hold a PTP session before WSL attaches it:
> ```powershell
> usbipd bind --force --busid <BUSID>
> # Power-cycle the camera (Off -> On), then attach:
> usbipd attach --wsl --auto-attach --busid <BUSID>
> ```
> Run `usbipd unbind --busid <BUSID>` later to restore native Windows WPD access.

### macOS
```bash
brew install libusb
python3 -m venv .venv
.venv/bin/pip install lupine-sdk
```
*(If macOS's built-in `ptpcamerad` daemon holds the camera, close Photos/Image Capture or run `killall ptpcamerad` before connecting.)*

### From Source (Development)
```bash
git clone https://github.com/znajjar/LupineSDK.git
cd LupineSDK
pip install -e ".[dev]"
```

---

## Python SDK Examples

### 1. Connect, Read Status & Adjust Exposure/Color
```python
from lupine import LupineCamera

with LupineCamera() as cam:
    print(cam.get_status())

    # Direct writable settings (0x9205)
    cam.set_white_balance("auto")
    cam.set_wb_shift(ab="A0.5", gm="M1.5")
    cam.set_dro("off")
    cam.set_compression("raw+jpeg_fine")

    # Stepped exposure controls (0x9207 relative dial stepping)
    cam.set_iso(400)
    cam.set_shutter_speed("1/250")
    # cam.set_f_number(2.8)  # available in M or A dial modes

    # Capture & download (automatically saves both .arw and .jpg in RAW+JPEG mode)
    result = cam.capture("shot.jpg")
    for f in result.files:
        print(f.format, len(f.data), f.path)
```

### 2. Async Push Events (WPD / USB Interrupt-IN) & Hybrid Event Monitor
```python
import time
from lupine import LupineCamera

with LupineCamera() as cam:
    cam.on("property_changed", lambda ev: print("Changed:", ev.params, ev.data))
    cam.on("object_added", lambda ev: print("New photo:", ev))
    cam.on("disconnected", lambda ev: print("Camera unplugged!"))

    with cam.monitor_events(mode="hybrid", poll_interval=0.25):
        time.sleep(10)
```

### 3. LiveView MJPEG Browser Stream
```python
from lupine import LupineCamera

with LupineCamera() as cam:
    # Serves HTML preview at http://127.0.0.1:8080/ and raw MJPEG at /stream.mjpg
    cam.liveview_stream(fps=15.0).serve_mjpeg(host="127.0.0.1", port=8080)
```

### 4. Automation Workflows
```python
from lupine import LupineCamera, timelapse, focus_stack, exposure_bracket, wb_shift_bracket

with LupineCamera() as cam:
    timelapse(cam, count=5, interval_seconds=3.0, output_dir="tl_out")
    focus_stack(cam, count=5, step_size=2, output_dir="fs_out")
    exposure_bracket(cam, ev_offsets=(-1.0, 0.0, 1.0), output_dir="eb_out")
    wb_shift_bracket(cam, output_dir="wb_out")
```

### 5. Backup, Diff, Restore & EXIF Inspection
```python
from lupine import LupineCamera, inspect_image

report = inspect_image("shot.jpg")
print(report.model, report.software, report.creative_style, report.green_tint_ratio)

with LupineCamera() as cam:
    cam.create_backup("backups/my_backup.json")
    print(cam.diff_backup("backups/my_backup.json"))
    cam.restore_backup("backups/my_backup.json", dry_run=True)
```

### 6. Offline Testing with `MockPTPTransport`
```python
from lupine import LupineCamera

with LupineCamera.from_mock("tests/fixtures/a7iii_sample_backup.json") as cam:
    print(cam.get_status())
    res = cam.capture("mock_shot.jpg")
```

---

## CLI Reference

See [docs/cli-reference.md](https://github.com/znajjar/LupineSDK/blob/main/docs/cli-reference.md) for full flag descriptions, defaults, and exit codes.

```bash
lupine detect
lupine status [--json]
lupine props [--writable] [--json]
lupine set --wb auto --ab A0.5 --gm M1.5 --dro off --quality raw+jpeg_fine
lupine step --iso 1 --shutter -2
lupine capture shot.jpg [--no-af] [--bulb 5.0] [--timeout 12.0]
lupine liveview preview.jpg
lupine stream --host 127.0.0.1 --port 8080 --fps 15
lupine watch --mode hybrid --interval 0.25 [--duration 30]
lupine focus 3
lupine movie
lupine afmf
lupine aelock on
lupine magnifier on
lupine key right
lupine timelapse --count 10 --interval 5 --out tl_out [--af]
lupine focus-stack --count 5 --step-size 2 --out fs_out
lupine exposure-bracket --evs -1 0 1 --out eb_out
lupine wb-bracket --out wb_out
lupine backup backups/baseline.json
lupine diff backups/baseline.json
lupine restore backups/baseline.json [--dry-run] [--include-stepped]
lupine exif shot.jpg [--json]
```

---

## Running Tests

### Offline Unit Tests (no camera required)
```bash
pytest -v -m "not hardware"
```

### Live Hardware Integration Tests (Sony A7 III attached via USB)
The live suite snapshots your camera settings beforehand and restores them automatically on completion.

**Linux / macOS / WSL2:**
```bash
LUPINE_LIVE_TEST=1 pytest tests/test_hardware_live.py -v -s
```

**Windows PowerShell:**
```powershell
$env:LUPINE_LIVE_TEST="1"; .\.venv\Scripts\python.exe -m pytest tests/test_hardware_live.py -v -s
```

---

## License

Licensed under the [MIT License](https://github.com/znajjar/LupineSDK/blob/main/LICENSE).

*Sony and Alpha are trademarks of Sony Group Corporation. Lupine SDK is an independent project and is not affiliated with or endorsed by Sony.*
