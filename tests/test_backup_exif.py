"""Tests for backup/diff/restore compatibility and Sony MakerNote EXIF inspection."""

from __future__ import annotations

import json
from pathlib import Path

from lupine import LupineCamera, inspect_image

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
BASELINE_BACKUP = FIXTURES_DIR / "a7iii_sample_backup.json"
SAMPLE_CAPTURE = FIXTURES_DIR / "sample_sony.jpg"


def test_backup_diff_and_restore_against_real_baseline(cam: LupineCamera, tmp_path: Path):
    # Real baseline matches the mock seeded from it
    assert cam.diff_backup(BASELINE_BACKUP) == []

    # Modify writable + stepped properties
    cam.set_wb_shift(ab="A0.5", gm="M1.5")
    cam.set_dro("off")
    cam.set_iso(400)

    diffs = cam.diff_backup(BASELINE_BACKUP)
    diff_names = {d["name"] for d in diffs}
    assert {"wb_ab_shift", "wb_gm_shift", "dro_hdr", "iso"} <= diff_names

    # Dry run does not mutate camera
    dry = cam.restore_backup(BASELINE_BACKUP, dry_run=True)
    assert len(dry["restored"]) == 3
    assert cam.get_property("wb_gm_shift").formatted == "M1.5"

    # Restore writable settings (skips CTRL triggers and stepped ISO by default)
    rep = cam.restore_backup(BASELINE_BACKUP)
    assert rep["failed"] == []
    assert {e["name"] for e in rep["restored"]} == {"wb_ab_shift", "wb_gm_shift", "dro_hdr"}

    # Restore stepped ISO too when include_stepped=True
    rep2 = cam.restore_backup(BASELINE_BACKUP, include_stepped=True)
    assert rep2["failed"] == []
    assert any(e["name"] == "iso" for e in rep2["restored"])
    assert cam.diff_backup(BASELINE_BACKUP) == []

    # Creating a new backup preserves schema_version 1 & raw binary payloads
    new_bak = tmp_path / "new_bak.json"
    snap = cam.create_backup(new_bak)
    loaded = json.loads(new_bak.read_text(encoding="utf-8"))
    assert snap["schema_version"] == 1
    assert loaded["property_count"] == 60
    assert "all_ext_props_0x9209" in loaded["raw_payloads_base64"]


def test_inspect_sample_sony_exif_and_makernote():
    rep = inspect_image(SAMPLE_CAPTURE)
    assert rep.make == "SONY"
    assert rep.model == "ILCE-7M3"
    assert rep.software == "ILCE-7M3 v4.01"
    assert rep.lens_model == "FE 28-70mm F3.5-5.6 OSS"
    assert rep.width == 64 and rep.height == 48
    assert rep.exposure_time == "1/125s"
    assert rep.f_number == "f/4.0"
    assert rep.iso == 400
    assert rep.creative_style == "Standard"
    assert rep.dro == "Auto"
    assert rep.picture_effect == "Off"
    assert rep.wb_shift_ab == 0.0 and rep.wb_shift_gm == 0.0
    assert rep.green_tint_ratio > 1.0
