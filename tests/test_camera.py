"""Tests for LupineCamera lifecycle, setters, exposure stepping, capture, and controls."""

from __future__ import annotations

from pathlib import Path

import pytest

from lupine import (
    LupineCamera,
    MockPTPTransport,
    PTPError,
    PropertyNotWritableError,
    PropertySteppingError,
    PropertyValidationError,
)


def test_handshake_uses_getdata_and_populates_status(cam: LupineCamera, mock_transport: MockPTPTransport):
    assert cam.is_connected
    assert mock_transport.handshake_phases == [1, 2, 3]
    assert cam.protocol_version == 0x00C8
    status = cam.get_status()
    assert status["mode"] == "S (Shutter Priority)"
    assert status["f_number"] == "f/4.0"

    # Enforcing Sony invariant: 0x9201 via send_command (NODATA) must fail
    with pytest.raises(PTPError):
        mock_transport.send_command(0x9201, [1, 0, 0])


def test_writable_color_and_config_setters(cam: LupineCamera):
    cam.set_white_balance("kelvin")
    cam.set_color_temperature(5200)
    cam.set_wb_shift(ab="A0.5", gm="M1.5")
    cam.set_dro("off")
    cam.set_compression("raw+jpeg_fine")
    cam.set_image_size("m")
    cam.set_aspect_ratio("16:9")
    cam.set_drive_mode("timer_2s")
    cam.set_focus_area("spot_m")
    cam.set_picture_effect("retro")

    st = cam.get_status()
    assert st["white_balance"] == "Color Temp / Filter"
    assert st["color_temperature"] == "5200K"
    assert st["wb_ab_shift"] == "A0.5"
    assert st["wb_gm_shift"] == "M1.5"
    assert st["dro_hdr"] == "Off"
    assert st["compression"] == "RAW + JPEG Fine"
    assert st["image_size"] == "M (10M)"
    assert st["aspect_ratio"] == "16:9"
    assert st["drive_mode"] == "Self-timer: 2s"
    assert st["focus_area"] == "Flexible Spot: M"
    assert st["picture_effect"] == "Retro Photo"


def test_exposure_stepping_iso_shutter_aperture_ev(cam: LupineCamera, mock_transport: MockPTPTransport):
    # In S mode (baseline), aperture is locked -> PropertyNotWritableError
    with pytest.raises(PropertyNotWritableError):
        cam.set_f_number(2.8)

    # ISO & Shutter Speed are enabled in S mode and step via 0x9207
    iso_prop = cam.set_iso(400)
    assert iso_prop.formatted == "400"
    shutter_prop = cam.set_shutter_speed("1/250")
    assert shutter_prop.formatted == "1/250s"
    ev_prop = cam.set_exposure_bias(-0.7)
    assert ev_prop.formatted == "-0.7 EV"

    # Switch dial to Manual (0x0001): aperture unlocks, EV locks
    mock_transport.set_dial_mode(0x0001)
    f_prop = cam.set_f_number(5.6)
    assert f_prop.formatted == "f/5.6"
    with pytest.raises(PropertyNotWritableError):
        cam.set_exposure_bias(0.3)

    # Relative step helpers
    assert cam.step_aperture(1).formatted == "f/6.3"
    assert cam.step_aperture(-1).formatted == "f/5.6"

    # Overshoot / non-stop target raises PropertySteppingError unless allow_closest=True
    with pytest.raises(PropertyValidationError):
        cam.set_iso(415)  # not in allowed_values
    with pytest.raises(PropertySteppingError):
        cam.set_f_number(4.2)  # between 4.0 and 4.5
    closest = cam.set_f_number(4.2, allow_closest=True)
    assert closest.formatted in ("f/4.0", "f/4.5")


def test_single_jpeg_and_dual_raw_jpeg_capture(cam: LupineCamera, tmp_path: Path):
    # Single JPEG capture
    out1 = tmp_path / "single.jpg"
    res1 = cam.capture(output_path=out1, af_wait=0.01)
    assert len(res1.files) == 1
    assert res1.primary.format == "JPEG"
    assert out1.exists() and out1.read_bytes().startswith(b"\xff\xd8")

    # RAW + JPEG Fine capture drains both .arw and .jpg cleanly
    cam.set_compression("raw+jpeg_fine")
    out2 = tmp_path / "dual.jpg"
    res2 = cam.capture(output_path=out2, af_wait=0.01)
    assert len(res2.files) == 2
    assert res2.raw is not None and res2.raw.path == tmp_path / "dual.arw"
    assert res2.jpeg is not None and res2.jpeg.path == tmp_path / "dual.jpg"
    assert (tmp_path / "dual.arw").read_bytes().startswith(b"II*\x00")
    assert (tmp_path / "dual.jpg").read_bytes().startswith(b"\xff\xd8")


