"""Standard PTP and Sony SDIO vendor opcodes, response codes, and event codes."""

from __future__ import annotations

# Standard PTP opcodes executed directly over WPD MTP_EXT
OC_GET_OBJECT_INFO = 0x1008
OC_GET_OBJECT = 0x1009

# Sony SDIO vendor PTP opcodes
OC_SDIO_CONNECT = 0x9201
OC_SDIO_GET_EXT_DEVICE_INFO = 0x9202
OC_SDIO_SET_EXT_DEVICE_PROP_VALUE = 0x9205
OC_SDIO_CONTROL_DEVICE = 0x9207
OC_SDIO_GET_ALL_EXT_DEVICE_PROP_INFO = 0x9209

# Standard PTP response codes
PTP_RC_OK = 0x2001
PTP_RC_GENERAL_ERROR = 0x2002
PTP_RC_INVALID_OBJECT_HANDLE = 0x2009
PTP_RC_ACCESS_DENIED = 0x200F
PTP_RC_DEVICE_BUSY = 0x2019
PTP_RC_INVALID_DEVICE_PROP_VALUE = 0x201C

PTP_RESPONSE_NAMES: dict[int, str] = {
    PTP_RC_OK: "OK",
    PTP_RC_GENERAL_ERROR: "GeneralError",
    PTP_RC_INVALID_OBJECT_HANDLE: "InvalidObjectHandle",
    PTP_RC_ACCESS_DENIED: "AccessDenied",
    PTP_RC_DEVICE_BUSY: "DeviceBusy",
    PTP_RC_INVALID_DEVICE_PROP_VALUE: "InvalidDevicePropValue",
}

# Sony vendor event codes
EC_SONY_OBJECT_ADDED = 0xC201
EC_SONY_OBJECT_REMOVED = 0xC202
EC_SONY_PROPERTY_CHANGED = 0xC203

# Special Sony virtual PTP object handles
PTP_OBJ_CAPTURED_IMAGE = 0xFFFFC001
PTP_OBJ_LIVEVIEW = 0xFFFFC002

# WPD string object IDs corresponding to the virtual handles
WPD_OBJ_CAPTURED_IMAGE = "oFFFFC001"
WPD_OBJ_LIVEVIEW = "oFFFFC002"


def format_ptp_rc(code: int) -> str:
    """Return a human-readable hex + name label for a PTP response code."""
    name = PTP_RESPONSE_NAMES.get(code)
    return f"0x{code:04X} ({name})" if name else f"0x{code:04X}"
