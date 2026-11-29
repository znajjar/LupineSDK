"""Deterministic in-memory Mock PTPTransport for offline testing & CI."""

from __future__ import annotations

import base64
import copy
import io
import json
import struct
import threading
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from PIL import Image

from ..exceptions import DisconnectedError, PTPError, TransportError
from ..protocol.datatypes import (
    pack_ptp_value,
    parse_all_ext_device_props,
    serialize_all_ext_device_props,
    unpack_ptp_value,
)
from ..protocol.opcodes import (
    OC_GET_OBJECT,
    OC_GET_OBJECT_INFO,
    OC_SDIO_CONNECT,
    OC_SDIO_CONTROL_DEVICE,
    OC_SDIO_GET_ALL_EXT_DEVICE_PROP_INFO,
    OC_SDIO_GET_EXT_DEVICE_INFO,
    OC_SDIO_SET_EXT_DEVICE_PROP_VALUE,
    PTP_OBJ_CAPTURED_IMAGE,
    PTP_OBJ_LIVEVIEW,
    PTP_RC_GENERAL_ERROR,
    PTP_RC_INVALID_DEVICE_PROP_VALUE,
    PTP_RC_INVALID_OBJECT_HANDLE,
    PTP_RC_OK,
)
from ..protocol.properties import (
    PROPERTY_NAMES,
    PROP_BATTERY_LEVEL,
    PROP_COMPRESSION,
    PROP_EXPOSURE_BIAS,
    PROP_EXPOSURE_PROGRAM,
    PROP_FLASH_COMP,
    PROP_FOCUS_STEP,
    PROP_F_NUMBER,
    PROP_ISO,
    PROP_LIVEVIEW_STATUS,
    PROP_MOVIE_RECORD,
    PROP_OBJECT_IN_MEMORY,
    PROP_SHUTTER_FULL_PRESS,
    PROP_SHUTTER_HALF_PRESS,
    PROP_SHUTTER_SPEED,
    CameraProperty,
    encode_shutter_speed,
    shutter_to_seconds,
)
from .base import CameraEvent, DeviceInfo, EventCallback, PTPTransport


