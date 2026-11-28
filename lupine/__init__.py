"""Lupine — Programmatic USB Control SDK for Sony Alpha cameras (Windows & Linux)."""

from __future__ import annotations

__version__ = "0.1.0"

from .automation import exposure_bracket, focus_stack, timelapse, wb_shift_bracket
from .backup import create_backup, diff_backup, restore_backup
from .camera import CapturedFile, CaptureResult, LupineCamera, SonyAlpha3
from .events import EventBus, EventMonitor
from .exceptions import (
    CaptureTimeoutError,
    DeviceNotFoundError,
    DisconnectedError,
    LupineError,
    PTPError,
    PropertyError,
    PropertyNotWritableError,
    PropertySteppingError,
    PropertyValidationError,
    TransportError,
)
from .exif import ExifReport, inspect_image
from .liveview import LiveViewFrame, LiveViewStream
from .protocol.properties import CameraProperty
from .transport import (
    CameraEvent,
    DeviceInfo,
    MockPTPTransport,
    PTPDeviceInfo,
    PTPTransport,
    USBPTPTransport,
    WPDDeviceInfo,
    WPDPTPTransport,
    decode_ptp_event_container,
    decode_wpd_event_guid,
    default_transport,
    find_sony_camera,
    find_sony_cameras,
    find_sony_usb_camera,
    find_sony_usb_cameras,
    list_devices,
    list_usb_devices,
    list_wpd_devices,
)

__all__ = [
    "CameraEvent",
    "CameraProperty",
    "CaptureResult",
    "CaptureTimeoutError",
    "CapturedFile",
    "DeviceInfo",
    "DeviceNotFoundError",
    "DisconnectedError",
    "EventBus",
    "EventMonitor",
    "ExifReport",
    "LiveViewFrame",
    "LiveViewStream",
    "LupineCamera",
    "LupineError",
    "MockPTPTransport",
    "PTPDeviceInfo",
    "PTPError",
    "PTPTransport",
    "PropertyError",
    "PropertyNotWritableError",
    "PropertySteppingError",
    "PropertyValidationError",
    "SonyAlpha3",
    "TransportError",
    "USBPTPTransport",
    "WPDDeviceInfo",
    "WPDPTPTransport",
    "__version__",
    "create_backup",
    "decode_ptp_event_container",
    "decode_wpd_event_guid",
    "default_transport",
    "diff_backup",
    "exposure_bracket",
    "find_sony_camera",
    "find_sony_cameras",
    "find_sony_usb_camera",
    "find_sony_usb_cameras",
    "focus_stack",
    "inspect_image",
    "list_devices",
    "list_usb_devices",
    "list_wpd_devices",
    "restore_backup",
    "timelapse",
    "wb_shift_bracket",
]
