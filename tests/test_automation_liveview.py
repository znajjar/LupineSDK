"""Tests for LiveView streaming, automation workflows, CLI, and alpha3 compatibility."""

from __future__ import annotations

import itertools
import threading
import urllib.request
from pathlib import Path

import alpha3
import lupine
from lupine import (
    LupineCamera,
    exposure_bracket,
    focus_stack,
    timelapse,
    wb_shift_bracket,
)
from lupine.cli import main as cli_main


def test_liveview_stream_and_mjpeg_http_server(cam: LupineCamera):
    stream = cam.liveview_stream(fps=60.0)
    frames = list(itertools.islice(stream, 2))
    assert len(frames) == 2
    assert frames[0].jpeg.startswith(b"\xff\xd8")
    pil_im = frames[0].to_pil()
    assert pil_im.size == (1024, 680)

    server = stream.create_mjpeg_server(host="127.0.0.1", port=0)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as resp:
            assert resp.status == 200
            assert b"Lupine LiveView" in resp.read()
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/snapshot.jpg", timeout=3) as resp:
            assert resp.status == 200
            assert resp.read().startswith(b"\xff\xd8")
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/status.json", timeout=3) as resp:
            assert resp.status == 200
            assert b"ILCE-7M3" in resp.read()
    finally:
        stream.stop()
        server.shutdown()
        server.server_close()
        t.join(timeout=2)


def test_automation_workflows(cam: LupineCamera, mock_transport, tmp_path: Path):
    tl_res = timelapse(cam, count=2, interval_seconds=0.01, output_dir=tmp_path / "tl")
    assert len(tl_res) == 2
    assert (tmp_path / "tl" / "tl_0001.jpg").exists()

    fs_res = focus_stack(cam, count=3, step_size=2, output_dir=tmp_path / "fs", settle_seconds=0.01)
    assert len(fs_res) == 3
    assert mock_transport.focus_position_counter == 4  # 2 steps between 3 shots

    eb_res = exposure_bracket(cam, ev_offsets=(-0.7, 0.0, 0.7), output_dir=tmp_path / "eb")
    assert len(eb_res) == 3
    assert cam.get_property("exposure_bias").value == 0  # restored

    wb_res = wb_shift_bracket(
        cam,
        presets=[("stock", "0", "0", "auto"), ("warm", "A0.5", "M1.5", "off")],
        output_dir=tmp_path / "wb",
        make_contact_sheet=True,
        restore_after=True,
    )
    assert len(wb_res["shots"]) == 2
    assert Path(wb_res["contact_sheet"]).exists()
    assert cam.get_property("wb_gm_shift").value == 192  # restored


def test_cli_exif_and_alpha3_compat(capsys):
    sample = Path(__file__).resolve().parent / "fixtures" / "sample_sony.jpg"
    rc = cli_main(["exif", str(sample), "--json"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "ILCE-7M3 v4.01" in out
    assert alpha3.SonyAlpha3 is lupine.LupineCamera
