"""Live hardware integration tests against a physical Sony Alpha 7 III (ILCE-7M3).

Run explicitly with:
    $env:LUPINE_LIVE_TEST="1"; .\\.venv\\Scripts\\python.exe -m pytest tests/test_hardware_live.py -v -s
"""

from __future__ import annotations

import io
import os
import threading
import time
import urllib.request
from pathlib import Path

import pytest
from PIL import Image

from lupine import (
    CameraEvent,
    LupineCamera,
    PropertyNotWritableError,
    exposure_bracket,
    find_sony_cameras,
    focus_stack,
    inspect_image,
    timelapse,
    wb_shift_bracket,
)

pytestmark = [
    pytest.mark.hardware,
    pytest.mark.skipif(
        os.environ.get("LUPINE_LIVE_TEST") != "1",
        reason="Set LUPINE_LIVE_TEST=1 to run live camera hardware tests",
    ),
]

ROOT_DIR = Path(__file__).resolve().parent.parent
PRE_TEST_BACKUP = ROOT_DIR / "backups" / "pre_live_test_snapshot.json"

# Volatile telemetry fields that naturally change during shooting/metering/battery drain
VOLATILE_DIFF_PROPS = frozenset(
    {
        "battery_level",
        "remaining_shots_or_space",
        "object_in_memory",
        "f_number",
        "liveview_frame_info",
        "still_image_write_status",
    }
)


@pytest.fixture(scope="module")
def live_cam():
    cam = LupineCamera()
    cam.connect(ready_timeout=5.0)
    cam.create_backup(PRE_TEST_BACKUP)
    try:
        st = cam.get_status()
        print(
            f"\n[LIVE FIXTURE] Connected {st['model']} | battery={st['battery']} | mode={st['mode']}"
        )
        yield cam
    finally:
        try:
            if PRE_TEST_BACKUP.exists():
                rep = cam.restore_backup(PRE_TEST_BACKUP, include_stepped=True)
                print(
                    f"[LIVE FIXTURE] Restored={len(rep['restored'])} failed={rep['failed']}"
                )
                time.sleep(0.4)
                remaining_diffs = [
                    d
                    for d in cam.diff_backup(PRE_TEST_BACKUP)
                    if d["name"] not in VOLATILE_DIFF_PROPS
                ]
                print(f"[LIVE FIXTURE] Non-volatile drift after restore: {remaining_diffs}")
                PRE_TEST_BACKUP.unlink(missing_ok=True)
        finally:
            cam.disconnect()


def test_01_discovery_handshake_and_telemetry(live_cam: LupineCamera):
    discovered = LupineCamera.discover()
    assert len(discovered) >= 1
    assert len(find_sony_cameras()) >= 1
    assert live_cam.protocol_version == 0x00C8

    opcodes = set(live_cam.transport.get_supported_vendor_opcodes())
    assert {0x9201, 0x9202, 0x9205, 0x9207, 0x9209}.issubset(opcodes)

    meta = live_cam.transport.get_device_metadata()
    assert meta.get("model") == "ILCE-7M3"
    assert meta.get("serial_number")

    props = live_cam.get_all_properties()
    assert len(props) == 60

    st = live_cam.get_status()
    print("[01 STATUS]", st)
    assert st["liveview_status"] == "Ready"
    assert st["white_balance"] != "0x0000"
    assert st["iso"] != "0"
    assert st["shutter_speed"] != "--"
    assert st["focus_mode"] != "0x0000"
    assert st["focus_area"] != "0x0000"


