# Getting Started & Platform Setup

## Requirements

- **Python:** 3.10 or newer (`requires-python = ">=3.10"`)
- **Core Python dependencies** (installed automatically via `pip`):
  - `Pillow>=10.0.0` (all platforms — LiveView PIL conversion, EXIF/RGB metrics, WB contact sheets)
  - `comtypes>=1.4.0` (Windows only — COM bindings for `PortableDeviceApi.dll` and `PortableDeviceTypes.dll`)
  - `pyusb>=1.2.1` (non-Windows — direct libusb-1.0 PTP transport)
- **Dev/test dependency** (`pip install -e ".[dev]"`):
  - `pytest>=8.0.0`
- **Hardware:** Sony Alpha camera supporting Sony SDIO PC Remote over USB (built and verified live on **Sony Alpha 7 III / `ILCE-7M3` firmware `v4.01`**).

---

## Camera Setup

Configure the following settings on the camera before connecting over USB:

1. **Disable smartphone remote control** (it conflicts with USB PC Remote):
   - `MENU → Network → Ctrl w/ Smartphone → Off`
2. **Switch USB mode to PC Remote:**
   - `MENU → Setup → USB Connection → PC Remote`
3. **Configure image transfer destination** *(required if you want `capture()` / `capture_bulb()` to download photos to the host)*:
   - `MENU → Setup → PC Remote Settings → Still Img. Save Dest. → PC+Camera` (saves to both SD card and host) or `PC Only` (transfers to host only).
   - If set to `Camera Only` (`0xD217 == 2`), shutter triggers still fire, but no object appears in `0xD215` and `capture()` returns an empty `CaptureResult` after `timeout`.

Connect the camera to the host using a data-capable USB-C or Micro-USB cable and power it on.

---

## Installation by Platform

Lupine SDK is distributed on PyPI as `lupine-sdk` (imported as `lupine`, CLI command `lupine`).

### Windows

Windows uses the native **WPD/MTP** stack (`PortableDeviceApi.dll` / `wpdmtp.inf`). **Do not** replace the driver with Zadig/WinUSB.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install lupine-sdk
```

Verify detection:

```powershell
.\.venv\Scripts\lupine.exe detect
.\.venv\Scripts\lupine.exe status
```

### Linux

Install `libusb-1.0` and add a `udev` rule granting non-root access to Sony USB devices (Vendor ID `0x054c`):

```bash
sudo apt install libusb-1.0-0
echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="054c", MODE="0666"' | sudo tee /etc/udev/rules.d/99-lupine-sony.rules
sudo udevadm control --reload-rules && sudo udevadm trigger

python3 -m venv .venv
.venv/bin/pip install lupine-sdk
```

Unplug and replug (or power-cycle) the camera so the `udev` rule takes effect, then verify:

```bash
.venv/bin/lupine detect
.venv/bin/lupine status
```

> **Desktop automounters (GNOME/GVFS):** If a desktop file manager (`gvfs-gphoto2-volume-monitor`) claims the camera when plugged in, `USBPTPTransport` attempts to detach active kernel drivers automatically, or you can unmount the camera in the file manager first.

### WSL2 (via `usbipd-win`)

1. Install `libusb-1.0-0` and `lupine-sdk` inside WSL2 as shown in the [Linux](#linux) instructions above.
2. In an **Administrator PowerShell** on Windows, list devices and **force-bind** the Sony camera so Windows' `wpdmtp` driver does not hold an open PTP session before WSL attaches it:

```powershell
usbipd list
usbipd bind --force --busid <BUSID>
# Power-cycle the camera (Off -> On), then attach to WSL:
usbipd attach --wsl --auto-attach --busid <BUSID>
```

3. Inside WSL2, verify with `.venv/bin/lupine detect`.
4. To return the camera to native Windows WPD access later:

```powershell
usbipd unbind --busid <BUSID>
```

### macOS

Install `libusb` via Homebrew and install the package:

```bash
brew install libusb
python3 -m venv .venv
.venv/bin/pip install lupine-sdk
```

> **`ptpcamerad` contention:** macOS automatically launches `ptpcamerad` when a PTP camera connects. Close Photos / Image Capture or run `killall ptpcamerad` before opening a session if claiming the USB interface fails.

### Installing from Source (Development)

```bash
git clone https://github.com/znajjar/LupineSDK.git
cd LupineSDK
pip install -e ".[dev]"
```

---

## Quickstart

### Basic Camera Control & Capture

```python
from lupine import LupineCamera

