"""Typed exception hierarchy for the Lupine Sony Alpha USB Control SDK."""

from __future__ import annotations


class LupineError(Exception):
    """Base exception for all Lupine SDK errors."""


class TransportError(LupineError):
    """Raised when the underlying USB / WPD transport fails."""


class DeviceNotFoundError(TransportError):
    """Raised when no matching Sony camera is found."""


class DisconnectedError(TransportError):
    """Raised when the camera disconnects or its WPD session shuts down."""


class PTPError(LupineError):
    """Raised when a PTP/SDIO operation returns a non-OK response code."""

    def __init__(self, message: str, response_code: int | None = None):
        super().__init__(message)
        self.response_code = response_code


class PropertyError(LupineError):
    """Base exception for camera property read/write/validation failures."""


class PropertyNotWritableError(PropertyError):
    """Raised when attempting to modify a property that is locked or disabled."""


class PropertyValidationError(PropertyError, ValueError):
    """Raised when a property value is outside allowed bounds or enums."""


class PropertySteppingError(PropertyError):
    """Raised when relative exposure stepping fails to reach a target value."""


class CaptureTimeoutError(LupineError):
    """Raised when waiting for a captured image in camera RAM times out."""