def test_capture_flushes_stale_ram_object_before_shooting(
    cam: LupineCamera, mock_transport: MockPTPTransport, tmp_path: Path
):
    stale_jpeg = b"\xff\xd8\xff\xe0STALE_PREVIOUS_SHOT\xff\xd9"
    mock_transport._object_queue.append(stale_jpeg)
    mock_transport._sync_object_in_memory()
    assert cam.get_property("object_in_memory", refresh=True).value == 0x8001
    # Hardware parity: undrained RAM locks compression & drive mode to RO
    assert cam.get_property("compression_setting", refresh=True).writable is False
    assert cam.get_property("drive_mode", refresh=True).writable is False

    # Without stale flush, real Sony 0x8001 flag stays 0x8001 and capture times out
    timed_out = cam.capture(af_wait=0.01, timeout=0.35, flush_stale=False)
    assert len(timed_out.files) == 0

    # Default flush_stale=True drains stale FIFO entries first, unlocks props, and grabs fresh shot
    out = tmp_path / "fresh.jpg"
    res = cam.capture(output_path=out, af_wait=0.01)
    assert len(res.files) == 1
    assert res.primary is not None
    assert res.primary.data != stale_jpeg
    assert out.read_bytes() == res.primary.data
    assert cam.get_property("object_in_memory", refresh=True).value == 0
    assert cam.get_property("compression_setting", refresh=True).writable is True
    assert cam.get_property("drive_mode", refresh=True).writable is True


def test_capture_waits_through_af_busy_and_handles_focus_priority_failure(
    cam: LupineCamera, mock_transport: MockPTPTransport, tmp_path: Path
):
    # AF stays Busy (7) for 3 polls before locking Focused (2) -> capture must hold S2 and succeed
    mock_transport.af_busy_polls = 3
    mock_transport.af_should_fail = False
    out = tmp_path / "af_busy_ok.jpg"
    res = cam.capture(output_path=out, af_wait=0.01)
    assert len(res.files) == 1
    assert out.exists()

    # AF settles to Focus Failed (3) under Focus Priority -> shutter drops cleanly
    mock_transport.af_busy_polls = 1
    mock_transport.af_should_fail = True
    failed = cam.capture(af_wait=0.01, timeout=0.35)
    assert len(failed.files) == 0

    # Switching to pure MF (0x0001) bypasses Focus Priority even when af_should_fail=True
    mock_transport._props[0x500A].value = 0x0001
    mf_out = tmp_path / "mf_ok.jpg"
    mf_res = cam.capture(output_path=mf_out, af_wait=0.01)
    assert len(mf_res.files) == 1
    assert mf_out.exists()


def test_bulb_and_remote_controls(cam: LupineCamera, mock_transport: MockPTPTransport, tmp_path: Path):
    res = cam.capture_bulb(duration_seconds=0.05, output_path=tmp_path / "bulb.jpg")
    assert len(res.files) == 1
    assert (tmp_path / "bulb.jpg").exists()

    cam.focus_step(3)
    cam.focus_step(-1)
    assert mock_transport.focus_position_counter == 2

    cam.toggle_movie_record(hold_seconds=0.01)
    assert mock_transport._recording is True
    cam.toggle_af_mf(hold_seconds=0.01)
    cam.set_ae_lock(True)
    cam.focus_magnifier(True)
    cam.remote_key("up")

    with pytest.raises(PropertyValidationError):
        cam.focus_step(0)
    with pytest.raises(PropertyValidationError):
        cam.remote_key("diagonal")  # type: ignore[arg-type]


def test_liveview_retries_on_transient_access_denied(cam: LupineCamera, mock_transport: MockPTPTransport):
    orig_read = mock_transport.read_command
    calls = {"n": 0}

    def flaky_read(opcode, op_params=()):
        if opcode == 0x1009 and op_params == [0xFFFFC002]:
            calls["n"] += 1
            if calls["n"] <= 2:
                return 0x200F, b"", []
        return orig_read(opcode, op_params)

    mock_transport.read_command = flaky_read  # type: ignore[method-assign]
    frame = cam.get_liveview_frame(retries=4, retry_delay=0.01)
    assert calls["n"] == 3
    assert frame.jpeg.startswith(b"\xff\xd8")
