# Lupine SDK Documentation

**Lupine** (`lupine` v0.1.0) is a cross-platform Python SDK and CLI for programmatic USB control of Sony Alpha cameras using Sony's SDIO/PTP protocol. It has been developed and verified live against **Sony Alpha 7 III (`ILCE-7M3 v4.01`)** on Windows, Linux/WSL2, and macOS.

## Documentation Map

| Guide | What It Covers |
| :--- | :--- |
| [Getting Started & Platform Setup](getting-started.md) | Camera menu configuration, Windows/Linux/WSL2/macOS installation, `udev` and `usbipd-win` setup, quickstart examples, and troubleshooting |
| [Python API Reference](api-reference.md) | Exact signatures, types, defaults, and behavior for `LupineCamera`, capture, LiveView, events, automation, backup/restore, EXIF inspection, exceptions, and compatibility shims |
| [CLI Reference](cli-reference.md) | Every `lupine` subcommand, flag, default, output format, and exit code |
| [Transports & Testing Guide](transports-and-testing.md) | `PTPTransport` contract, `WPDPTPTransport`, `USBPTPTransport`, `MockPTPTransport`, custom backends, and offline vs. live hardware pytest suites |
| [Sony SDIO / PTP Protocol Reference](protocol-reference.md) | Handshake sequence, opcodes, response/event codes, binary codecs, all 60 ILCE-7M3 properties, WB shift calibration, enum maps/aliases, and firmware limits |

## Architecture Overview

```mermaid
flowchart TD
    CLI["lupine CLI (lupine/cli.py)"] --> Cam["LupineCamera (lupine/camera.py)"]
    Auto["Automation Workflows (lupine/automation.py)"] --> Cam
    Bak["Backup / Diff / Restore (lupine/backup.py)"] --> Cam
    LV["LiveViewStream & MJPEG Server (lupine/liveview.py)"] --> Cam
    Ev["EventBus & EventMonitor (lupine/events.py)"] --> Cam
    Exif["EXIF & MakerNote Inspector (lupine/exif.py)"]
    Auto --> Exif

    Cam --> Proto["Protocol Codecs & Property Maps (lupine/protocol/)"]
    Cam --> Transport["PTPTransport Interface (lupine/transport/base.py)"]

    Transport --> WPD["WPDPTPTransport (Windows PortableDeviceApi.dll)"]
    Transport --> USB["USBPTPTransport (Linux / WSL2 / macOS libusb-1.0)"]
    Transport --> Mock["MockPTPTransport (Offline / CI Simulator)"]
```

## Module Layout

| Package / Module | Purpose |
| :--- | :--- |
| `lupine` | Top-level public exports (`__version__ = "0.1.0"`) |
| `lupine.camera` | `LupineCamera` (alias `SonyAlpha3`), `CaptureResult`, `CapturedFile` |
| `lupine.events` | `EventBus`, `EventMonitor`, `EventMode` |
| `lupine.liveview` | `LiveViewFrame`, `LiveViewStream`, built-in MJPEG HTTP server |
| `lupine.automation` | `timelapse`, `focus_stack`, `exposure_bracket`, `wb_shift_bracket` |
| `lupine.backup` | `create_backup`, `diff_backup`, `restore_backup` (schema v1) |
| `lupine.exif` | `inspect_image`, `ExifReport`, Sony MakerNote IFD parser |
| `lupine.exceptions` | Typed `LupineError` exception hierarchy |
| `lupine.cli` | `lupine` CLI entry point (`main`) |
| `lupine.protocol` | Opcodes, binary PTP codecs, 60 property definitions, enum maps, and calibrated encoders |
| `lupine.transport` | `PTPTransport` ABC, OS auto-selection (`default_transport`), `WPDPTPTransport`, `USBPTPTransport`, `MockPTPTransport` |
| `alpha3` / `cli.py` | Backwards-compatibility shims delegating to `lupine` |

## Supported Platforms

| Platform | Default Transport | Underlying Driver / Library | Native Push Events |
| :--- | :--- | :--- | :--- |
| **Windows** (`win32`) | `WPDPTPTransport` | Built-in `PortableDeviceApi.dll` (`wpdmtp.inf`; no Zadig driver swap) | `IPortableDevice::Advise` |
| **Linux / WSL2** | `USBPTPTransport` | `pyusb` + `libusb-1.0` (ISO 15740 USB Still Image Class) | USB Interrupt-IN endpoint |
| **macOS** | `USBPTPTransport` | `pyusb` + `libusb-1.0` (ISO 15740 USB Still Image Class) | USB Interrupt-IN endpoint |
| **Offline / CI** | `MockPTPTransport` | In-memory Sony A7 III protocol simulator | Simulated push + poll |
