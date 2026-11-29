"""High-level LupineCamera SDK controller for Sony Alpha cameras (ILCE-7M3)."""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

from . import backup as _backup
from .events import EventBus, EventMode, EventMonitor
from .exceptions import (
    CaptureTimeoutError,
    DisconnectedError,
    PTPError,
    PropertyNotWritableError,
    PropertySteppingError,
    PropertyValidationError,
)
from .liveview import LiveViewFrame, LiveViewStream
from .protocol.datatypes import (
    detect_image_format,
    extract_liveview_jpeg,
    pack_ptp_value,
    parse_all_ext_device_props,
    parse_ext_device_info,
)
from .protocol.opcodes import (
    OC_GET_OBJECT,
    OC_GET_OBJECT_INFO,
    OC_SDIO_CONNECT,
    OC_SDIO_CONTROL_DEVICE,
    OC_SDIO_GET_ALL_EXT_DEVICE_PROP_INFO,
    OC_SDIO_GET_EXT_DEVICE_INFO,
    OC_SDIO_SET_EXT_DEVICE_PROP_VALUE,
    PTP_OBJ_CAPTURED_IMAGE,
    PTP_OBJ_LIVEVIEW,
    PTP_RC_ACCESS_DENIED,
    PTP_RC_DEVICE_BUSY,
    PTP_RC_OK,
    format_ptp_rc,
)
from .protocol.properties import (
    ASPECT_RATIO_ALIASES,
    ASPECT_RATIO_MAP,
    COMPRESSION_ALIASES,
    COMPRESSION_MAP,
    DRIVE_MODE_ALIASES,
    DRIVE_MODE_MAP,
    DRO_HDR_ALIASES,
    DRO_HDR_MAP,
    FOCUS_AREA_ALIASES,
    FOCUS_AREA_MAP,
    IMAGE_SIZE_ALIASES,
    IMAGE_SIZE_MAP,
    PICTURE_EFFECT_ALIASES,
    PICTURE_EFFECT_MAP,
    PROP_AE_LOCK,
    PROP_AF_MF_TOGGLE,
    PROP_ASPECT_RATIO,
    PROP_BATTERY_LEVEL,
    PROP_COLOR_TEMP,
    PROP_COMPRESSION,
    PROP_DRO_HDR,
    PROP_EXPOSURE_BIAS,
    PROP_EXPOSURE_PROGRAM,
    PROP_FLASH_COMP,
    PROP_FOCUS_AREA,
    PROP_FOCUS_FOUND,
    PROP_FOCUS_MAGNIFIER,
    PROP_FOCUS_MAGNIFIER_CANCEL,
    PROP_FOCUS_MODE,
    PROP_FOCUS_POSITION,
    PROP_FOCUS_STEP,
    PROP_F_NUMBER,
    PROP_IMAGE_SIZE,
    PROP_ISO,
    PROP_LIVEVIEW_DISPLAY_EFFECT,
    PROP_LIVEVIEW_STATUS,
    PROP_MOVIE_RECORD,
    PROP_OBJECT_IN_MEMORY,
    PROP_PICTURE_EFFECT,
    PROP_REMOTE_KEY_DOWN,
    PROP_REMOTE_KEY_LEFT,
    PROP_REMOTE_KEY_RIGHT,
    PROP_REMOTE_KEY_UP,
    PROP_SHUTTER_FULL_PRESS,
    PROP_SHUTTER_HALF_PRESS,
    PROP_SHUTTER_SPEED,
    PROP_STILL_CAPTURE_MODE,
    PROP_WB_AB_SHIFT,
    PROP_WB_GM_SHIFT,
    PROP_WHITE_BALANCE,
    PROP_ZOOM_CONTROL,
    STEPPABLE_EXPOSURE_PROPS,
    WHITE_BALANCE_ALIASES,
    WHITE_BALANCE_MAP,
    CameraProperty,
    encode_iso,
    encode_shutter_speed,
    parse_wb_ab_shift,
    parse_wb_gm_shift,
    resolve_enum_alias,
    shutter_to_seconds,
)
from .transport import default_transport, find_sony_cameras
from .transport.base import CameraEvent, EventCallback, PTPTransport
from .transport.mock import MockPTPTransport


@dataclass
class CapturedFile:
    """Single downloaded image file from a camera shutter trigger."""

    data: bytes
    format: str  # "JPEG", "ARW", "BIN"
    extension: str  # ".jpg", ".arw", ".bin"
    path: Path | None = None


@dataclass
class CaptureResult:
    """Result of a camera capture (handles single JPEG, RAW, or dual RAW + JPEG)."""

    files: list[CapturedFile]
    elapsed_seconds: float = 0.0

    def __bool__(self) -> bool:
        return bool(self.files)

    @property
    def primary(self) -> CapturedFile | None:
        return self.files[0] if self.files else None

    @property
    def jpeg(self) -> CapturedFile | None:
        for f in self.files:
            if f.format == "JPEG":
                return f
        return None

    @property
    def raw(self) -> CapturedFile | None:
        for f in self.files:
            if f.format == "ARW":
                return f
        return None

    @property
    def data(self) -> bytes | None:
        """Convenience bytes accessor (prefers JPEG in RAW+JPEG mode, else first file)."""
        j = self.jpeg
        if j is not None:
            return j.data
        return self.files[0].data if self.files else None


