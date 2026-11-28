"""Sony ILCE-7M3 / Alpha PTP property definitions, enum maps, and value codecs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# Well-known Sony ILCE-7M3 device property codes
PROP_COMPRESSION = 0x5004
PROP_WHITE_BALANCE = 0x5005
PROP_F_NUMBER = 0x5007
PROP_FOCUS_MODE = 0x500A
PROP_EXPOSURE_METERING = 0x500B
PROP_FLASH_MODE = 0x500C
PROP_EXPOSURE_PROGRAM = 0x500E
PROP_EXPOSURE_BIAS = 0x5010
PROP_STILL_CAPTURE_MODE = 0x5013

PROP_FLASH_COMP = 0xD200
PROP_DRO_HDR = 0xD201
PROP_IMAGE_SIZE = 0xD203
PROP_SHUTTER_SPEED = 0xD20D
PROP_EXPOSURE_PROGRAM_EXT = 0xD20E
PROP_COLOR_TEMP = 0xD20F
PROP_WB_GM_SHIFT = 0xD210
PROP_ASPECT_RATIO = 0xD211
PROP_ZOOM_POSITION = 0xD212
PROP_FOCUS_FOUND = 0xD213
PROP_REMAINING_SHOTS = 0xD214
PROP_OBJECT_IN_MEMORY = 0xD215
PROP_PC_SAVE_DEST = 0xD217
PROP_BATTERY_LEVEL = 0xD218
PROP_SENSOR_CROP = 0xD219
PROP_PICTURE_EFFECT = 0xD21B
PROP_WB_AB_SHIFT = 0xD21C
PROP_FOCUS_MAGNIFIER_PHASE = 0xD21D
PROP_ISO = 0xD21E
PROP_AF_AREA = 0xD21F
PROP_LIVEVIEW_STATUS = 0xD221
PROP_LIVEVIEW_DISPLAY_EFFECT = 0xD222
PROP_FOCUS_AREA = 0xD22C
PROP_LIVEVIEW_SETTING_EFFECT = 0xD231
PROP_FOCUS_POSITION = 0xD232

# Momentary ControlDevice (0x9207) property codes
PROP_SHUTTER_HALF_PRESS = 0xD2C1
PROP_SHUTTER_FULL_PRESS = 0xD2C2
PROP_AF_MF_TOGGLE = 0xD2C3
PROP_ZOOM_CONTROL = 0xD2C5
PROP_STILL_CAPTURE_ALT = 0xD2C7
PROP_MOVIE_RECORD = 0xD2C8
PROP_AE_LOCK = 0xD2C9
PROP_FOCUS_MAGNIFIER = 0xD2CB
PROP_FOCUS_MAGNIFIER_CANCEL = 0xD2CC
PROP_REMOTE_KEY_UP = 0xD2CD
PROP_REMOTE_KEY_DOWN = 0xD2CE
PROP_REMOTE_KEY_LEFT = 0xD2CF
PROP_REMOTE_KEY_RIGHT = 0xD2D0
PROP_FOCUS_STEP = 0xD2D1
PROP_AF_MF_HOLD = 0xD2D2
PROP_CANCEL_PIXEL_SHIFT = 0xD2D3
PROP_PIXEL_SHIFT_ALT = 0xD2D4

STEPPABLE_EXPOSURE_PROPS: frozenset[int] = frozenset(
    {
        PROP_F_NUMBER,
        PROP_EXPOSURE_BIAS,
        PROP_FLASH_COMP,
        PROP_SHUTTER_SPEED,
        PROP_ISO,
    }
)

PROPERTY_NAMES: dict[int, str] = {
    0x5004: "compression_setting",
    0x5005: "white_balance",
    0x5007: "f_number",
    0x500A: "focus_mode",
    0x500B: "exposure_metering",
    0x500C: "flash_mode",
    0x500E: "exposure_program",
    0x5010: "exposure_bias",
    0x5013: "drive_mode",
    0xD200: "flash_compensation",
    0xD201: "dro_hdr",
    0xD203: "image_size",
    0xD20D: "shutter_speed",
    0xD20E: "exposure_program_ext",
    0xD20F: "color_temperature",
    0xD210: "wb_gm_shift",
    0xD211: "aspect_ratio",
    0xD212: "zoom_position",
    0xD213: "focus_found",
    0xD214: "remaining_shots_or_space",
    0xD215: "object_in_memory",
    0xD217: "pc_save_destination",
    0xD218: "battery_level",
    0xD219: "sensor_crop",
    0xD21B: "picture_effect",
    0xD21C: "wb_ab_shift",
    0xD21D: "focus_magnifier_phase",
    0xD21E: "iso",
    0xD21F: "af_area",
    0xD221: "liveview_status",
    0xD222: "liveview_display_effect",
    0xD22C: "focus_area",
    0xD22D: "mediacard_status",
    0xD22E: "liveview_frame_info",
    0xD22F: "focus_position_state",
    0xD230: "focus_frame_size",
    0xD231: "liveview_setting_effect",
    0xD232: "focus_position",
    0xD233: "still_image_write_status",
    0xD235: "media_slot1_status",
    0xD236: "media_slot2_status",
    0xD24F: "silent_shooting",
    0xD250: "pixel_shift_status",
    0xD2C1: "shutter_half_press",
    0xD2C2: "shutter_full_press",
    0xD2C3: "af_mf_toggle",
    0xD2C5: "zoom_control",
    0xD2C7: "still_image_capture_alt",
    0xD2C8: "movie_record",
    0xD2C9: "ae_lock",
    0xD2CB: "focus_magnifier",
    0xD2CC: "focus_magnifier_cancel",
    0xD2CD: "remote_key_up",
    0xD2CE: "remote_key_down",
    0xD2CF: "remote_key_left",
    0xD2D0: "remote_key_right",
    0xD2D1: "focus_step",
    0xD2D2: "af_mf_hold",
    0xD2D3: "cancel_pixel_shift",
    0xD2D4: "pixel_shift_control",
}

EXPOSURE_PROGRAM_MAP: dict[int, str] = {
    0x0001: "M (Manual)",
    0x0002: "P (Program Auto)",
    0x0003: "A (Aperture Priority)",
    0x0004: "S (Shutter Priority)",
    0x0007: "Portrait / Scene",
    0x8000: "Intelligent Auto",
    0x8001: "Superior Auto",
    0x8010: "Sweep Panorama",
    0x8011: "Scene: Portrait",
    0x8012: "Scene: Sports",
    0x8013: "Scene: Macro",
    0x8014: "Scene: Landscape",
    0x8015: "Scene: Sunset",
    0x8016: "Scene: Night Scene",
    0x8017: "Scene: Handheld Twilight",
    0x8050: "Movie (P)",
    0x8051: "Movie (A)",
    0x8052: "Movie (S)",
    0x8053: "Movie (M)",
    0x8054: "S&Q",
}

EXPOSURE_METERING_MAP: dict[int, str] = {
    0x8001: "Multi",
    0x8002: "Center",
    0x8003: "Entire Screen Avg",
    0x8004: "Spot: Standard",
    0x8005: "Spot: Large",
    0x8006: "Highlight",
}

WHITE_BALANCE_MAP: dict[int, str] = {
    0x0002: "Auto",
    0x0004: "Daylight",
    0x0006: "Incandescent",
    0x0007: "Flash",
    0x8001: "Fluorescent: Warm White",
    0x8002: "Fluorescent: Cool White",
    0x8003: "Fluorescent: Day White",
    0x8004: "Fluorescent: Daylight",
    0x8010: "Cloudy",
    0x8011: "Shade",
    0x8012: "Color Temp / Filter",
    0x8020: "Custom 1",
    0x8021: "Custom 2",
    0x8022: "Custom 3",
    0x8030: "Underwater Auto",
}

WHITE_BALANCE_ALIASES: dict[str, int] = {
    "auto": 0x0002,
    "awb": 0x0002,
    "daylight": 0x0004,
    "incandescent": 0x0006,
    "tungsten": 0x0006,
    "flash": 0x0007,
    "fluor_warm": 0x8001,
    "fluor_cool": 0x8002,
    "fluor_day_white": 0x8003,
    "fluor_daylight": 0x8004,
    "cloudy": 0x8010,
    "shade": 0x8011,
    "kelvin": 0x8012,
    "ctemp": 0x8012,
    "custom1": 0x8020,
    "custom2": 0x8021,
    "custom3": 0x8022,
    "underwater": 0x8030,
}

DRO_HDR_MAP: dict[int, str] = {
    1: "Off",
    31: "DRO Auto",
    17: "DRO Lv1",
    18: "DRO Lv2",
    19: "DRO Lv3",
    20: "DRO Lv4",
    21: "DRO Lv5",
    32: "Auto HDR Auto",
    33: "Auto HDR 1.0EV",
    34: "Auto HDR 2.0EV",
    35: "Auto HDR 3.0EV",
    36: "Auto HDR 4.0EV",
    37: "Auto HDR 5.0EV",
    38: "Auto HDR 6.0EV",
}

DRO_HDR_ALIASES: dict[str, int] = {
    "off": 1,
    "auto": 31,
    "dro_auto": 31,
    "lv1": 17,
    "lv2": 18,
    "lv3": 19,
    "lv4": 20,
    "lv5": 21,
    "hdr_auto": 32,
    "hdr_1ev": 33,
    "hdr_2ev": 34,
    "hdr_3ev": 35,
    "hdr_4ev": 36,
    "hdr_5ev": 37,
    "hdr_6ev": 38,
}

COMPRESSION_MAP: dict[int, str] = {
    2: "JPEG Standard",
    3: "JPEG Fine",
    4: "JPEG Extra Fine",
    16: "RAW",
    18: "RAW + JPEG Standard",
    19: "RAW + JPEG Fine",
    20: "RAW + JPEG Extra Fine",
}

COMPRESSION_ALIASES: dict[str, int] = {
    "jpeg_std": 2,
    "jpeg_standard": 2,
    "std": 2,
    "jpeg_fine": 3,
    "fine": 3,
    "jpeg_xfine": 4,
    "jpeg_extra_fine": 4,
    "xfine": 4,
    "raw": 16,
    "raw_jpeg_std": 18,
    "raw+jpeg_std": 18,
    "raw_jpeg_fine": 19,
    "raw+jpeg_fine": 19,
    "raw+jpeg": 19,
    "raw_jpeg": 19,
    "raw_jpeg_xfine": 20,
    "raw+jpeg_xfine": 20,
}

IMAGE_SIZE_MAP: dict[int, str] = {
    1: "L (24M)",
    2: "M (10M)",
    3: "S (6M)",
}

IMAGE_SIZE_ALIASES: dict[str, int] = {
    "l": 1,
    "large": 1,
    "24m": 1,
    "m": 2,
    "medium": 2,
    "10m": 2,
    "s": 3,
    "small": 3,
    "6m": 3,
}

ASPECT_RATIO_MAP: dict[int, str] = {
    1: "3:2",
    2: "16:9",
}

ASPECT_RATIO_ALIASES: dict[str, int] = {
    "3:2": 1,
    "3_2": 1,
    "16:9": 2,
    "16_9": 2,
}

DRIVE_MODE_MAP: dict[int, str] = {
    0x0001: "Single Shooting",
    0x0002: "Cont. Shooting: Hi",
    0x8003: "Self-timer: 5s",
    0x8004: "Self-timer: 10s",
    0x8005: "Self-timer: 2s",
    0x8008: "Self-timer (Cont): 10s 3x",
    0x8009: "Self-timer (Cont): 10s 5x",
    0x8010: "Cont. Shooting: Hi+",
    0x8012: "Cont. Shooting: Lo",
    0x8015: "Cont. Shooting: Mid",
    0x8018: "Self-timer (Cont): 2s 3x",
    0x8019: "Self-timer (Cont): 2s 5x",
    0x8028: "Self-timer (Cont): 5s 3x",
    0x8029: "Self-timer (Cont): 5s 5x",
    0x8011: "WB Bracket: Lo",
    0x8021: "WB Bracket: Hi",
    0x801B: "DRO Bracket: Lo",
    0x802B: "DRO Bracket: Hi",
    0x8311: "Bracket Cont: 0.3EV 3x",
    0x8511: "Bracket Cont: 0.3EV 5x",
    0x8911: "Bracket Cont: 0.3EV 9x",
    0x8321: "Bracket Cont: 0.5EV 3x",
    0x8521: "Bracket Cont: 0.5EV 5x",
    0x8921: "Bracket Cont: 0.5EV 9x",
    0x8331: "Bracket Cont: 0.7EV 3x",
    0x8531: "Bracket Cont: 0.7EV 5x",
    0x8931: "Bracket Cont: 0.7EV 9x",
    0x8351: "Bracket Cont: 1.0EV 3x",
    0x8551: "Bracket Cont: 1.0EV 5x",
    0x8951: "Bracket Cont: 1.0EV 9x",
    0x8371: "Bracket Cont: 2.0EV 3x",
    0x8571: "Bracket Cont: 2.0EV 5x",
    0x8391: "Bracket Cont: 3.0EV 3x",
    0x8591: "Bracket Cont: 3.0EV 5x",
}

DRIVE_MODE_ALIASES: dict[str, int] = {
    "single": 0x0001,
    "cont_hi+": 0x8010,
    "cont_hi_plus": 0x8010,
    "cont_hi": 0x0002,
    "cont_mid": 0x8015,
    "cont_lo": 0x8012,
    "timer_2s": 0x8005,
    "timer_5s": 0x8003,
    "timer_10s": 0x8004,
    "timer_10s_3x": 0x8008,
    "timer_10s_5x": 0x8009,
    "wb_bracket_lo": 0x8011,
    "wb_bracket_hi": 0x8021,
}

FOCUS_MODE_MAP: dict[int, str] = {
    0x0001: "MF (Manual Focus)",
    0x0002: "AF-S (Single-shot AF)",
    0x8004: "AF-C (Continuous AF)",
    0x8005: "AF-A (Automatic AF)",
    0x8006: "DMF (Direct Manual Focus)",
}

FOCUS_AREA_MAP: dict[int, str] = {
    0x0001: "Wide",
    0x0002: "Zone",
    0x0003: "Center",
    0x0101: "Flexible Spot: S",
    0x0102: "Flexible Spot: M",
    0x0103: "Flexible Spot: L",
    0x0104: "Expand Flexible Spot",
}

FOCUS_AREA_ALIASES: dict[str, int] = {
    "wide": 0x0001,
    "zone": 0x0002,
    "center": 0x0003,
    "spot_s": 0x0101,
    "flexible_spot_s": 0x0101,
    "spot_m": 0x0102,
    "flexible_spot_m": 0x0102,
    "spot_l": 0x0103,
    "flexible_spot_l": 0x0103,
    "expand_spot": 0x0104,
    "expand_flexible_spot": 0x0104,
}

PICTURE_EFFECT_MAP: dict[int, str] = {
    0x8000: "Off",
    0x8001: "Toy Camera: Normal",
    0x8002: "Toy Camera: Cool",
    0x8003: "Toy Camera: Warm",
    0x8004: "Toy Camera: Green",
    0x8005: "Toy Camera: Magenta",
    0x8010: "Pop Color",
    0x8020: "Posterization: Color",
    0x8021: "Posterization: B&W",
    0x8030: "Retro Photo",
    0x8040: "Soft High-key",
    0x8050: "Partial Color: Red",
    0x8051: "Partial Color: Green",
    0x8052: "Partial Color: Blue",
    0x8053: "Partial Color: Yellow",
    0x8060: "High Contrast Mono",
    0x8090: "Rich-tone Mono",
}

PICTURE_EFFECT_ALIASES: dict[str, int] = {
    "off": 0x8000,
    "toy_normal": 0x8001,
    "toy_cool": 0x8002,
    "toy_warm": 0x8003,
    "toy_green": 0x8004,
    "toy_magenta": 0x8005,
    "pop_color": 0x8010,
    "poster_color": 0x8020,
    "poster_bw": 0x8021,
    "retro": 0x8030,
    "soft_high_key": 0x8040,
    "partial_red": 0x8050,
    "partial_green": 0x8051,
    "partial_blue": 0x8052,
    "partial_yellow": 0x8053,
    "high_contrast_mono": 0x8060,
    "rich_mono": 0x8090,
}

FOCUS_FOUND_MAP: dict[int, str] = {
    1: "Not Focused",
    2: "Focused",
    3: "Focus Failed",
    5: "Continuous AF Tracking",
    6: "Focused (Locked)",
    7: "Busy",
}

PC_SAVE_DEST_MAP: dict[int, str] = {
    1: "PC + Camera (or PC)",
    2: "Camera Only",
}

SENSOR_CROP_MAP: dict[int, str] = {
    1: "Full Frame",
    2: "APS-C / Super 35",
}

LIVEVIEW_STATUS_MAP: dict[int, str] = {
    0: "Not ready",
    1: "Ready",
    2: "Busy",
}


@dataclass
class CameraProperty:
    """Decoded Sony PTP device property descriptor and current value."""

    code: int
    name: str
    datatype: int
    get_set: int
    is_enabled: int
    default: Any
    value: Any
    allowed_values: list[Any] | None = None
    value_range: tuple[Any, Any, Any] | None = None

    @property
    def is_control(self) -> bool:
        """True for momentary ControlDevice (0x9207) triggers (shutter, movie, focus step)."""
        return bool(self.get_set & 0x80)

    @property
    def writable(self) -> bool:
        """True for configuration properties directly writable via 0x9205."""
        return self.get_set == 0x01 and self.is_enabled == 1

    @property
    def steppable(self) -> bool:
        """True for exposure properties controlled via 0x9207 relative stepping."""
        return self.code in STEPPABLE_EXPOSURE_PROPS and self.is_enabled == 1

    @property
    def formatted(self) -> str:
        return format_property_value(self.code, self.value)

    def to_dict(self) -> dict[str, Any]:
        """Serialize to schema-v1 backup dictionary."""
        return {
            "code": f"0x{self.code:04X}",
            "code_int": self.code,
            "name": self.name,
            "datatype": f"0x{self.datatype:04X}",
            "datatype_int": self.datatype,
            "get_set": self.get_set,
            "is_enabled": self.is_enabled,
            "is_control": self.is_control,
            "writable": self.writable,
            "default": self.default,
            "value": self.value,
            "formatted": self.formatted,
            "allowed_values": self.allowed_values,
            "value_range": list(self.value_range) if self.value_range is not None else None,
        }


def shutter_to_seconds(raw_shutter: int) -> float:
    """Convert Sony uint32 shutter encoding to exposure seconds (BULB -> inf)."""
    if raw_shutter == 0:
        return float("inf")
    num = (raw_shutter >> 16) & 0xFFFF
    den = raw_shutter & 0xFFFF
    if den == 0:
        return float(num)
    return num / den


def format_property_value(code: int, value: Any) -> str:
    """Format a raw PTP property value into a human-readable string."""
    if not isinstance(value, int):
        return str(value)
    if code == PROP_F_NUMBER:
        return f"f/{value / 100:.1f}" if 0 < value < 0xFFFF else "f/--"
    if code == PROP_SHUTTER_SPEED:
        if value == 0:
            return "BULB"
        if value == 0xFFFFFFFF:
            return "--"
        num = (value >> 16) & 0xFFFF
        den = value & 0xFFFF
        if den == 0:
            return f"0x{value:08X}"
        if num == 1 and den > 1:
            return f"1/{den}s"
        if den == 10:
            return f"{num / 10:.1f}s"
        if num < den:
            return f"{num}/{den}s"
        return f"{num / den:.2f}s"
    if code == PROP_ISO:
        if (value & 0xFFFFFF) == 0xFFFFFF:
            return "Auto"
        return str(value & 0xFFFFFF)
    if code in (PROP_EXPOSURE_BIAS, PROP_FLASH_COMP):
        return f"{value / 1000:+.1f} EV"
    if code == PROP_BATTERY_LEVEL:
        return f"{value}%" if value >= 0 else "AC / Unknown"
    if code == PROP_EXPOSURE_PROGRAM:
        return EXPOSURE_PROGRAM_MAP.get(value, f"0x{value:04X}")
    if code == PROP_EXPOSURE_METERING:
        return EXPOSURE_METERING_MAP.get(value, f"0x{value:04X}")
    if code == PROP_WHITE_BALANCE:
        return WHITE_BALANCE_MAP.get(value, f"0x{value:04X}")
    if code == PROP_COLOR_TEMP:
        return f"{value}K" if value > 0 else "N/A"
    if code == PROP_WB_AB_SHIFT:
        # Calibrated against ILCE-7M3 MakerNotes: 192 = 0, >192 = Amber, <192 = Blue, step 2 = 0.5
        delta = (value - 192) / 4.0
        if delta == 0:
            return "0"
        return f"A{delta:g}" if delta > 0 else f"B{-delta:g}"
    if code == PROP_WB_GM_SHIFT:
        # Calibrated against ILCE-7M3 MakerNotes: 192 = 0, <192 = Magenta, >192 = Green, step 1 = 0.25
        delta = (192 - value) / 4.0
        if delta == 0:
            return "0"
        return f"M{delta:g}" if delta > 0 else f"G{-delta:g}"
    if code == PROP_DRO_HDR:
        return DRO_HDR_MAP.get(value, str(value))
    if code == PROP_COMPRESSION:
        return COMPRESSION_MAP.get(value, str(value))
    if code == PROP_IMAGE_SIZE:
        return IMAGE_SIZE_MAP.get(value, str(value))
    if code == PROP_ASPECT_RATIO:
        return ASPECT_RATIO_MAP.get(value, str(value))
    if code == PROP_STILL_CAPTURE_MODE:
        return DRIVE_MODE_MAP.get(value, f"0x{value:04X}")
    if code == PROP_FOCUS_AREA:
        return FOCUS_AREA_MAP.get(value, f"0x{value:04X}")
    if code == PROP_PICTURE_EFFECT:
        return PICTURE_EFFECT_MAP.get(value, f"0x{value:04X}")
    if code == PROP_FOCUS_MODE:
        return FOCUS_MODE_MAP.get(value, f"0x{value:04X}")
    if code == PROP_FOCUS_FOUND:
        return FOCUS_FOUND_MAP.get(value, str(value))
    if code == PROP_PC_SAVE_DEST:
        return PC_SAVE_DEST_MAP.get(value, str(value))
    if code == PROP_SENSOR_CROP:
        return SENSOR_CROP_MAP.get(value, str(value))
    if code == PROP_LIVEVIEW_STATUS:
        return LIVEVIEW_STATUS_MAP.get(value, str(value))
    return str(value)


def resolve_enum_alias(
    value: int | str, aliases: dict[str, int], valid_codes: set[int] | None = None, label: str = "value"
) -> int:
    """Resolve an enum integer or string alias (case-insensitive) to a Sony PTP code."""
    if isinstance(value, int):
        code = value
    else:
        key = value.strip().lower()
        if key in aliases:
            code = aliases[key]
        else:
            try:
                code = int(key, 0)
            except ValueError as exc:
                choices = ", ".join(sorted(aliases))
                raise ValueError(f"Unknown {label} {value!r}. Valid aliases: {choices}") from exc
    if valid_codes is not None and code not in valid_codes:
        raise ValueError(f"{label} code 0x{code:X} ({code}) is not supported")
    return code


def parse_wb_ab_shift(spec: str | float | int) -> int:
    """Parse Amber-Blue shift ('A1', 'A0.5', 'B1.5', '0', or float +A/-B) -> raw uint8 (164..220, step 2)."""
    if isinstance(spec, str):
        s = spec.strip().upper()
        if s in ("0", "0.0", "NONE", "OFF"):
            amber = 0.0
        elif s.startswith("A"):
            amber = float(s[1:])
        elif s.startswith("B"):
            amber = -float(s[1:])
        else:
            amber = float(s)
    else:
        amber = float(spec)
    if not -7.0 <= amber <= 7.0:
        raise ValueError("A-B shift must be between B7 (-7.0) and A7 (+7.0)")
    raw = 192 + round(amber * 2) * 2
    return max(164, min(220, raw))


def parse_wb_gm_shift(spec: str | float | int) -> int:
    """Parse Green-Magenta shift ('M1', 'M1.5', 'G0.5', '0', or float +M/-G) -> raw uint8 (164..220, step 1)."""
    if isinstance(spec, str):
        s = spec.strip().upper()
        if s in ("0", "0.0", "NONE", "OFF"):
            magenta = 0.0
        elif s.startswith("M"):
            magenta = float(s[1:])
        elif s.startswith("G"):
            magenta = -float(s[1:])
        else:
            magenta = float(s)
    else:
        magenta = float(spec)
    if not -7.0 <= magenta <= 7.0:
        raise ValueError("G-M shift must be between G7 (-7.0) and M7 (+7.0)")
    raw = 192 - round(magenta * 4)
    return max(164, min(220, raw))


def encode_shutter_speed(shutter: str | int | float) -> int:
    """Encode shutter speed like '1/250', '0.4', 2.0, or 'bulb' to Sony uint32 format."""
    if isinstance(shutter, int) and shutter > 0xFFFF:
        return shutter
    if isinstance(shutter, str):
        s = shutter.strip().lower().rstrip('s"')
        if s == "bulb":
            return 0
        if "/" in s:
            num_s, den_s = s.split("/", 1)
            return ((int(num_s) & 0xFFFF) << 16) | (int(den_s) & 0xFFFF)
        val = float(s)
    else:
        val = float(shutter)
    if val <= 0:
        return 0
    # Sony encodes 1/4s (0.25) and faster as 1/N; 0.3s and slower as N/10 (e.g. 0.4s -> 4/10 = 0x4000A)
    if val < 0.29:
        den = round(1.0 / val)
        return (1 << 16) | (den & 0xFFFF)
    num = round(val * 10)
    return ((num & 0xFFFF) << 16) | 10


def encode_iso(iso: int | str) -> int:
    """Encode ISO value ('auto' or integer like 100, 400, 3200) -> Sony uint32 format."""
    if isinstance(iso, str):
        s = iso.strip().lower()
        if s == "auto":
            return 0x00FFFFFF
        return int(s, 0) & 0xFFFFFF
    val = int(iso)
    if (val & 0xFFFFFF) == 0xFFFFFF:
        return 0x00FFFFFF
    return val & 0xFFFFFF