def test_02_all_writable_config_setters(live_cam: LupineCamera):
    def check_prop(name: str, expected: str):
        time.sleep(0.35)
        val = live_cam.get_property(name, refresh=True).formatted
        print(f"  {name:20s} -> {val}")
        assert val == expected

    # White balance & Kelvin
    live_cam.set_white_balance("daylight")
    check_prop("white_balance", "Daylight")
    live_cam.set_color_temperature(5200)
    check_prop("white_balance", "Color Temp / Filter")
    check_prop("color_temperature", "5200K")
    live_cam.set_white_balance("auto")
    check_prop("white_balance", "Auto")

    # WB Shift A-B / G-M
    live_cam.set_wb_shift(ab="A1", gm="M1.5")
    check_prop("wb_ab_shift", "A1")
    check_prop("wb_gm_shift", "M1.5")
    live_cam.set_wb_shift(ab="0", gm="0")
    check_prop("wb_ab_shift", "0")
    check_prop("wb_gm_shift", "0")

    # DRO / HDR
    live_cam.set_dro("off")
    check_prop("dro_hdr", "Off")
    live_cam.set_dro("lv2")
    check_prop("dro_hdr", "DRO Lv2")
    live_cam.set_dro("auto")
    check_prop("dro_hdr", "DRO Auto")

    # Compression
    live_cam.set_compression("jpeg_xfine")
    check_prop("compression_setting", "JPEG Extra Fine")
    live_cam.set_compression("jpeg_fine")
    check_prop("compression_setting", "JPEG Fine")

    # Image Size
    live_cam.set_image_size("m")
    check_prop("image_size", "M (10M)")
    live_cam.set_image_size("l")
    check_prop("image_size", "L (24M)")

    # Aspect Ratio
    live_cam.set_aspect_ratio("16:9")
    check_prop("aspect_ratio", "16:9")
    live_cam.set_aspect_ratio("3:2")
    check_prop("aspect_ratio", "3:2")

    # Drive Mode
    live_cam.set_drive_mode("timer_2s")
    check_prop("drive_mode", "Self-timer: 2s")
    live_cam.set_drive_mode("single")
    check_prop("drive_mode", "Single Shooting")

    # Focus Area
    live_cam.set_focus_area("spot_m")
    check_prop("focus_area", "Flexible Spot: M")
    live_cam.set_focus_area("wide")
    check_prop("focus_area", "Wide")

    # Picture Effect (may be locked on camera if e.g. a Picture Profile is active)
    if live_cam.get_property("picture_effect", refresh=True).writable:
        live_cam.set_picture_effect("retro")
        check_prop("picture_effect", "Retro Photo")
        live_cam.set_picture_effect("off")
        check_prop("picture_effect", "Off")
    else:
        print("  picture_effect       -> skipped (disabled in current camera menu state)")


def test_03_exposure_stepping_and_dial_lock(live_cam: LupineCamera):
    mode = live_cam.get_property("exposure_program").formatted
    print(f"[03 MODE] {mode}")
    if "S (" in mode:
        with pytest.raises(PropertyNotWritableError):
            live_cam.set_f_number(5.6)

    # Exposure Bias
    orig_ev = live_cam.get_property("exposure_bias").value
    t0 = time.monotonic()
    p_ev1 = live_cam.step_exposure_bias(1)
    p_ev2 = live_cam.set_exposure_bias(-0.3)
    print(f"  EV stepped -> {p_ev1.formatted} -> {p_ev2.formatted} ({time.monotonic() - t0:.2f}s)")
    assert p_ev2.formatted == "-0.3 EV"
    live_cam.set_exposure_bias(orig_ev / 1000.0)

    # ISO
    orig_iso = live_cam.get_property("iso").value
    t0 = time.monotonic()
    p_iso1 = live_cam.step_iso(1)
    p_iso2 = live_cam.set_iso(400)
    print(f"  ISO stepped -> {p_iso1.formatted} -> {p_iso2.formatted} ({time.monotonic() - t0:.2f}s)")
    assert p_iso2.formatted == "400"
    live_cam.set_iso("auto" if (orig_iso & 0xFFFFFF) == 0xFFFFFF else orig_iso)

    # Shutter Speed (writable/steppable in S or M mode)
    shutter_prop = live_cam.get_property("shutter_speed")
    if shutter_prop.steppable:
        orig_shutter = shutter_prop.value
        t0 = time.monotonic()
        p_sh1 = live_cam.step_shutter(1)
        p_sh2 = live_cam.set_shutter_speed("1/125")
        print(f"  Shutter stepped -> {p_sh1.formatted} -> {p_sh2.formatted} ({time.monotonic() - t0:.2f}s)")
        assert p_sh2.formatted == "1/125s"
        live_cam.step_to_value(0xD20D, orig_shutter)

    # Flash Compensation
    orig_fc = live_cam.get_property("flash_compensation").value
    p_fc = live_cam.step_flash_compensation(1)
    print(f"  Flash Comp stepped -> {p_fc.formatted}")
    assert p_fc.value != orig_fc
    live_cam.set_flash_compensation(orig_fc / 1000.0)


