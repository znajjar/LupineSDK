"""Binary PTP/SDIO payload parsers, packers, and LiveView/image codecs."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Any

from ..exceptions import PTPError
from .properties import PROPERTY_NAMES, CameraProperty

PTP_FMT: dict[int, tuple[str, int]] = {
    0x0001: ("<b", 1),  # INT8
    0x0002: ("<B", 1),  # UINT8
    0x0003: ("<h", 2),  # INT16
    0x0004: ("<H", 2),  # UINT16
    0x0005: ("<i", 4),  # INT32
    0x0006: ("<I", 4),  # UINT32
    0x0007: ("<q", 8),  # INT64
    0x0008: ("<Q", 8),  # UINT64
}


@dataclass
class ExtDeviceInfo:
    """Decoded payload from Sony SDIO_GetExtDeviceInfo (0x9202)."""

    protocol_version: int
    supported_properties: list[int]


def unpack_ptp_value(datatype: int, buf: bytes, offset: int) -> tuple[Any, int]:
    """Unpack a single PTP-encoded value from `buf` at `offset`."""
    if datatype in PTP_FMT:
        fmt, size = PTP_FMT[datatype]
        return struct.unpack_from(fmt, buf, offset)[0], offset + size
    if datatype == 0xFFFF:  # PTP String (length-prefixed UTF-16LE)
        count = buf[offset]
        offset += 1
        raw = buf[offset : offset + count * 2]
        return raw.decode("utf-16le", errors="replace").rstrip("\x00"), offset + count * 2
    raise PTPError(f"Unsupported PTP datatype: 0x{datatype:04X}")


def pack_ptp_value(datatype: int, value: Any) -> bytes:
    """Pack a Python value into Sony PTP binary format."""
    if datatype in PTP_FMT:
        fmt, _ = PTP_FMT[datatype]
        return struct.pack(fmt, int(value))
    if datatype == 0xFFFF:
        text = str(value) + "\x00"
        encoded = text.encode("utf-16le")
        return bytes([len(text)]) + encoded
    raise PTPError(f"Unsupported PTP datatype: 0x{datatype:04X}")


def parse_ext_device_info(data: bytes) -> ExtDeviceInfo:
    """Decode Sony SDIO_GetExtDeviceInfo (0x9202) payload."""
    if len(data) < 6:
        raise PTPError(f"ExtDeviceInfo payload too short ({len(data)} bytes)")
    version, count = struct.unpack_from("<HI", data, 0)
    props: list[int] = []
    offset = 6
    while offset + 2 <= len(data) and len(props) < count:
        props.append(struct.unpack_from("<H", data, offset)[0])
        offset += 2
    return ExtDeviceInfo(protocol_version=version, supported_properties=props)


def parse_all_ext_device_props(data: bytes) -> dict[int, CameraProperty]:
    """Decode Sony SDIO_GetAllExtDevicePropInfo (0x9209) binary stream."""
    if len(data) < 8:
        raise PTPError(f"AllExtDevicePropInfo payload too short ({len(data)} bytes)")
    count = struct.unpack_from("<Q", data, 0)[0]
    offset = 8
    props: dict[int, CameraProperty] = {}

    for _ in range(count):
        code, datatype, get_set, is_enabled = struct.unpack_from("<HHBB", data, offset)
        offset += 6
        default, offset = unpack_ptp_value(datatype, data, offset)
        current, offset = unpack_ptp_value(datatype, data, offset)
        form_flag = data[offset]
        offset += 1

        allowed = None
        val_range = None
        if form_flag == 1:  # Range (min, max, step)
            mn, offset = unpack_ptp_value(datatype, data, offset)
            mx, offset = unpack_ptp_value(datatype, data, offset)
            st, offset = unpack_ptp_value(datatype, data, offset)
            val_range = (mn, mx, st)
        elif form_flag == 2:  # Enum (uint16 count + values)
            enum_count = struct.unpack_from("<H", data, offset)[0]
            offset += 2
            allowed = []
            for _ in range(enum_count):
                v, offset = unpack_ptp_value(datatype, data, offset)
                allowed.append(v)

        props[code] = CameraProperty(
            code=code,
            name=PROPERTY_NAMES.get(code, f"prop_0x{code:04x}"),
            datatype=datatype,
            get_set=get_set,
            is_enabled=is_enabled,
            default=default,
            value=current,
            allowed_values=allowed,
            value_range=val_range,
        )

    return props


def serialize_all_ext_device_props(props: dict[int, CameraProperty]) -> bytes:
    """Serialize a dict of CameraProperty back into Sony 0x9209 binary format."""
    parts = [struct.pack("<Q", len(props))]
    for prop in props.values():
        parts.append(struct.pack("<HHBB", prop.code, prop.datatype, prop.get_set, prop.is_enabled))
        parts.append(pack_ptp_value(prop.datatype, prop.default))
        parts.append(pack_ptp_value(prop.datatype, prop.value))
        if prop.value_range is not None:
            parts.append(b"\x01")
            for v in prop.value_range:
                parts.append(pack_ptp_value(prop.datatype, v))
        elif prop.allowed_values is not None:
            parts.append(b"\x02")
            parts.append(struct.pack("<H", len(prop.allowed_values)))
            for v in prop.allowed_values:
                parts.append(pack_ptp_value(prop.datatype, v))
        else:
            parts.append(b"\x00")
    return b"".join(parts)


def extract_jpeg(payload: bytes) -> bytes:
    """Extract the embedded JPEG frame from a raw camera buffer."""
    start = payload.find(b"\xff\xd8")
    if start == -1:
        raise PTPError("No JPEG SOI marker found in camera payload.")
    end = payload.rfind(b"\xff\xd9")
    if end == -1 or end <= start:
        return payload[start:]
    return payload[start : end + 2]


def extract_liveview_jpeg(raw: bytes) -> tuple[bytes, bytes]:
    """Extract (jpeg_bytes, metadata_header_bytes) from Sony 0xFFFFC002 LiveView payload."""
    if len(raw) >= 8:
        offset, size = struct.unpack_from("<II", raw, 0)
        if 8 <= offset < len(raw) and raw[offset : offset + 2] == b"\xff\xd8":
            slice_end = offset + size if offset + size <= len(raw) else len(raw)
            return extract_jpeg(raw[offset:slice_end]), raw[:offset]
    return extract_jpeg(raw), b""


def detect_image_format(data: bytes) -> tuple[str, str]:
    """Identify image format and file extension from leading magic bytes."""
    if data[:2] == b"\xff\xd8":
        return "JPEG", ".jpg"
    if data[:4] in (b"II*\x00", b"MM\x00*"):
        return "ARW", ".arw"
    return "BIN", ".bin"