class LupineCamera:
    """Full-featured USB SDK controller for Sony Alpha cameras (ILCE-7M3)."""

    def __init__(
        self,
        transport: PTPTransport | None = None,
        device_id: str | None = None,
        auto_reconnect: bool = False,
    ) -> None:
        self.transport: PTPTransport = (
            transport if transport is not None else default_transport(device_id=device_id)
        )
        self.auto_reconnect = auto_reconnect
        self._connected = False
        self._props_cache: dict[int, CameraProperty] = {}
        self.protocol_version: int = 0
        self.event_bus = EventBus()
        self._event_monitor: EventMonitor | None = None

    @classmethod
    def discover(cls) -> list[dict[str, str]]:
        """Discover connected Sony cameras available via the native OS transport."""
        return [
            {
                "device_id": d.device_id,
                "friendly_name": d.friendly_name,
                "manufacturer": d.manufacturer,
                "description": d.description,
            }
            for d in find_sony_cameras()
        ]

    @classmethod
    def from_mock(
        cls, backup_path: str | Path | None = None, **kwargs: Any
    ) -> "LupineCamera":
        """Create a LupineCamera backed by MockPTPTransport (optionally seeded from a backup)."""
        if backup_path is not None:
            transport = MockPTPTransport.from_backup(backup_path)
        else:
            transport = MockPTPTransport()
        return cls(transport=transport, **kwargs)

    @property
    def device_info(self):
        return self.transport.device_info

    @property
    def is_connected(self) -> bool:
        return self._connected and self.transport.is_open

    # --- Connection lifecycle ---

    def connect(self, ready_timeout: float = 5.0) -> None:
        """Open transport, perform 3-phase Sony SDIO_Connect handshake, and load properties."""
        if self._connected and self.transport.is_open:
            return
        self.transport.open()
        self._check_rc(
            self.transport.read_command(OC_SDIO_CONNECT, [1, 0, 0])[0],
            "SDIO_Connect(1)",
        )
        self._check_rc(
            self.transport.read_command(OC_SDIO_CONNECT, [2, 0, 0])[0],
            "SDIO_Connect(2)",
        )
        rc, info_raw, _ = self.transport.read_command(
            OC_SDIO_GET_EXT_DEVICE_INFO, [0xC8]
        )
        self._check_rc(rc, "SDIO_GetExtDeviceInfo")
        ext_info = parse_ext_device_info(info_raw)
        self.protocol_version = ext_info.protocol_version
        self._check_rc(
            self.transport.read_command(OC_SDIO_CONNECT, [3, 0, 0])[0],
            "SDIO_Connect(3)",
        )
        self._connected = True

        # Wait for cold-wake PC Remote initialization so liveview & exposure/WB fields populate
        deadline = time.monotonic() + ready_timeout
        while True:
            props = self.get_all_properties()
            lv = props.get(PROP_LIVEVIEW_STATUS)
            wb = props.get(PROP_WHITE_BALANCE)
            iso = props.get(PROP_ISO)
            shutter = props.get(PROP_SHUTTER_SPEED)
            if (
                lv is not None
                and lv.value == 1
                and wb is not None
                and wb.value != 0
                and iso is not None
                and iso.value != 0
                and shutter is not None
                and shutter.value != 0xFFFFFFFF
            ):
                break
            if time.monotonic() >= deadline:
                break
            time.sleep(0.15)

    def disconnect(self) -> None:
        """Stop event monitoring and close the transport session."""
        self.stop_events()
        self._connected = False
        self.transport.close()

    def reconnect(self, retries: int = 3, delay: float = 1.0) -> None:
        """Close and re-establish the Sony PC Remote USB session."""
        self.disconnect()
        last_exc: Exception | None = None
        for attempt in range(retries):
            try:
                self.connect()
                return
            except Exception as exc:
                last_exc = exc
                if attempt + 1 < retries:
                    time.sleep(delay)
        raise DisconnectedError(f"Failed to reconnect after {retries} attempts: {last_exc}") from last_exc

    def __enter__(self) -> "LupineCamera":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.disconnect()

    @staticmethod
    def _check_rc(rc: int, label: str) -> None:
        if rc != PTP_RC_OK:
            raise PTPError(
                f"{label} returned PTP response {format_ptp_rc(rc)}",
                response_code=rc,
            )

    def _with_reconnect(self, fn: Callable[[], Any]) -> Any:
        try:
            return fn()
        except DisconnectedError:
            if not self.auto_reconnect:
                raise
            self.reconnect()
            return fn()

    # --- Event Bus & Monitor ---

    def on(self, event_kind: str, callback: EventCallback) -> Callable[[], None]:
        """Subscribe to camera events ('object_added', 'property_changed', 'disconnected', '*')."""
        return self.event_bus.on(event_kind, callback)

    def off(self, event_kind: str, callback: EventCallback) -> None:
        self.event_bus.off(event_kind, callback)

    def start_events(
        self, mode: EventMode = "hybrid", poll_interval: float = 0.25
    ) -> EventMonitor:
        """Start monitoring async WPD push events and/or property diffs."""
        if self._event_monitor is not None and self._event_monitor.is_running:
            return self._event_monitor
        self._event_monitor = EventMonitor(
            self, bus=self.event_bus, mode=mode, poll_interval=poll_interval
        )
        self._event_monitor.start()
        return self._event_monitor

    def stop_events(self) -> None:
        if self._event_monitor is not None:
            self._event_monitor.stop()
            self._event_monitor = None

    def monitor_events(
        self, mode: EventMode = "hybrid", poll_interval: float = 0.25
    ) -> EventMonitor:
        """Return an EventMonitor context manager bound to this camera's EventBus."""
        return EventMonitor(self, bus=self.event_bus, mode=mode, poll_interval=poll_interval)

    # --- Property Read / Write / Control ---

    def get_all_properties(self) -> dict[int, CameraProperty]:
        """Fetch and decode all extended Sony device properties (opcode 0x9209)."""

        def _do():
            rc, data, _ = self.transport.read_command(
                OC_SDIO_GET_ALL_EXT_DEVICE_PROP_INFO, []
            )
            self._check_rc(rc, "SDIO_GetAllExtDevicePropInfo")
            props = parse_all_ext_device_props(data)
            self._props_cache = props
            return props

        return self._with_reconnect(_do)

    def get_property(self, code_or_name: int | str, refresh: bool = True) -> CameraProperty:
        """Look up a property by integer code or canonical name."""
        props = (
            self.get_all_properties()
            if refresh or not self._props_cache
            else self._props_cache
        )
        if isinstance(code_or_name, int):
            if code_or_name not in props:
                raise KeyError(f"Unknown property code 0x{code_or_name:04X}")
            return props[code_or_name]
        needle = code_or_name.lower()
        for prop in props.values():
            if prop.name.lower() == needle:
                return prop
        raise KeyError(f"Unknown property name: {code_or_name}")

    def get_status(self) -> dict[str, Any]:
        """Return a human-readable snapshot of key camera settings."""
        props = self.get_all_properties()

        def fmt(code: int) -> str:
            return props[code].formatted if code in props else "N/A"

        return {
            "model": self.device_info.friendly_name or "ILCE-7M3",
            "battery": fmt(PROP_BATTERY_LEVEL),
            "mode": fmt(PROP_EXPOSURE_PROGRAM),
            "f_number": fmt(PROP_F_NUMBER),
            "shutter_speed": fmt(PROP_SHUTTER_SPEED),
            "iso": fmt(PROP_ISO),
            "exposure_bias": fmt(PROP_EXPOSURE_BIAS),
            "white_balance": fmt(PROP_WHITE_BALANCE),
            "color_temperature": fmt(PROP_COLOR_TEMP),
            "wb_ab_shift": fmt(PROP_WB_AB_SHIFT),
            "wb_gm_shift": fmt(PROP_WB_GM_SHIFT),
            "dro_hdr": fmt(PROP_DRO_HDR),
            "compression": fmt(PROP_COMPRESSION),
            "image_size": fmt(PROP_IMAGE_SIZE),
            "aspect_ratio": fmt(PROP_ASPECT_RATIO),
            "drive_mode": fmt(PROP_STILL_CAPTURE_MODE),
            "focus_mode": fmt(PROP_FOCUS_MODE),
            "focus_area": fmt(PROP_FOCUS_AREA),
            "picture_effect": fmt(PROP_PICTURE_EFFECT),
            "liveview_status": fmt(PROP_LIVEVIEW_STATUS),
            "objects_in_memory": (
                props[PROP_OBJECT_IN_MEMORY].value
                if PROP_OBJECT_IN_MEMORY in props
                else 0
            ),
        }

    def _wait_for_property_value(
        self,
        code: int,
        expected: Any,
        timeout: float = 1.2,
        poll_interval: float = 0.08,
    ) -> CameraProperty:
        """Poll 0x9209 until `code` reflects `expected` or `timeout` expires."""
        deadline = time.monotonic() + timeout
        prop = self.get_property(code, refresh=True)
        while prop.value != expected and time.monotonic() < deadline:
            time.sleep(poll_interval)
            prop = self.get_property(code, refresh=True)
        return prop

    def set_property(
        self,
        code: int,
        value: Any,
        commit_delay: float = 0.0,
        wait_for_commit: bool = False,
        commit_timeout: float = 1.2,
    ) -> None:
        """Write a Sony device property directly via 0x9205."""
        if code not in self._props_cache:
            self.get_all_properties()
        prop = self._props_cache[code]
        if prop.is_enabled != 1 or prop.get_set != 1:
            raise PropertyNotWritableError(
                f"Property {prop.name} (0x{code:04X}) is not writable in current camera mode "
                f"(get_set={prop.get_set}, is_enabled={prop.is_enabled})."
            )
        if prop.allowed_values is not None and value not in prop.allowed_values:
            raise PropertyValidationError(
                f"Value {value!r} is not allowed for {prop.name} (0x{code:04X})."
            )
        if prop.value_range is not None:
            mn, mx, _ = prop.value_range
            if not mn <= value <= mx:
                raise PropertyValidationError(
                    f"Value {value!r} out of range [{mn}..{mx}] for {prop.name} (0x{code:04X})."
                )
        payload = pack_ptp_value(prop.datatype, value)
        rc, _ = self.transport.write_command(
            OC_SDIO_SET_EXT_DEVICE_PROP_VALUE, payload, [code]
        )
        self._check_rc(rc, f"SDIO_SetExtDevicePropValue(0x{code:04X})")
        if commit_delay > 0:
            time.sleep(commit_delay)
        if wait_for_commit:
            self._wait_for_property_value(code, value, timeout=commit_timeout)

    def control_device(
        self, code: int, value: int, datatype_override: int | None = None
    ) -> None:
        """Send a Sony ControlDevice command (opcode 0x9207)."""
        if datatype_override is not None:
            datatype = datatype_override
        else:
            if code not in self._props_cache:
                self.get_all_properties()
            datatype = (
                self._props_cache[code].datatype if code in self._props_cache else 0x0004
            )
        payload = pack_ptp_value(datatype, value)
        rc, _ = self.transport.write_command(OC_SDIO_CONTROL_DEVICE, payload, [code])
        self._check_rc(rc, f"SDIO_ControlDevice(0x{code:04X})")

    # --- Exposure Relative Dial Stepping (0x9207) ---

    def _wait_for_step_change(
        self, code: int, prev_val: Any, timeout: float = 1.0, poll_interval: float = 0.08
    ) -> CameraProperty:
        """Poll 0x9209 after a 0x9207 relative step until value changes or timeout expires."""
        deadline = time.monotonic() + timeout
        prop = self.get_property(code, refresh=True)
        while prop.value == prev_val and time.monotonic() < deadline:
            time.sleep(poll_interval)
            prop = self.get_property(code, refresh=True)
        return prop

    def step_property(
        self, code: int, steps: int, step_timeout: float = 1.0
    ) -> CameraProperty:
        """Send signed relative dial steps (+N / -N) to a steppable exposure property."""
        if steps == 0:
            return self.get_property(code, refresh=True)
        prop = self.get_property(code, refresh=True)
        if prop.is_enabled != 1:
            mode = self._props_cache.get(PROP_EXPOSURE_PROGRAM)
            mode_str = mode.formatted if mode else "current mode"
            raise PropertyNotWritableError(
                f"{prop.name} (0x{code:04X}) is locked in {mode_str}."
            )
        direction = 1 if steps > 0 else -1
        for _ in range(abs(steps)):
            prev_val = prop.value
            self.control_device(code, direction, datatype_override=0x0003)  # INT16 (<h)
            prop = self._wait_for_step_change(code, prev_val, timeout=step_timeout)
        return prop

    @staticmethod
    def _exposure_rank(code: int, prop: CameraProperty, val: int) -> float:
        """Return a comparable numeric rank so we know if stepping moved closer/farther."""
        if code == PROP_SHUTTER_SPEED:
            return shutter_to_seconds(val)
        if code == PROP_ISO:
            if prop.allowed_values and val in prop.allowed_values:
                return float(prop.allowed_values.index(val))
            return -1.0 if (val & 0xFFFFFF) == 0xFFFFFF else float(val & 0xFFFFFF)
        if code in (PROP_EXPOSURE_BIAS, PROP_FLASH_COMP):
            return float(val)
        if code == PROP_F_NUMBER:
            return float(val)
        return float(val)

    def step_to_value(
        self,
        code: int,
        target_val: int,
        max_steps: int = 60,
        step_timeout: float = 1.0,
        allow_closest: bool = False,
    ) -> CameraProperty:
        """Set or step an exposure property (`ISO`, `Shutter`, `F-Number`, `EV`, `Flash Comp`)."""
        prop = self.get_property(code, refresh=True)
        if prop.is_enabled != 1:
            mode = self._props_cache.get(PROP_EXPOSURE_PROGRAM)
            mode_str = mode.formatted if mode else "current mode"
            raise PropertyNotWritableError(
                f"{prop.name} (0x{code:04X}) is locked in {mode_str}."
            )
        if prop.get_set == 0x01:
            self.set_property(code, target_val, wait_for_commit=True)
            return self.get_property(code, refresh=True)
        if code not in STEPPABLE_EXPOSURE_PROPS:
            raise PropertyNotWritableError(
                f"{prop.name} (0x{code:04X}) is read-only and cannot be stepped."
            )
        if prop.value == target_val:
            return prop

        # Validate enum targets when discrete allowed_values are provided
        if (
            not allow_closest
            and prop.allowed_values is not None
            and target_val not in prop.allowed_values
        ):
            raise PropertyValidationError(
                f"Target value {target_val!r} is not in camera's supported stops for {prop.name}."
            )

        target_rank = self._exposure_rank(code, prop, target_val)
        cur_rank = self._exposure_rank(code, prop, prop.value)
        # On A7 III, Shutter +1 moves toward faster (shorter seconds) and -1 toward slower
        if code == PROP_SHUTTER_SPEED:
            direction = -1 if target_rank > cur_rank else 1
        else:
            direction = 1 if target_rank > cur_rank else -1

        stalled_count = 0
        flipped = False
        prev_val = prop.value
        prev_dist = abs(target_rank - cur_rank)

        for step_idx in range(max_steps):
            self.control_device(code, direction, datatype_override=0x0003)
            prop = self._wait_for_step_change(code, prev_val, timeout=step_timeout)
            if prop.value == target_val:
                return prop

            new_rank = self._exposure_rank(code, prop, prop.value)
            new_dist = abs(target_rank - new_rank)

            if prop.value == prev_val:
                stalled_count += 1
                if stalled_count >= 2:
                    # Try opposite direction once in case initial sign hit a wall on step 0
                    if step_idx <= 1 and not flipped:
                        direction = -direction
                        flipped = True
                        stalled_count = 0
                        continue
                    if allow_closest:
                        return prop
                    raise PropertySteppingError(
                        f"Stepping {prop.name} hit boundary at {prop.formatted} before reaching {target_val!r}."
                    )
            else:
                stalled_count = 0
                # Auto-detect inverted dial sign on first real move
                if step_idx == 0 and new_dist > prev_dist and not flipped:
                    direction = -direction
                    flipped = True
                # Detect overshoot past target (e.g. non-1/3-stop target or rounding)
                elif (new_rank - target_rank) * (
                    self._exposure_rank(code, prop, prev_val) - target_rank
                ) < 0:
                    if new_dist > prev_dist:
                        before_back = prop.value
                        self.control_device(code, -direction, datatype_override=0x0003)
                        prop = self._wait_for_step_change(code, before_back, timeout=step_timeout)
                    if allow_closest or prop.value == target_val:
                        return prop
                    raise PropertySteppingError(
                        f"{prop.name} stepped past target {target_val!r}; closest stop is {prop.formatted}."
                    )

            prev_val = prop.value
            prev_dist = new_dist

        if allow_closest:
            return prop
        raise PropertySteppingError(
            f"Exceeded {max_steps} steps trying to set {prop.name} to {target_val!r} (stopped at {prop.formatted})."
        )

    def set_iso(self, iso: int | str, allow_closest: bool = False) -> CameraProperty:
        return self.step_to_value(PROP_ISO, encode_iso(iso), allow_closest=allow_closest)

    def set_f_number(self, f_stop: float, allow_closest: bool = False) -> CameraProperty:
        return self.step_to_value(
            PROP_F_NUMBER, round(float(f_stop) * 100), allow_closest=allow_closest
        )

    def set_shutter_speed(
        self, shutter: str | int | float, allow_closest: bool = False
    ) -> CameraProperty:
        return self.step_to_value(
            PROP_SHUTTER_SPEED, encode_shutter_speed(shutter), allow_closest=allow_closest
        )

    def set_exposure_bias(
        self, ev: float, allow_closest: bool = False
    ) -> CameraProperty:
        return self.step_to_value(
            PROP_EXPOSURE_BIAS, round(float(ev) * 1000), allow_closest=allow_closest
        )

    def set_flash_compensation(
        self, ev: float, allow_closest: bool = False
    ) -> CameraProperty:
        return self.step_to_value(
            PROP_FLASH_COMP, round(float(ev) * 1000), allow_closest=allow_closest
        )

    def step_iso(self, steps: int) -> CameraProperty:
        return self.step_property(PROP_ISO, steps)

    def step_shutter(self, steps: int) -> CameraProperty:
        return self.step_property(PROP_SHUTTER_SPEED, steps)

    def step_aperture(self, steps: int) -> CameraProperty:
        return self.step_property(PROP_F_NUMBER, steps)

    def step_exposure_bias(self, steps: int) -> CameraProperty:
        return self.step_property(PROP_EXPOSURE_BIAS, steps)

    def step_flash_compensation(self, steps: int) -> CameraProperty:
        return self.step_property(PROP_FLASH_COMP, steps)

    # --- Color, White Balance & Writable Configuration Setters ---

    def set_white_balance(self, wb: int | str) -> None:
        code = resolve_enum_alias(
            wb, WHITE_BALANCE_ALIASES, set(WHITE_BALANCE_MAP), "white balance"
        )
        self.set_property(PROP_WHITE_BALANCE, code, commit_delay=0.15, wait_for_commit=True)

    def set_color_temperature(self, kelvin: int) -> None:
        """Set manual color temperature in Kelvin (2500..9900, step 100)."""
        k = round(int(kelvin) / 100) * 100
        if not 2500 <= k <= 9900:
            raise PropertyValidationError("Color temperature must be between 2500K and 9900K")
        wb_prop = self._props_cache.get(PROP_WHITE_BALANCE)
        if wb_prop is None or wb_prop.value != 0x8012:
            self.set_white_balance(0x8012)
        self.set_property(PROP_COLOR_TEMP, k, commit_delay=0.1, wait_for_commit=True)

    def set_wb_ab_shift(self, shift: str | float | int) -> None:
        """Set Amber-Blue WB shift (e.g. 'A1', 'A0.5', 'B1.5', '0', or float +A/-B)."""
        raw = parse_wb_ab_shift(shift)
        self.set_property(PROP_WB_AB_SHIFT, raw, commit_delay=0.2, wait_for_commit=True)

    def set_wb_gm_shift(self, shift: str | float | int) -> None:
        """Set Green-Magenta WB shift (e.g. 'M1', 'M1.5', 'G0.5', '0', or float +M/-G)."""
        raw = parse_wb_gm_shift(shift)
        self.set_property(PROP_WB_GM_SHIFT, raw, commit_delay=0.2, wait_for_commit=True)

    def set_wb_shift(
        self, ab: str | float | int | None = None, gm: str | float | int | None = None
    ) -> None:
        """Set Amber-Blue and/or Green-Magenta WB shifts with proper camera commit spacing."""
        if ab is not None:
            self.set_wb_ab_shift(ab)
        if gm is not None:
            self.set_wb_gm_shift(gm)

    def set_dro(self, dro: str | int) -> None:
        """Set DRO / Auto HDR ('off', 'auto', 'lv1'..'lv5', 'hdr_auto', 'hdr_1ev'..'hdr_6ev')."""
        val = resolve_enum_alias(dro, DRO_HDR_ALIASES, set(DRO_HDR_MAP), "DRO/HDR")
        self.set_property(PROP_DRO_HDR, val, commit_delay=0.1, wait_for_commit=True)

    def set_compression(self, compression: str | int) -> None:
        """Set file quality ('jpeg_std', 'jpeg_fine', 'jpeg_xfine', 'raw', 'raw+jpeg_fine', ...)."""
        val = resolve_enum_alias(
            compression, COMPRESSION_ALIASES, set(COMPRESSION_MAP), "compression"
        )
        self.set_property(PROP_COMPRESSION, val, commit_delay=0.1, wait_for_commit=True)

    def set_image_size(self, size: str | int) -> None:
        """Set JPEG image size ('l', 'm', 's')."""
        val = resolve_enum_alias(size, IMAGE_SIZE_ALIASES, set(IMAGE_SIZE_MAP), "image size")
        self.set_property(PROP_IMAGE_SIZE, val, commit_delay=0.1, wait_for_commit=True)

    def set_aspect_ratio(self, ratio: str | int) -> None:
        """Set aspect ratio ('3:2' or '16:9')."""
        val = resolve_enum_alias(
            ratio, ASPECT_RATIO_ALIASES, set(ASPECT_RATIO_MAP), "aspect ratio"
        )
        self.set_property(PROP_ASPECT_RATIO, val, commit_delay=0.1, wait_for_commit=True)

    def set_drive_mode(self, mode: str | int) -> None:
        """Set drive mode ('single', 'cont_hi+', 'cont_hi', 'timer_2s', 'timer_10s', ...)."""
        val = resolve_enum_alias(mode, DRIVE_MODE_ALIASES, set(DRIVE_MODE_MAP), "drive mode")
        self.set_property(PROP_STILL_CAPTURE_MODE, val, commit_delay=0.1, wait_for_commit=True)

    def set_focus_area(self, area: str | int) -> None:
        """Set autofocus area ('wide', 'zone', 'center', 'spot_s', 'spot_m', 'spot_l', 'expand_spot')."""
        val = resolve_enum_alias(area, FOCUS_AREA_ALIASES, set(FOCUS_AREA_MAP), "focus area")
        self.set_property(PROP_FOCUS_AREA, val, commit_delay=0.1, wait_for_commit=True)

    def set_picture_effect(self, effect: str | int) -> None:
        """Set Picture Effect ('off', 'pop_color', 'retro', 'high_contrast_mono', ...)."""
        val = resolve_enum_alias(
            effect, PICTURE_EFFECT_ALIASES, set(PICTURE_EFFECT_MAP), "picture effect"
        )
        self.set_property(PROP_PICTURE_EFFECT, val, commit_delay=0.1, wait_for_commit=True)

    def set_focus_point(self, x: int, y: int) -> None:
        """Set flexible spot focus coordinates packed as `(x << 16) | y` (uint32)."""
        packed = ((int(x) & 0xFFFF) << 16) | (int(y) & 0xFFFF)
        self.set_property(PROP_FOCUS_POSITION, packed, commit_delay=0.15)

    # --- Momentary Shooting & Camera Controls ---

    def autofocus(self, hold_seconds: float = 0.5) -> None:
        """Half-press the shutter to trigger autofocus, then release."""
        self.control_device(PROP_SHUTTER_HALF_PRESS, 2)
        try:
            time.sleep(hold_seconds)
        finally:
            self.control_device(PROP_SHUTTER_HALF_PRESS, 1)

    def focus_step(self, step: int) -> None:
        """Nudge lens focus in MF/DMF mode (-7 near to +7 far)."""
        if not -7 <= step <= 7 or step == 0:
            raise PropertyValidationError("step must be a non-zero integer from -7 to +7")
        self.control_device(PROP_FOCUS_STEP, step)

    def toggle_af_mf(self, hold_seconds: float = 0.2) -> None:
        """Toggle AF/MF focus control."""
        self.control_device(PROP_AF_MF_TOGGLE, 2)
        try:
            time.sleep(hold_seconds)
        finally:
            self.control_device(PROP_AF_MF_TOGGLE, 1)

    def set_ae_lock(self, locked: bool) -> None:
        """Engage (True) or release (False) Auto Exposure Lock."""
        self.control_device(PROP_AE_LOCK, 2 if locked else 1)

    def toggle_movie_record(self, hold_seconds: float = 0.25) -> None:
        """Start or stop movie recording."""
        self.control_device(PROP_MOVIE_RECORD, 2)
        try:
            time.sleep(hold_seconds)
        finally:
            self.control_device(PROP_MOVIE_RECORD, 1)

    def zoom_step(self, direction: int, duration: float = 0.3) -> None:
        """Drive power zoom (direction > 0 tele, < 0 wide) for `duration` seconds."""
        if direction == 0:
            return
        self.control_device(PROP_ZOOM_CONTROL, 2 if direction > 0 else 1)
        if duration > 0:
            time.sleep(duration)
            self.control_device(PROP_ZOOM_CONTROL, 1)

    def focus_magnifier(self, enable: bool = True) -> None:
        """Activate or cancel the camera's focus magnifier."""
        code = PROP_FOCUS_MAGNIFIER if enable else PROP_FOCUS_MAGNIFIER_CANCEL
        self.control_device(code, 2)
        time.sleep(0.15)
        self.control_device(code, 1)

    def remote_key(self, direction: Literal["up", "down", "left", "right"]) -> None:
        """Simulate a D-pad navigation press on the camera."""
        key_map = {
            "up": PROP_REMOTE_KEY_UP,
            "down": PROP_REMOTE_KEY_DOWN,
            "left": PROP_REMOTE_KEY_LEFT,
            "right": PROP_REMOTE_KEY_RIGHT,
        }
        code = key_map.get(direction.lower())
        if code is None:
            raise PropertyValidationError(
                f"Unknown remote key {direction!r}; expected up/down/left/right"
            )
        self.control_device(code, 2)
        time.sleep(0.1)
        self.control_device(code, 1)

    # --- LiveView & Capture ---

    def get_liveview_frame(
        self,
        output_path: str | Path | None = None,
        retries: int = 6,
        retry_delay: float = 0.05,
    ) -> LiveViewFrame:
        """Grab a single LiveView JPEG frame directly via PTP GetObject (0x1009)."""
        rc = 0
        raw = b""
        for attempt in range(max(1, retries)):
            rc, raw, _ = self.transport.read_command(OC_GET_OBJECT, [PTP_OBJ_LIVEVIEW])
            if rc == PTP_RC_OK:
                break
            if rc in (PTP_RC_ACCESS_DENIED, PTP_RC_DEVICE_BUSY) and attempt + 1 < retries:
                time.sleep(retry_delay)
                continue
            self._check_rc(rc, "GetObject(LiveView)")
        self._check_rc(rc, "GetObject(LiveView)")
        jpeg, header = extract_liveview_jpeg(raw)
        if output_path is not None:
            Path(output_path).write_bytes(jpeg)
        return LiveViewFrame(jpeg=jpeg, timestamp=time.time(), header=header)

    def liveview_stream(self, fps: float = 15.0) -> LiveViewStream:
        """Return a LiveViewStream iterable and MJPEG server helper."""
        return LiveViewStream(self, fps=fps)

    def _wait_for_capture_ready(self, before_obj: int, timeout: float) -> int | None:
        deadline = time.monotonic() + timeout
        saw_busy = False
        while time.monotonic() < deadline:
            props = self.get_all_properties()
            obj_flag = props.get(PROP_OBJECT_IN_MEMORY)
            if obj_flag is not None:
                v = obj_flag.value
                if v != before_obj and not (v & 0x8000):
                    saw_busy = True
                if (v & 0x8000) and (v & 0x7FFF) > 0:
                    if before_obj == 0 or v != before_obj or saw_busy:
                        return v & 0x7FFF
            time.sleep(0.15)
        return None

    def _download_single_object(self) -> bytes:
        last_err: Exception | None = None
        for _ in range(8):
            try:
                rc_info, _, _ = self.transport.read_command(
                    OC_GET_OBJECT_INFO, [PTP_OBJ_CAPTURED_IMAGE]
                )
                if rc_info != PTP_RC_OK:
                    last_err = PTPError(
                        f"GetObjectInfo returned {format_ptp_rc(rc_info)}", rc_info
                    )
                    time.sleep(0.2)
                    continue
                rc_obj, candidate, _ = self.transport.read_command(
                    OC_GET_OBJECT, [PTP_OBJ_CAPTURED_IMAGE]
                )
                if rc_obj != PTP_RC_OK:
                    last_err = PTPError(
                        f"GetObject returned {format_ptp_rc(rc_obj)}", rc_obj
                    )
                    time.sleep(0.2)
                    continue
                fmt, _ = detect_image_format(candidate)
                if fmt in ("JPEG", "ARW"):
                    return candidate
                last_err = PTPError(
                    f"Camera returned non-image payload ({len(candidate)} bytes, header {candidate[:8].hex()})"
                )
            except Exception as exc:
                last_err = exc
            time.sleep(0.25)
        raise PTPError(f"Failed to read captured image from camera: {last_err}") from last_err

    def _drain_captured_objects(
        self,
        expected_count: int,
        output_path: str | Path | None,
        drain_all: bool,
        compression_val: int | None = None,
    ) -> list[CapturedFile]:
        files: list[CapturedFile] = []
        is_raw_plus_jpeg = compression_val in (18, 19, 20)
        target_reads = max(expected_count, 2 if is_raw_plus_jpeg else 1) if drain_all else 1

        for idx in range(target_reads):
            if idx > 0:
                # Sony A7 III may prepare RAW and JPEG objects sequentially in 0xD215
                wait_deadline = time.monotonic() + (5.0 if is_raw_plus_jpeg else 1.0)
                has_next = False
                while time.monotonic() < wait_deadline:
                    props = self.get_all_properties()
                    obj_flag = props.get(PROP_OBJECT_IN_MEMORY)
                    if obj_flag is not None and (obj_flag.value & 0x8000) and (obj_flag.value & 0x7FFF) > 0:
                        has_next = True
                        break
                    time.sleep(0.15)
                if not has_next:
                    break

            data = self._download_single_object()
            fmt, ext = detect_image_format(data)
            saved_path: Path | None = None
            if output_path is not None:
                base = Path(output_path)
                base.parent.mkdir(parents=True, exist_ok=True)
                if target_reads == 1 and base.suffix:
                    saved_path = base
                elif base.suffix:
                    saved_path = base.with_suffix(ext)
                else:
                    saved_path = base.with_name(base.name + ext)
                if saved_path is not None and any(f.path == saved_path for f in files):
                    saved_path = saved_path.with_stem(f"{saved_path.stem}_{idx + 1}")
                saved_path.write_bytes(data)
            files.append(CapturedFile(data=data, format=fmt, extension=ext, path=saved_path))

        # Wait briefly for 0xD215 to return to 0 so rapid sequential captures don't collide
        settle_deadline = time.monotonic() + 1.5
        while time.monotonic() < settle_deadline:
            props = self.get_all_properties()
            obj_flag = props.get(PROP_OBJECT_IN_MEMORY)
            if obj_flag is not None and obj_flag.value == 0:
                break
            time.sleep(0.1)

        return files

    def drain_pending_objects(
        self,
        output_dir: str | Path | None = None,
        max_objects: int = 16,
    ) -> list[CapturedFile]:
        """Download and clear any undrained objects already queued in camera RAM (0xD215)."""
        drained: list[CapturedFile] = []
        for idx in range(max_objects):
            props = self.get_all_properties()
            obj_flag = props.get(PROP_OBJECT_IN_MEMORY)
            if obj_flag is None or not ((obj_flag.value & 0x8000) and (obj_flag.value & 0x7FFF) > 0):
                break
            try:
                data = self._download_single_object()
            except PTPError:
                break
            fmt, ext = detect_image_format(data)
            saved_path: Path | None = None
            if output_dir is not None:
                out = Path(output_dir)
                out.mkdir(parents=True, exist_ok=True)
                saved_path = out / f"pending_{idx + 1:03d}{ext}"
                saved_path.write_bytes(data)
            drained.append(CapturedFile(data=data, format=fmt, extension=ext, path=saved_path))

            # Wait briefly for 0xD215 to update after GetObject pops the FIFO head
            settle_deadline = time.monotonic() + 1.5
            while time.monotonic() < settle_deadline:
                cur = self.get_all_properties().get(PROP_OBJECT_IN_MEMORY)
                if cur is None or cur.value == 0:
                    break
                if cur.value != obj_flag.value:
                    break
                time.sleep(0.1)
        return drained

    def capture(
        self,
        output_path: str | Path | None = None,
        autofocus: bool = True,
        af_wait: float = 0.5,
        timeout: float = 12.0,
        drain_all: bool = True,
        raise_on_timeout: bool = False,
        flush_stale: bool = True,
    ) -> CaptureResult:
        """Trigger the shutter and download all captured images (JPEG, RAW, or RAW+JPEG)."""
        t0 = time.monotonic()
        before_props = self.get_all_properties()
        before_obj = (
            before_props[PROP_OBJECT_IN_MEMORY].value
            if PROP_OBJECT_IN_MEMORY in before_props
            else 0
        )
        # Flush any stale undrained images left in camera RAM (e.g. from a physical shutter
        # press or interrupted transfer) so 0xD215 starts clean and FIFO order stays aligned.
        if flush_stale and (before_obj & 0x8000) and (before_obj & 0x7FFF) > 0:
            self.drain_pending_objects()
            before_props = self.get_all_properties()
            before_obj = (
                before_props[PROP_OBJECT_IN_MEMORY].value
                if PROP_OBJECT_IN_MEMORY in before_props
                else 0
            )

        comp_val = (
            before_props[PROP_COMPRESSION].value
            if PROP_COMPRESSION in before_props
            else None
        )

        focus_mode_val = (
            before_props[PROP_FOCUS_MODE].value
            if PROP_FOCUS_MODE in before_props
            else None
        )
        uses_af = focus_mode_val not in (None, 0x0001)  # not pure MF

        # Always assert S1 before S2 so Focus Priority / DMF does not drop shutter presses
        self.control_device(PROP_SHUTTER_HALF_PRESS, 2)
        time.sleep(af_wait if autofocus else 0.1)

        try:
            self.control_device(PROP_SHUTTER_FULL_PRESS, 2)
            time.sleep(0.25)
            # In AF/DMF modes (especially in dim light or on fast libusb transports),
            # Focus Priority may still be acquiring AF; keep S2 asserted briefly until
            # focus locks or an object appears so the shutter press is not dropped.
            if uses_af:
                af_deadline = time.monotonic() + 3.5
                while time.monotonic() < af_deadline:
                    cur = self.get_all_properties()
                    cur_obj = cur[PROP_OBJECT_IN_MEMORY].value if PROP_OBJECT_IN_MEMORY in cur else 0
                    cur_ff = cur[PROP_FOCUS_FOUND].value if PROP_FOCUS_FOUND in cur else None
                    if cur_obj != before_obj:
                        break
                    # Break once AF settles (2=Focused, 3=Failed, 5=AF-C Tracking, 6=Locked);
                    # keep waiting while 1=Not Focused or 7=Busy.
                    if cur_ff in (2, 3, 5, 6):
                        time.sleep(0.15)
                        break
                    time.sleep(0.08)
            self.control_device(PROP_SHUTTER_FULL_PRESS, 1)
        finally:
            self.control_device(PROP_SHUTTER_HALF_PRESS, 1)

        ready_count = self._wait_for_capture_ready(before_obj, timeout)
        if ready_count is None:
            if raise_on_timeout:
                raise CaptureTimeoutError(
                    f"Timed out after {timeout:.1f}s waiting for captured image in camera RAM."
                )
            return CaptureResult(files=[], elapsed_seconds=time.monotonic() - t0)

        files = self._drain_captured_objects(
            ready_count, output_path, drain_all=drain_all, compression_val=comp_val
        )
        return CaptureResult(files=files, elapsed_seconds=time.monotonic() - t0)

    def capture_bulb(
        self,
        duration_seconds: float,
        output_path: str | Path | None = None,
        autofocus: bool = False,
        af_wait: float = 0.5,
        timeout: float = 20.0,
        drain_all: bool = True,
        flush_stale: bool = True,
    ) -> CaptureResult:
        """Hold the shutter open for `duration_seconds` (camera must be in BULB), then download."""
        if duration_seconds <= 0:
            raise ValueError("duration_seconds must be positive")
        t0 = time.monotonic()
        before_props = self.get_all_properties()
        before_obj = (
            before_props[PROP_OBJECT_IN_MEMORY].value
            if PROP_OBJECT_IN_MEMORY in before_props
            else 0
        )
        if flush_stale and (before_obj & 0x8000) and (before_obj & 0x7FFF) > 0:
            self.drain_pending_objects()
            before_props = self.get_all_properties()
            before_obj = (
                before_props[PROP_OBJECT_IN_MEMORY].value
                if PROP_OBJECT_IN_MEMORY in before_props
                else 0
            )
        comp_val = (
            before_props[PROP_COMPRESSION].value
            if PROP_COMPRESSION in before_props
            else None
        )

        self.control_device(PROP_SHUTTER_HALF_PRESS, 2)
        time.sleep(af_wait if autofocus else 0.1)

        try:
            self.control_device(PROP_SHUTTER_FULL_PRESS, 2)
            try:
                time.sleep(duration_seconds)
            finally:
                self.control_device(PROP_SHUTTER_FULL_PRESS, 1)
        finally:
            self.control_device(PROP_SHUTTER_HALF_PRESS, 1)

        ready_count = self._wait_for_capture_ready(before_obj, timeout)
        if ready_count is None:
            return CaptureResult(files=[], elapsed_seconds=time.monotonic() - t0)

        files = self._drain_captured_objects(
            ready_count, output_path, drain_all=drain_all, compression_val=comp_val
        )
        return CaptureResult(files=files, elapsed_seconds=time.monotonic() - t0)

    # --- Backup / Diff / Restore convenience delegates ---

    def create_backup(self, output_path: str | Path) -> dict[str, Any]:
        return _backup.create_backup(self, output_path)

    def diff_backup(self, backup_path: str | Path) -> list[dict[str, Any]]:
        return _backup.diff_backup(self, backup_path)

    def restore_backup(
        self,
        backup_path: str | Path,
        dry_run: bool = False,
        include_stepped: bool = False,
    ) -> dict[str, list[dict[str, Any]]]:
        return _backup.restore_backup(
            self, backup_path, dry_run=dry_run, include_stepped=include_stepped
        )


# Backwards-compatible alias
SonyAlpha3 = LupineCamera