def test_04_async_wpd_events_and_hybrid_monitor(live_cam: LupineCamera):
    # 1. Pure WPD Advise push test
    wpd_events: list[CameraEvent] = []
    unsub = live_cam.on("*", wpd_events.append)
    try:
        with live_cam.monitor_events(mode="wpd", poll_interval=0.15):
            live_cam.set_wb_gm_shift("M0.5")
            live_cam.autofocus(hold_seconds=0.25)
            live_cam.set_wb_gm_shift("0")
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                live_cam.transport.pump_events(0.05)
        print(
            f"[04 WPD PUSH] received {len(wpd_events)} events: "
            + str([(e.kind, e.event_code, e.params) for e in wpd_events])
        )
    finally:
        unsub()

    # 2. Hybrid mode test (guarantees delivery via WPD push or poll fallback)
    hybrid_events: list[CameraEvent] = []
    unsub2 = live_cam.on("*", hybrid_events.append)
    try:
        with live_cam.monitor_events(mode="hybrid", poll_interval=0.15):
            live_cam.set_dro("off")
            time.sleep(0.45)
            live_cam.set_dro("auto")
            time.sleep(0.45)
        prop_evs = [e for e in hybrid_events if e.kind == "property_changed"]
        print(
            f"[04 HYBRID] received {len(prop_evs)} property_changed events: "
            + str([(e.source, e.params, e.data.get("name")) for e in prop_evs])
        )
        assert len(prop_evs) >= 1
    finally:
        unsub2()


def test_05_momentary_controls(live_cam: LupineCamera):
    live_cam.autofocus(hold_seconds=0.35)
    live_cam.focus_step(2)
    time.sleep(0.2)
    live_cam.focus_step(-2)

    live_cam.set_ae_lock(True)
    time.sleep(0.15)
    live_cam.set_ae_lock(False)

    live_cam.focus_magnifier(True)
    time.sleep(0.2)
    live_cam.focus_magnifier(False)

    live_cam.remote_key("right")
    live_cam.remote_key("left")

    # Toggle AF/MF twice to return to original DMF state
    orig_fm = live_cam.get_property("focus_mode", refresh=True).value
    live_cam.toggle_af_mf(hold_seconds=0.15)
    time.sleep(0.2)
    live_cam.toggle_af_mf(hold_seconds=0.15)
    time.sleep(0.2)
    cur_fm = live_cam.get_property("focus_mode", refresh=True).value
    print(f"[05 FOCUS MODE] orig=0x{orig_fm:04X} after_double_toggle=0x{cur_fm:04X}")
    assert cur_fm == orig_fm


def test_06_liveview_stream_and_mjpeg_server(live_cam: LupineCamera):
    single = live_cam.get_liveview_frame()
    im = single.to_pil()
    assert im.size == (1024, 680)

    stream = live_cam.liveview_stream(fps=15.0)
    t0 = time.monotonic()
    frames = []
    for frame in stream:
        frames.append(frame)
        if len(frames) >= 5:
            break
    dt = time.monotonic() - t0
    print(f"[06 LIVEVIEW] 5 frames in {dt:.2f}s ({len(frames) / dt:.1f} fps), size={len(frames[-1].jpeg):,}B")
    assert all(f.jpeg.startswith(b"\xff\xd8") for f in frames)

    server = stream.create_mjpeg_server(host="127.0.0.1", port=0)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
            assert r.status == 200 and b"Lupine LiveView" in r.read()
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/snapshot.jpg", timeout=5) as r:
            snap = r.read()
            assert snap.startswith(b"\xff\xd8")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/status.json", timeout=5) as r:
            assert b"ILCE-7M3" in r.read()
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/stream.mjpg", timeout=5) as r:
            chunk = b""
            for _ in range(25):
                chunk += r.read(16384)
                if chunk.count(b"--frame") >= 2:
                    break
            assert chunk.count(b"--frame") >= 2
    finally:
        stream.stop()
        server.shutdown()
        server.server_close()
        t.join(timeout=2)


