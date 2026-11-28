"""Automated tethered shooting workflows: timelapse, focus stack, bracketing."""

from __future__ import annotations

import io
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from PIL import Image, ImageDraw, ImageFont, ImageStat

from .exif import inspect_image


def timelapse(
    camera,
    count: int,
    interval_seconds: float,
    output_dir: str | Path = "timelapse",
    prefix: str = "tl",
    autofocus: bool = False,
    on_capture: Callable[[int, Any], None] | None = None,
) -> list[Any]:
    """Capture `count` shots spaced by `interval_seconds` into `output_dir`."""
    if count <= 0:
        raise ValueError("count must be positive")
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    results = []

    for idx in range(1, count + 1):
        t0 = time.monotonic()
        target = out / f"{prefix}_{idx:04d}.jpg"
        res = camera.capture(output_path=target, autofocus=autofocus)
        results.append(res)
        if on_capture is not None:
            on_capture(idx, res)
        if idx < count:
            sleep_for = interval_seconds - (time.monotonic() - t0)
            if sleep_for > 0:
                time.sleep(sleep_for)
    return results


def focus_stack(
    camera,
    count: int,
    step_size: int = 2,
    output_dir: str | Path = "focus_stack",
    prefix: str = "fs",
    settle_seconds: float = 0.35,
    on_capture: Callable[[int, Any], None] | None = None,
) -> list[Any]:
    """Capture `count` frames while stepping focus (`-7..+7`) between each frame."""
    if count <= 0:
        raise ValueError("count must be positive")
    if not -7 <= step_size <= 7 or step_size == 0:
        raise ValueError("step_size must be a non-zero integer between -7 and +7")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    results = []

    for idx in range(1, count + 1):
        target = out / f"{prefix}_{idx:04d}.jpg"
        res = camera.capture(output_path=target, autofocus=False)
        results.append(res)
        if on_capture is not None:
            on_capture(idx, res)
        if idx < count:
            camera.focus_step(step_size)
            time.sleep(settle_seconds)
    return results


def exposure_bracket(
    camera,
    ev_offsets: Sequence[float] = (-1.0, 0.0, 1.0),
    output_dir: str | Path = "bracket",
    prefix: str = "eb",
    autofocus: bool = False,
    restore_after: bool = True,
    on_capture: Callable[[int, float, Any], None] | None = None,
) -> list[Any]:
    """Capture a bracketed sequence across `ev_offsets` using EV compensation stepping."""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    original_ev = camera.get_property("exposure_bias").value
    results = []

    try:
        for idx, ev in enumerate(ev_offsets, start=1):
            camera.set_exposure_bias(ev, allow_closest=True)
            time.sleep(0.15)
            tag = f"{ev:+.1f}".replace("+", "p").replace("-", "m").replace(".", "_")
            target = out / f"{prefix}_{idx:02d}_{tag}ev.jpg"
            res = camera.capture(output_path=target, autofocus=autofocus)
            results.append(res)
            if on_capture is not None:
                on_capture(idx, ev, res)
    finally:
        if restore_after:
            try:
                camera.set_exposure_bias(original_ev / 1000.0, allow_closest=True)
            except Exception:
                pass
    return results


def wb_shift_bracket(
    camera,
    presets: Sequence[tuple[str, str | float, str | float, str | int]] | None = None,
    output_dir: str | Path = "wb_bracket",
    make_contact_sheet: bool = True,
    restore_after: bool = True,
) -> dict[str, Any]:
    """Capture a white-balance shift A/B series and optionally build a contact sheet.

    Each preset is `(name, ab_shift, gm_shift, dro_mode)`.
    """
    if presets is None:
        presets = [
            ("stock", "0", "0", "auto"),
            ("mild_magenta", "0", "M1", "auto"),
            ("warm_natural", "A0.5", "M1.5", "auto"),
            ("warm_natural_dro_off", "A0.5", "M1.5", "off"),
        ]

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    orig_wb = camera.get_property("white_balance").value
    orig_ab = camera.get_property("wb_ab_shift").value
    orig_gm = camera.get_property("wb_gm_shift").value
    orig_dro = camera.get_property("dro_hdr").value

    shots: list[dict[str, Any]] = []
    tiles: list[Image.Image] = []

    try:
        for idx, (name, ab, gm, dro) in enumerate(presets, start=1):
            camera.set_white_balance("auto")
            camera.set_wb_shift(ab=ab, gm=gm)
            camera.set_dro(dro)
            time.sleep(0.35)

            fname = f"{idx:02d}_{name}.jpg"
            res = camera.capture(output_path=out / fname, autofocus=(idx == 1))
            jpeg_bytes = res.data or b""
            im = Image.open(io.BytesIO(jpeg_bytes)).convert("RGB")
            r, g, b = [round(x, 1) for x in ImageStat.Stat(im).mean]
            rb_avg = (r + b) / 2.0
            g_ratio = round(g / rb_avg, 3) if rb_avg > 0 else 1.0

            exif_info = inspect_image(jpeg_bytes)
            shots.append(
                {
                    "name": name,
                    "path": str(out / fname),
                    "ab": str(ab),
                    "gm": str(gm),
                    "dro": str(dro),
                    "mean_rgb": [r, g, b],
                    "green_tint_ratio": g_ratio,
                    "exif_wb_shift": [exif_info.wb_shift_ab, exif_info.wb_shift_gm],
                }
            )

            if make_contact_sheet:
                thumb = im.resize((1200, 800), Image.Resampling.LANCZOS)
                draw = ImageDraw.Draw(thumb)
                draw.rectangle([0, 0, 1200, 52], fill=(20, 20, 20))
                font = None
                for font_name in (
                    "arial.ttf",
                    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                    "DejaVuSans.ttf",
                ):
                    try:
                        font = ImageFont.truetype(font_name, 24)
                        break
                    except Exception:
                        continue
                if font is None:
                    font = ImageFont.load_default()
                label = f"{idx}. {name} (AB={ab}, GM={gm}, DRO={dro}) | G/RB={g_ratio:.3f}"
                draw.text((14, 12), label, fill=(255, 255, 255), font=font)
                tiles.append(thumb)
    finally:
        if restore_after:
            try:
                camera.set_white_balance(orig_wb)
                camera.set_property(0xD21C, orig_ab)
                time.sleep(0.25)
                camera.set_property(0xD210, orig_gm)
                time.sleep(0.25)
                camera.set_dro(orig_dro)
            except Exception:
                pass

    contact_sheet_path = None
    if make_contact_sheet and tiles:
        cols = 2 if len(tiles) > 1 else 1
        rows = (len(tiles) + cols - 1) // cols
        grid = Image.new("RGB", (cols * 1200, rows * 800))
        for i, tile in enumerate(tiles):
            x = (i % cols) * 1200
            y = (i // cols) * 800
            grid.paste(tile, (x, y))
        cs_path = out / "contact_sheet.jpg"
        grid.save(cs_path, quality=92)
        contact_sheet_path = str(cs_path)

    return {"shots": shots, "contact_sheet": contact_sheet_path}
