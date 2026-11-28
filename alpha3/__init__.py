"""Backwards-compatibility shim — delegates to the `lupine` SDK."""

from lupine import (
    CameraProperty,
    LupineCamera,
    PTPError,
    SonyAlpha3,
    WPDDeviceInfo,
    WPDPTPTransport,
    find_sony_camera,
    list_wpd_devices,
)

__all__ = [
    "CameraProperty",
    "LupineCamera",
    "PTPError",
    "SonyAlpha3",
    "WPDDeviceInfo",
    "WPDPTPTransport",
    "find_sony_camera",
    "list_wpd_devices",
]