def test_07_captures_jpeg_dual_raw_jpeg_and_exif(live_cam: LupineCamera, tmp_path: Path):
    # 1. Single JPEG Fine
    live_cam.set_compression("jpeg_fine")
    time.sleep(0.25)
    out_single = tmp_path / "live_single.jpg"
    res1 = live_cam.capture(output_path=out_single, autofocus=True, af_wait=0.4, timeout=15.0)
    print(f"[07 SINGLE] files={[(f.format, len(f.data)) for f in res1.files]} in {res1.elapsed_seconds:.2f}s")
    assert len(res1.files) == 1
    assert res1.jpeg is not None and out_single.exists()
    rep = inspect_image(out_single)
    assert rep.model == "ILCE-7M3"
    assert rep.software == "ILCE-7M3 v4.01"
    assert (rep.width, rep.height) == (6000, 4000)

    # 2. Dual RAW + JPEG Fine
    live_cam.set_compression("raw+jpeg_fine")
    time.sleep(0.3)
    try:
        out_dual = tmp_path / "live_dual.jpg"
        res2 = live_cam.capture(output_path=out_dual, autofocus=False, timeout=20.0)
        d215_after = live_cam.get_property("object_in_memory", refresh=True).value
        print(
            f"[07 DUAL RAW+JPG] files={[(f.format, len(f.data), str(f.path)) for f in res2.files]} "
            f"in {res2.elapsed_seconds:.2f}s | D215_after=0x{d215_after:04X}"
        )
        assert len(res2.files) == 2
        assert res2.raw is not None and res2.raw.data[:4] in (b"II*\x00", b"MM\x00*")
        assert res2.jpeg is not None and res2.jpeg.data[:2] == b"\xff\xd8"
        assert (tmp_path / "live_dual.arw").exists()
        assert (tmp_path / "live_dual.jpg").exists()
        assert d215_after == 0
    finally:
        live_cam.set_compression("jpeg_fine")
        time.sleep(0.25)


def test_08_automation_and_backup_restore(live_cam: LupineCamera, tmp_path: Path):
    # Timelapse (2 frames)
    tl = timelapse(live_cam, count=2, interval_seconds=0.5, output_dir=tmp_path / "tl", autofocus=False)
    assert len(tl) == 2 and all(len(r.files) == 1 for r in tl)

    # Focus stack (2 frames)
    fs = focus_stack(live_cam, count=2, step_size=2, output_dir=tmp_path / "fs", settle_seconds=0.25)
    assert len(fs) == 2 and all(len(r.files) == 1 for r in fs)
    live_cam.focus_step(-2)

    # Exposure bracket (3 frames)
    eb = exposure_bracket(live_cam, ev_offsets=(-0.3, 0.0, 0.3), output_dir=tmp_path / "eb")
    assert len(eb) == 3 and all(len(r.files) == 1 for r in eb)

    # WB shift bracket (2 frames + contact sheet)
    wb = wb_shift_bracket(
        live_cam,
        presets=[("stock", "0", "0", "auto"), ("tuned", "A0.5", "M1.5", "off")],
        output_dir=tmp_path / "wb",
        make_contact_sheet=True,
        restore_after=True,
    )
    print("[08 WB BRACKET]", wb["shots"])
    assert Path(wb["contact_sheet"]).exists()
    assert wb["shots"][0]["exif_wb_shift"] == [0.0, 0.0]
    assert wb["shots"][1]["exif_wb_shift"] == [0.5, 1.5]

    # Backup -> mutate -> diff -> restore -> diff cycle
    bak_file = tmp_path / "test_bak.json"
    live_cam.create_backup(bak_file)
    live_cam.set_wb_gm_shift("M1")
    live_cam.set_dro("off")
    diffs = live_cam.diff_backup(bak_file)
    assert {"wb_gm_shift", "dro_hdr"}.issubset({d["name"] for d in diffs})
    rep = live_cam.restore_backup(bak_file)
    assert rep["failed"] == []
    time.sleep(0.35)
    after_diffs = [d for d in live_cam.diff_backup(bak_file) if d["name"] not in VOLATILE_DIFF_PROPS]
    assert after_diffs == []