with LupineCamera() as cam:
    # Read human-readable telemetry snapshot
    status = cam.get_status()
    print(status["model"], status["mode"], status["shutter_speed"], status["iso"])

    # Direct writable settings (opcode 0x9205)
    cam.set_white_balance("auto")
    cam.set_wb_shift(ab="A0.5", gm="M1.5")
    cam.set_dro("off")
    cam.set_compression("raw+jpeg_fine")

    # Stepped exposure controls (opcode 0x9207 relative dial stepping)
    cam.set_iso(400)
    cam.set_shutter_speed("1/250")
    # cam.set_f_number(2.8)  # requires M or A mode on the physical mode dial

    # Trigger shutter and download captured image(s)
    # In RAW+JPEG mode, both shot.arw and shot.jpg are saved automatically.
    result = cam.capture("shot.jpg")
    for f in result.files:
        print(f.format, len(f.data), f.path)
```

### Multi-Camera Discovery & Selection

```python
from lupine import LupineCamera

cameras = LupineCamera.discover()
for cam_info in cameras:
    print(cam_info["friendly_name"], cam_info["device_id"])

# Target a specific camera by device_id
with LupineCamera(device_id=cameras[0]["device_id"]) as cam:
    print(cam.get_status())
```

### Offline Development Without a Camera

```python
from lupine import LupineCamera

with LupineCamera.from_mock("tests/fixtures/a7iii_sample_backup.json") as cam:
    cam.set_white_balance("kelvin")
    cam.set_color_temperature(5200)
    res = cam.capture("mock_shot.jpg")
    print(res.primary.format, len(res.primary.data))
```

---

## Troubleshooting

| Symptom / Exception | Cause | Resolution |
| :--- | :--- | :--- |
| `DeviceNotFoundError` | Camera is off, cable is charge-only, USB mode is Mass Storage/MTP, or not attached to WSL | Verify `USB Connection → PC Remote`, `Ctrl w/ Smartphone → Off`, and run `lupine detect`. On WSL2, attach with `usbipd attach --wsl`. |
| `TransportError: Permission denied` (Linux) | Missing `udev` permission for USB device `054c:*` | Install `/etc/udev/rules.d/99-lupine-sony.rules` (see [Linux](#linux)), reload rules, and replug the camera. |
| `TransportError: No libusb-1.0 shared library found` | `libusb` system library is not installed | Run `sudo apt install libusb-1.0-0` (Linux) or `brew install libusb` (macOS), or install `libusb-package`. |
| `TransportError: USB PTP timeout` (WSL2) | Windows `wpdmtp` opened a PTP session before WSL attached the device | Run `usbipd bind --force --busid <BUSID>`, power-cycle the camera, then `usbipd attach --wsl --busid <BUSID>`. |
| `PropertyNotWritableError` on `set_f_number` / `set_shutter_speed` / `set_exposure_bias` | Physical mode dial locks that exposure parameter | Check `cam.get_status()["mode"]`: Aperture requires `M` or `A`; Shutter requires `M` or `S`; Exposure Bias is disabled in `M` with fixed ISO. |
| `capture()` returns empty `CaptureResult` (`bool(result) is False`) | Camera `Still Img. Save Dest.` is set to `Camera Only`, or AF failed to lock in Focus Priority | Set `PC Remote Settings → Still Img. Save Dest.` to `PC+Camera` or `PC Only`. For manual/dim scenes, pass `autofocus=False` or switch lens/body to MF. |
| `DisconnectedError` (`0x802A0002` on Windows / `ENODEV` on Linux) | Camera powered off, slept, or unplugged | Power the camera back on and call `cam.reconnect()`, or construct `LupineCamera(auto_reconnect=True)`. |
| `PTPError` `0x200F (AccessDenied)` / `0x2019 (DeviceBusy)` during LiveView | Camera temporarily busy (e.g. during capture or wake-up) | `get_liveview_frame()` retries automatically (`retries=6`, `retry_delay=0.05`); increase `retries` if polling right after capture. |
