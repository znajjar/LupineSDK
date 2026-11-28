"""Transport backends for Lupine (Windows WPD, Linux/macOS libusb PTP, and Mock)."""

from __future__ import annotations

import sys

from .base import CameraEvent, DeviceInfo, EventCallback, PTPTransport, WPDDeviceInfo
from .mock import MockPTPTransport
from .usb import (
    PTPDeviceInfo,
    USBPTPTransport,
    decode_ptp_event_container,
    find_sony_usb_camera,
    find_sony_usb_cameras,
    list_usb_devices,
    parse_ptp_device_info,
)
from .wpd import (
    WPD_EVENT_DEVICE_REMOVED,
    WPD_EVENT_OBJECT_ADDED,
    WPD_EVENT_OBJECT_REMOVED,
    WPDPTPTransport,
    decode_wpd_event_guid,
    find_sony_camera as _find_sony_wpd_camera,
    find_sony_cameras as _find_sony_wpd_cameras,
    list_wpd_devices,
)


def list_devices() -> list[DeviceInfo]:
    """Enumerate connected camera devices using the native OS transport."""
    if sys.platform == "win32":
        return list_wpd_devices()
    return list_usb_devices()


def find_sony_cameras(
    vid: str = "054c", pid: str | None = None, name_contains: str | None = None
) -> list[DeviceInfo]:
    """Find connected Sony cameras using the native OS transport (WPD on Windows, libusb elsewhere)."""
    if sys.platform == "win32":
        return _find_sony_wpd_cameras(vid=vid, pid=pid, name_contains=name_contains)
    return find_sony_usb_cameras(vid=vid, pid=pid, name_contains=name_contains)


def find_sony_camera(
    vid: str = "054c", pid: str | None = None, name_contains: str | None = None
) -> DeviceInfo | None:
    """Find the first connected Sony camera using the native OS transport."""
    if sys.platform == "win32":
        return _find_sony_wpd_camera(vid=vid, pid=pid, name_contains=name_contains)
    return find_sony_usb_camera(vid=vid, pid=pid, name_contains=name_contains)


def default_transport(device_id: str | None = None) -> PTPTransport:
    """Create the default native PTP transport for the current OS."""
    if sys.platform == "win32":
        return WPDPTPTransport(device_id=device_id)
    return USBPTPTransport(device_id=device_id)


__all__ = [
    "CameraEvent",
    "DeviceInfo",
    "EventCallback",
    "MockPTPTransport",
    "PTPDeviceInfo",
    "PTPTransport",
    "USBPTPTransport",
    "WPDDeviceInfo",
    "WPDPTPTransport",
    "WPD_EVENT_DEVICE_REMOVED",
    "WPD_EVENT_OBJECT_ADDED",
    "WPD_EVENT_OBJECT_REMOVED",
    "decode_ptp_event_container",
    "decode_wpd_event_guid",
    "default_transport",
    "find_sony_camera",
    "find_sony_cameras",
    "find_sony_usb_camera",
    "find_sony_usb_cameras",
    "list_devices",
    "list_usb_devices",
    "list_wpd_devices",
    "parse_ptp_device_info",
]
