"""Tests for Sony PTP/SDIO binary protocol codecs and calibrated property parsers."""

from __future__ import annotations

import base64
import json
import struct
from pathlib import Path

import pytest

from lupine.protocol import (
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
    PROP_WB_AB_SHIFT,
    PROP_WB_GM_SHIFT,
    detect_image_format,
    encode_iso,
    encode_shutter_speed,
    extract_liveview_jpeg,
    format_property_value,
    pack_ptp_value,
    parse_all_ext_device_props,
    parse_ext_device_info,
    parse_wb_ab_shift,
    parse_wb_gm_shift,
    resolve_enum_alias,
    serialize_all_ext_device_props,
    shutter_to_seconds,
    unpack_ptp_value,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
BASELINE_BACKUP = FIXTURES_DIR / "a7iii_sample_backup.json"


def test_real_0x9209_and_0x9202_payloads_from_baseline():
    bak = json.loads(BASELINE_BACKUP.read_text(encoding="utf-8"))
    raw_info = base64.b64decode(bak["raw_payloads_base64"]["ext_device_info_0x9202"])
    raw_props = base64.b64decode(bak["raw_payloads_base64"]["all_ext_props_0x9209"])

    assert len(raw_props) == 1697
    ext = parse_ext_device_info(raw_info)
    assert ext.protocol_version == 0x00C8
    assert len(ext.supported_properties) > 20

    props = parse_all_ext_device_props(raw_props)
    assert len(props) == 60
    assert props[0x500E].formatted == "S (Shutter Priority)"
    assert props[0x5007].formatted == "f/4.0"
    assert props[0xD20D].formatted == "0.4s"
    assert props[0xD21E].formatted == "Auto"

    # Re-serialize and re-parse must produce identical property values and descriptors
    roundtrip = parse_all_ext_device_props(serialize_all_ext_device_props(props))
    assert set(roundtrip) == set(props)
    for code in props:
        assert roundtrip[code].value == props[code].value
        assert roundtrip[code].allowed_values == props[code].allowed_values
        assert roundtrip[code].value_range == props[code].value_range


def test_calibrated_wb_ab_and_gm_shifts():
    # G-M axis (0xD210): <192 = Magenta, >192 = Green, step 1 = 0.25
    assert parse_wb_gm_shift("0") == 192
    assert parse_wb_gm_shift("M1.5") == 186
    assert parse_wb_gm_shift("M2") == 184
    assert parse_wb_gm_shift("G2") == 200
    assert format_property_value(PROP_WB_GM_SHIFT, 192) == "0"
    assert format_property_value(PROP_WB_GM_SHIFT, 186) == "M1.5"
    assert format_property_value(PROP_WB_GM_SHIFT, 200) == "G2"

    # A-B axis (0xD21C): >192 = Amber, <192 = Blue, step 2 = 0.5
    assert parse_wb_ab_shift("0") == 192
    assert parse_wb_ab_shift("A0.5") == 194
    assert parse_wb_ab_shift("A2") == 200
    assert parse_wb_ab_shift("B1") == 188
    assert format_property_value(PROP_WB_AB_SHIFT, 192) == "0"
    assert format_property_value(PROP_WB_AB_SHIFT, 194) == "A0.5"
    assert format_property_value(PROP_WB_AB_SHIFT, 188) == "B1"

    with pytest.raises(ValueError):
        parse_wb_gm_shift("M8")
    with pytest.raises(ValueError):
        parse_wb_ab_shift("A8")


def test_shutter_speed_and_iso_codecs():
    s250 = encode_shutter_speed("1/250")
    assert format_property_value(0xD20D, s250) == "1/250s"
    s04 = encode_shutter_speed("0.4")
    assert format_property_value(0xD20D, s04) == "0.4s"
    sbulb = encode_shutter_speed("bulb")
    assert format_property_value(0xD20D, sbulb) == "BULB"

    assert shutter_to_seconds(s250) < shutter_to_seconds(s04) < shutter_to_seconds(sbulb)
    assert encode_iso("auto") == 0x00FFFFFF
    assert encode_iso(800) == 800


def test_ptp_string_and_liveview_header_extraction():
    packed = pack_ptp_value(0xFFFF, "Lupine")
    text, end_off = unpack_ptp_value(0xFFFF, packed, 0)
    assert text == "Lupine"
    assert end_off == len(packed)

    fake_jpeg = b"\xff\xd8\xff\xe0MOCKJPEG\xff\xd9"
    header = struct.pack("<II", 16, len(fake_jpeg)) + b"\xaa" * 8
    jpeg, hdr = extract_liveview_jpeg(header + fake_jpeg)
    assert jpeg == fake_jpeg
    assert hdr == header

    assert detect_image_format(fake_jpeg) == ("JPEG", ".jpg")
    assert detect_image_format(b"II*\x00rest") == ("ARW", ".arw")
    assert detect_image_format(b"1234") == ("BIN", ".bin")


@pytest.mark.parametrize(
    "aliases,valid,sample_key,expected",
    [
        (DRO_HDR_ALIASES, set(DRO_HDR_MAP), "off", 1),
        (COMPRESSION_ALIASES, set(COMPRESSION_MAP), "raw+jpeg_fine", 19),
        (IMAGE_SIZE_ALIASES, set(IMAGE_SIZE_MAP), "m", 2),
        (ASPECT_RATIO_ALIASES, set(ASPECT_RATIO_MAP), "16:9", 2),
        (DRIVE_MODE_ALIASES, set(DRIVE_MODE_MAP), "cont_hi+", 0x8010),
        (FOCUS_AREA_ALIASES, set(FOCUS_AREA_MAP), "spot_m", 0x0102),
        (PICTURE_EFFECT_ALIASES, set(PICTURE_EFFECT_MAP), "retro", 0x8030),
    ],
)
def test_enum_alias_resolutions(aliases, valid, sample_key, expected):
    assert resolve_enum_alias(sample_key, aliases, valid) == expected