def _make_sample_jpeg(width: int = 160, height: int = 120, color: tuple[int, int, int] = (90, 95, 88)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _make_sample_arw() -> bytes:
    # Minimal valid little-endian TIFF header ("II*\x00" + IFD0 offset 8 + 0 entries)
    return b"II*\x00\x08\x00\x00\x00\x00\x00\x00\x00" + b"\x00" * 64


def _default_a7iii_properties() -> dict[int, CameraProperty]:
    """Minimal representative A7 III property set when no backup file is supplied."""
    iso_choices = [0xFFFFFF, 100, 125, 160, 200, 250, 320, 400, 500, 640, 800, 1600, 3200, 6400]
    ev_choices = [0, 3000, 2000, 1000, 700, 300, -300, -700, -1000, -2000, -3000]
    return {
        0x5004: CameraProperty(0x5004, "compression_setting", 0x0002, 1, 1, 2, 3, [2, 3, 4, 16, 18, 19, 20]),
        0x5005: CameraProperty(0x5005, "white_balance", 0x0004, 1, 1, 2, 2, [2, 4, 6, 7, 0x8010, 0x8011, 0x8012]),
        0x5007: CameraProperty(0x5007, "f_number", 0x0004, 0, 2, 65535, 400, None, (0, 65535, 1)),
        0x500A: CameraProperty(0x500A, "focus_mode", 0x0004, 0, 2, 1, 0x8006, [1, 2, 0x8004, 0x8005, 0x8006]),
        0x500B: CameraProperty(0x500B, "exposure_metering", 0x0004, 0, 2, 1, 0x8001, [0x8001, 0x8002, 0x8003, 0x8004]),
        0x500E: CameraProperty(0x500E, "exposure_program", 0x0004, 0, 2, 1, 4, [1, 2, 3, 4, 0x8000, 0x8001]),
        0x5010: CameraProperty(0x5010, "exposure_bias", 0x0003, 0, 1, 0, 0, ev_choices),
        0x5013: CameraProperty(0x5013, "drive_mode", 0x0004, 1, 1, 1, 1, [1, 2, 0x8010, 0x8012, 0x8015, 0x8003, 0x8004, 0x8005]),
        0xD200: CameraProperty(0xD200, "flash_compensation", 0x0003, 0, 1, 0, 0, ev_choices),
        0xD201: CameraProperty(0xD201, "dro_hdr", 0x0002, 1, 1, 1, 31, [1, 31, 17, 18, 19, 20, 21, 32]),
        0xD203: CameraProperty(0xD203, "image_size", 0x0002, 1, 1, 4, 1, [1, 2, 3]),
        0xD20D: CameraProperty(0xD20D, "shutter_speed", 0x0006, 0, 1, 0xFFFFFFFF, encode_shutter_speed("0.4"), None, (0, 0xFFFFFFFF, 1)),
        0xD20F: CameraProperty(0xD20F, "color_temperature", 0x0004, 1, 0, 5500, 0, None, (2500, 9900, 100)),
        0xD210: CameraProperty(0xD210, "wb_gm_shift", 0x0002, 1, 1, 128, 192, None, (164, 220, 1)),
        0xD211: CameraProperty(0xD211, "aspect_ratio", 0x0002, 1, 1, 1, 1, [1, 2]),
        0xD215: CameraProperty(0xD215, "object_in_memory", 0x0004, 0, 1, 0, 0, None, (0, 65535, 1)),
        0xD218: CameraProperty(0xD218, "battery_level", 0x0001, 0, 2, -1, 50, None, (-1, 100, 1)),
        0xD21B: CameraProperty(0xD21B, "picture_effect", 0x0004, 1, 1, 0x8000, 0x8000, [0x8000, 0x8010, 0x8030, 0x8060]),
        0xD21C: CameraProperty(0xD21C, "wb_ab_shift", 0x0002, 1, 1, 128, 192, None, (164, 220, 2)),
        0xD21E: CameraProperty(0xD21E, "iso", 0x0006, 0, 1, 0xFFFFFF, 0xFFFFFF, iso_choices),
        0xD221: CameraProperty(0xD221, "liveview_status", 0x0002, 1, 1, 0, 1, [0, 1, 2]),
        0xD222: CameraProperty(0xD222, "liveview_display_effect", 0x0004, 0, 1, 0, 1, [1, 17]),
        0xD22C: CameraProperty(0xD22C, "focus_area", 0x0004, 1, 1, 0, 1, [1, 2, 3, 0x0101, 0x0102, 0x0103, 0x0104]),
        0xD2C1: CameraProperty(0xD2C1, "shutter_half_press", 0x0004, 129, 1, 1, 1, [1, 2]),
        0xD2C2: CameraProperty(0xD2C2, "shutter_full_press", 0x0004, 129, 1, 1, 1, [1, 2]),
        0xD2C3: CameraProperty(0xD2C3, "af_mf_toggle", 0x0004, 129, 1, 1, 1, [1, 2]),
        0xD2C8: CameraProperty(0xD2C8, "movie_record", 0x0004, 129, 1, 1, 1, [1, 2]),
        0xD2C9: CameraProperty(0xD2C9, "ae_lock", 0x0004, 129, 1, 1, 1, [1, 2]),
        0xD2D1: CameraProperty(0xD2D1, "focus_step", 0x0003, 130, 1, 0, 0, None, (-7, 7, 1)),
    }


class MockPTPTransport(PTPTransport):
    """In-memory simulation of Sony A7 III PTP/SDIO protocol for tests and offline dev."""

    def __init__(
        self,
        properties: dict[int, CameraProperty] | None = None,
        ext_device_info: bytes | None = None,
        metadata: dict[str, str] | None = None,
        sample_jpeg: bytes | None = None,
        sample_arw: bytes | None = None,
        liveview_jpeg: bytes | None = None,
    ):
        self._lock = threading.RLock()
        self._open = False
        self._disconnected = False
        self.handshake_phases: list[int] = []
        self.command_log: list[tuple[str, int, tuple[int, ...], Any]] = []
        self.device_info = DeviceInfo(
            device_id=r"\\?\usb#vid_054c&pid_0c34#mock_000000000000#{6ac27878-a6fa-4155-ba85-f98f491d4f33}",
            friendly_name="ILCE-7M3 (Mock)",
            manufacturer="Sony Corporation",
            description="ILCE-7M3",
        )
        self._metadata = metadata or {
            "device_id": self.device_info.device_id,
            "friendly_name": "ILCE-7M3",
            "manufacturer": "Sony Corporation",
            "model": "ILCE-7M3",
            "serial_number": "0000000000000000MOCK7M3",
            "firmware_version": "ILCE-7M3 v4.01",
        }
        self._props = copy.deepcopy(properties) if properties is not None else _default_a7iii_properties()
        self._ext_info_bytes = ext_device_info or struct.pack(
            "<HI" + "H" * len(self._props), 0x00C8, len(self._props), *self._props.keys()
        )
        self._sample_jpeg = sample_jpeg or _make_sample_jpeg(320, 240)
        self._sample_arw = sample_arw or _make_sample_arw()
        self._liveview_jpeg = liveview_jpeg or _make_sample_jpeg(1024, 680)
        self._object_queue: list[bytes] = []
        self._subscribers: dict[int, EventCallback] = {}
        self._next_token = 1
        self._shutter_stops = [
            encode_shutter_speed(s)
            for s in ("1/8000", "1/4000", "1/2000", "1/1000", "1/500", "1/250", "1/125", "1/60", "1/30", "1/15", "1/8", "0.4", "1.0", "2.0", "bulb")
        ]
        self._f_stops = [280, 320, 350, 400, 450, 500, 560, 630, 710, 800, 1100, 1600, 2200]
        self._recording = False
        self._bulb_start: float | None = None
        self.focus_position_counter = 0
        self.on_capture_hook: Callable[[dict[int, CameraProperty]], bytes] | None = None
        # Real Sony A7 III firmware behavior controls for tests
        self._ram_lock_baseline: dict[int, int] = {
            c: self._props[c].is_enabled for c in (0x5004, 0x5013) if c in self._props
        }
        self.af_busy_polls: int = 0
        self.af_should_fail: bool = False
        self.focus_priority: bool = True
        self._af_polls_remaining: int = 0
        self._s2_held: bool = False
        self._s2_saw_focus_lock: bool = False

    @classmethod
    def from_backup(
        cls,
        backup_path: str | Path,
        sample_jpeg: bytes | None = None,
    ) -> "MockPTPTransport":
        """Instantiate a MockPTPTransport pre-loaded from a real Lupine/Alpha3 backup JSON."""
        bak = json.loads(Path(backup_path).read_text(encoding="utf-8"))
        raw_blobs = bak.get("raw_payloads_base64", {})
        if "all_ext_props_0x9209" in raw_blobs:
            props = parse_all_ext_device_props(base64.b64decode(raw_blobs["all_ext_props_0x9209"]))
        else:
            props = {}
            for _, item in bak.get("properties", {}).items():
                props[item["code_int"]] = CameraProperty(
                    code=item["code_int"],
                    name=item["name"],
                    datatype=item["datatype_int"],
                    get_set=item["get_set"],
                    is_enabled=item["is_enabled"],
                    default=item["default"],
                    value=item["value"],
                    allowed_values=item.get("allowed_values"),
                    value_range=tuple(item["value_range"]) if item.get("value_range") else None,
                )
        ext_info = (
            base64.b64decode(raw_blobs["ext_device_info_0x9202"])
            if "ext_device_info_0x9202" in raw_blobs
            else None
        )
        return cls(
            properties=props,
            ext_device_info=ext_info,
            metadata=bak.get("device"),
            sample_jpeg=sample_jpeg,
        )

    @property
    def is_open(self) -> bool:
        return self._open and not self._disconnected

    def open(self) -> None:
        self._disconnected = False
        self._open = True

    def close(self) -> None:
        self._open = False
        self._subscribers.clear()

    def simulate_disconnect(self) -> None:
        """Simulate physical USB unplug and notify subscribers."""
        self._disconnected = True
        self.emit_event(CameraEvent(kind="disconnected", source="mock"))

    def set_dial_mode(self, program_code: int) -> None:
        """Switch simulated mode dial (e.g. 0x0001 M, 0x0003 A, 0x0004 S, 0x0002 P)."""
        with self._lock:
            self._props[PROP_EXPOSURE_PROGRAM].value = program_code
            # Update exposure property lock flags to reflect dial mode
            if program_code == 0x0001:  # Manual
                self._props[PROP_F_NUMBER].is_enabled = 1
                self._props[PROP_SHUTTER_SPEED].is_enabled = 1
                self._props[PROP_EXPOSURE_BIAS].is_enabled = 2
            elif program_code == 0x0003:  # Aperture Priority
                self._props[PROP_F_NUMBER].is_enabled = 1
                self._props[PROP_SHUTTER_SPEED].is_enabled = 2
                self._props[PROP_EXPOSURE_BIAS].is_enabled = 1
            elif program_code == 0x0004:  # Shutter Priority
                self._props[PROP_F_NUMBER].is_enabled = 2
                self._props[PROP_SHUTTER_SPEED].is_enabled = 1
                self._props[PROP_EXPOSURE_BIAS].is_enabled = 1
            else:  # Program Auto
                self._props[PROP_F_NUMBER].is_enabled = 2
                self._props[PROP_SHUTTER_SPEED].is_enabled = 2
                self._props[PROP_EXPOSURE_BIAS].is_enabled = 1

    def emit_event(self, event: CameraEvent) -> None:
        for cb in list(self._subscribers.values()):
            cb(event)

    def _check_open(self) -> None:
        if self._disconnected:
            raise DisconnectedError("Mock camera disconnected.")
        if not self._open:
            raise TransportError("Mock transport is not open.")

    def send_command(
        self, opcode: int, op_params: Sequence[int] = ()
    ) -> tuple[int, list[int]]:
        self._check_open()
        self.command_log.append(("send", opcode, tuple(op_params), None))
        if opcode == OC_SDIO_CONNECT:
            raise PTPError("0x9201 SDIO_Connect requires GETDATA (read_command), not NODATA!")
        return PTP_RC_OK, []

    def read_command(
        self, opcode: int, op_params: Sequence[int] = ()
    ) -> tuple[int, bytes, list[int]]:
        with self._lock:
            self._check_open()
            self.command_log.append(("read", opcode, tuple(op_params), None))

            if opcode == OC_SDIO_CONNECT:
                if op_params:
                    self.handshake_phases.append(int(op_params[0]))
                return PTP_RC_OK, b"\x00" * 8, []

            if opcode == OC_SDIO_GET_EXT_DEVICE_INFO:
                return PTP_RC_OK, self._ext_info_bytes, []

            if opcode == OC_SDIO_GET_ALL_EXT_DEVICE_PROP_INFO:
                if 0xD213 in self._props and self._props[0xD213].value == 7:
                    if self._af_polls_remaining > 0:
                        self._af_polls_remaining -= 1
                    else:
                        self._props[0xD213].value = 3 if self.af_should_fail else 2
                        if self._s2_held and self._props[0xD213].value in (2, 5, 6):
                            self._s2_saw_focus_lock = True
                return PTP_RC_OK, serialize_all_ext_device_props(self._props), []

            if opcode == OC_GET_OBJECT_INFO:
                handle = op_params[0] if op_params else 0
                if handle == PTP_OBJ_LIVEVIEW:
                    return PTP_RC_OK, b"\x00" * 82, []
                if handle == PTP_OBJ_CAPTURED_IMAGE:
                    if not self._object_queue:
                        return PTP_RC_INVALID_OBJECT_HANDLE, b"", []
                    return PTP_RC_OK, b"\x00" * 82, []
                return PTP_RC_INVALID_OBJECT_HANDLE, b"", []

            if opcode == OC_GET_OBJECT:
                handle = op_params[0] if op_params else 0
                if handle == PTP_OBJ_LIVEVIEW:
                    header = struct.pack("<II", 16, len(self._liveview_jpeg)) + b"\x00" * 8
                    return PTP_RC_OK, header + self._liveview_jpeg, []
                if handle == PTP_OBJ_CAPTURED_IMAGE:
                    if not self._object_queue:
                        return PTP_RC_INVALID_OBJECT_HANDLE, b"", []
                    obj = self._object_queue.pop(0)
                    self._sync_object_in_memory()
                    return PTP_RC_OK, obj, []
                return PTP_RC_INVALID_OBJECT_HANDLE, b"", []

            return PTP_RC_GENERAL_ERROR, b"", []

    def _sync_object_in_memory(self) -> None:
        has_obj = bool(self._object_queue)
        if PROP_OBJECT_IN_MEMORY in self._props:
            # Real Sony A7 III reports 0x8001 whenever >=1 object sits at the FIFO head
            self._props[PROP_OBJECT_IN_MEMORY].value = 0x8001 if has_obj else 0
        # Real Sony A7 III locks compression & drive mode to RO while RAM has undrained objects
        for code, base_enabled in self._ram_lock_baseline.items():
            if code in self._props:
                self._props[code].is_enabled = 0 if has_obj else base_enabled

    def _step_list(self, prop: CameraProperty, choices: list[Any], delta: int, reverse: bool = False) -> None:
        if prop.value not in choices:
            # Find nearest
            cur_idx = 0
        else:
            cur_idx = choices.index(prop.value)
        step = -delta if reverse else delta
        new_idx = max(0, min(len(choices) - 1, cur_idx + step))
        prop.value = choices[new_idx]

    def write_command(
        self, opcode: int, data: bytes, op_params: Sequence[int] = ()
    ) -> tuple[int, list[int]]:
        with self._lock:
            self._check_open()
            code = op_params[0] if op_params else 0

            if opcode == OC_SDIO_SET_EXT_DEVICE_PROP_VALUE:
                prop = self._props.get(code)
                if prop is None or prop.get_set != 1 or prop.is_enabled != 1:
                    self.command_log.append(("write", opcode, tuple(op_params), data))
                    return PTP_RC_INVALID_DEVICE_PROP_VALUE, []
                val, _ = unpack_ptp_value(prop.datatype, data, 0)
                if prop.allowed_values is not None and val not in prop.allowed_values:
                    return PTP_RC_INVALID_DEVICE_PROP_VALUE, []
                if prop.value_range is not None:
                    mn, mx, _ = prop.value_range
                    if not mn <= val <= mx:
                        return PTP_RC_INVALID_DEVICE_PROP_VALUE, []
                prop.value = val
                # Enabling Color Temp / Filter (0x8012) unlocks 0xD20F
                if code == 0x5005 and 0xD20F in self._props:
                    if val == 0x8012:
                        self._props[0xD20F].is_enabled = 1
                        if self._props[0xD20F].value == 0:
                            self._props[0xD20F].value = 5500
                    else:
                        self._props[0xD20F].is_enabled = 0
                self.command_log.append(("write", opcode, tuple(op_params), val))
                self.emit_event(
                    CameraEvent(kind="property_changed", event_code=0xC203, params=[code], source="mock")
                )
                return PTP_RC_OK, []

            if opcode == OC_SDIO_CONTROL_DEVICE:
                prop = self._props.get(code)
                if prop is None:
                    return PTP_RC_INVALID_DEVICE_PROP_VALUE, []
                if len(data) == 2:
                    val = struct.unpack("<h", data)[0]
                else:
                    val, _ = unpack_ptp_value(prop.datatype, data, 0)
                self.command_log.append(("control", opcode, tuple(op_params), val))

                if code == PROP_SHUTTER_FULL_PRESS:
                    if val == 2:
                        self._bulb_start = time.monotonic()
                        self._s2_held = True
                        self._s2_saw_focus_lock = (
                            0xD213 in self._props and self._props[0xD213].value in (2, 5, 6)
                        )
                    elif val == 1:
                        focus_mode = self._props[0x500A].value if 0x500A in self._props else 0x0001
                        can_fire = (
                            (not self.focus_priority)
                            or (focus_mode == 0x0001)
                            or self._s2_saw_focus_lock
                        )
                        self._s2_held = False
                        self._s2_saw_focus_lock = False
                        if can_fire:
                            comp = (
                                self._props[PROP_COMPRESSION].value
                                if PROP_COMPRESSION in self._props
                                else 3
                            )
                            jpg = (
                                self.on_capture_hook(self._props)
                                if self.on_capture_hook
                                else self._sample_jpeg
                            )
                            if comp == 16:  # RAW only
                                self._object_queue.append(self._sample_arw)
                            elif comp in (18, 19, 20):  # RAW + JPEG
                                self._object_queue.append(self._sample_arw)
                                self._object_queue.append(jpg)
                            else:
                                self._object_queue.append(jpg)
                            self._sync_object_in_memory()
                            self.emit_event(
                                CameraEvent(
                                    kind="object_added",
                                    event_code=0xC201,
                                    params=[PTP_OBJ_CAPTURED_IMAGE],
                                    source="mock",
                                )
                            )
                    return PTP_RC_OK, []

                if code == PROP_SHUTTER_HALF_PRESS:
                    if 0xD213 in self._props:
                        if val == 2:
                            if self.af_busy_polls > 0:
                                self._props[0xD213].value = 7  # Busy
                                self._af_polls_remaining = self.af_busy_polls
                            else:
                                self._props[0xD213].value = 3 if self.af_should_fail else 2
                                self._af_polls_remaining = 0
                        else:
                            self._props[0xD213].value = 1  # Not Focused
                            self._af_polls_remaining = 0
                    return PTP_RC_OK, []

                if code == PROP_FOCUS_STEP:
                    self.focus_position_counter += int(val)
                    return PTP_RC_OK, []

                if code == PROP_MOVIE_RECORD and val == 2:
                    self._recording = not self._recording
                    return PTP_RC_OK, []

                if code == PROP_ISO and prop.allowed_values:
                    self._step_list(prop, prop.allowed_values, int(val))
                    return PTP_RC_OK, []

                if code in (PROP_EXPOSURE_BIAS, PROP_FLASH_COMP) and prop.allowed_values:
                    ordered = sorted(prop.allowed_values)
                    self._step_list(prop, ordered, int(val))
                    return PTP_RC_OK, []

                if code == PROP_SHUTTER_SPEED:
                    ordered = sorted(self._shutter_stops, key=shutter_to_seconds)
                    if prop.value not in ordered:
                        ordered.append(prop.value)
                        ordered.sort(key=shutter_to_seconds)
                    # Match A7 III hardware: +1 = faster shutter (smaller index), -1 = slower
                    self._step_list(prop, ordered, int(val), reverse=True)
                    return PTP_RC_OK, []

                if code == PROP_F_NUMBER:
                    ordered = sorted(set(self._f_stops + [prop.value]))
                    self._step_list(prop, ordered, int(val))
                    return PTP_RC_OK, []

                return PTP_RC_OK, []

            return PTP_RC_GENERAL_ERROR, []

    def get_supported_vendor_opcodes(self) -> list[int]:
        self._check_open()
        return [0x9207, 0x9209, 0x9201, 0x9202, 0x9205]

    def get_device_metadata(self) -> dict[str, str]:
        self._check_open()
        return dict(self._metadata)

    def subscribe_events(self, callback: EventCallback) -> Any:
        token = self._next_token
        self._next_token += 1
        self._subscribers[token] = callback
        return token

    def unsubscribe_events(self, token: Any) -> None:
        self._subscribers.pop(token, None)
