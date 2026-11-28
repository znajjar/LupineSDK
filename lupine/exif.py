"""EXIF and Sony MakerNote inspector for captured JPEG/TIFF images."""

from __future__ import annotations

import io
import struct
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from PIL import ExifTags, Image, ImageStat

from .protocol.properties import DRO_HDR_MAP

SONY_DRO_MN_MAP: dict[int, str] = {
    0: "Off",
    1: "Standard",
    2: "Advanced: Auto",
    3: "Auto",
    16: "Lv1",
    17: "Lv2",
    18: "Lv3",
    19: "Lv4",
    20: "Lv5",
}

SONY_PICTURE_EFFECT_MN_MAP: dict[int, str] = {
    0: "Off",
    1: "Toy Camera",
    2: "Pop Color",
    3: "Posterization",
    4: "Posterization B&W",
    5: "Retro Photo",
    6: "Soft High-key",
    7: "Partial Color (Red)",
    8: "Partial Color (Green)",
    9: "Partial Color (Blue)",
    10: "Partial Color (Yellow)",
    13: "High Contrast Monochrome",
    16: "Toy Camera (Cool)",
    17: "Toy Camera (Warm)",
    18: "Toy Camera (Green)",
    19: "Toy Camera (Magenta)",
    32: "Soft Focus (Low)",
    33: "Soft Focus (Mid)",
    34: "Soft Focus (High)",
    48: "Miniature (Auto)",
    64: "Watercolor",
    80: "Illustration",
    97: "Rich-tone Monochrome",
}

SONY_LENS_CORRECTION_MAP: dict[int, str] = {
    0: "Off",
    1: "On",
    2: "Auto",
}


@dataclass
class ExifReport:
    """Decoded EXIF, Sony MakerNote, and color balance metrics for an image."""

    source: str
    width: int
    height: int
    make: str
    model: str
    software: str
    lens_model: str
    exposure_time: str
    f_number: str
    iso: int | None
    exposure_bias: str
    color_space: str
    creative_style: str
    contrast: int | None
    saturation: int | None
    sharpness: int | None
    dro: str
    picture_effect: str
    wb_shift_ab: float | None
    wb_shift_gm: float | None
    color_temp_k: int | None
    vignetting_correction: str
    ca_correction: str
    distortion_correction: str
    mean_rgb: tuple[float, float, float]
    green_tint_ratio: float
    rb_ratio: float

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["mean_rgb"] = list(self.mean_rgb)
        return d


def _read_ifd(tiff: bytes, endian: str, off: int) -> dict[int, tuple[int, int, Any, int]]:
    n = struct.unpack_from(endian + "H", tiff, off)[0]
    entries: dict[int, tuple[int, int, Any, int]] = {}
    tsizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8}
    for i in range(n):
        eoff = off + 2 + i * 12
        if eoff + 12 > len(tiff):
            break
        tag, typ, cnt, val_off = struct.unpack_from(endian + "HHII", tiff, eoff)
        sz = tsizes.get(typ, 1) * cnt
        data = tiff[eoff + 8 : eoff + 8 + sz] if sz <= 4 else tiff[val_off : val_off + sz]
        if typ == 2:
            val: Any = data.decode("ascii", errors="replace").rstrip("\x00")
        elif typ == 3 and len(data) == 2 * cnt:
            u = struct.unpack(endian + "H" * cnt, data)
            val = u[0] if cnt == 1 else u
        elif typ == 4 and len(data) == 4 * cnt:
            u = struct.unpack(endian + "I" * cnt, data)
            val = u[0] if cnt == 1 else u
        elif typ == 8 and len(data) == 2 * cnt:
            u = struct.unpack(endian + "h" * cnt, data)
            val = u[0] if cnt == 1 else u
        elif typ == 9 and len(data) == 4 * cnt:
            u = struct.unpack(endian + "i" * cnt, data)
            val = u[0] if cnt == 1 else u
        elif typ == 5 and len(data) == 8 * cnt:
            nums = struct.unpack(endian + "II" * cnt, data)
            val = [(nums[j], nums[j + 1]) for j in range(0, len(nums), 2)]
        elif typ == 10 and len(data) == 8 * cnt:
            nums = struct.unpack(endian + "ii" * cnt, data)
            val = [(nums[j], nums[j + 1]) for j in range(0, len(nums), 2)]
        else:
            val = data
        entries[tag] = (typ, cnt, val, val_off)
    return entries


def _fmt_rational(val: Any) -> str:
    if isinstance(val, list) and val:
        n, d = val[0]
        if d == 0:
            return "0"
        if n == 0:
            return "0"
        if n < d and d % n == 0:
            return f"1/{d // n}s"
        return f"{n / d:.2f}s"
    return str(val)


def inspect_image(image: str | Path | bytes) -> ExifReport:
    """Parse EXIF, Sony MakerNotes, and mean RGB / green-tint ratio from a JPEG."""
    if isinstance(image, (str, Path)):
        p = Path(image)
        raw = p.read_bytes()
        source = str(p)
    else:
        raw = bytes(image)
        source = "<bytes>"

    im = Image.open(io.BytesIO(raw)).convert("RGB")
    mean_r, mean_g, mean_b = [round(x, 2) for x in ImageStat.Stat(im).mean]
    rb_avg = (mean_r + mean_b) / 2.0
    green_tint_ratio = round(mean_g / rb_avg, 4) if rb_avg > 0 else 1.0
    rb_ratio = round(mean_r / mean_b, 4) if mean_b > 0 else 1.0

    make = model = software = lens_model = ""
    exposure_time = f_number = exposure_bias = ""
    iso: int | None = None
    color_space = "Unknown"
    creative_style = "Unknown"
    contrast = saturation = sharpness = None
    dro = "Unknown"
    picture_effect = "Unknown"
    wb_shift_ab = wb_shift_gm = None
    color_temp_k = None
    vig = ca = dist = "Unknown"

    idx = raw.find(b"Exif\x00\x00")
    if idx != -1:
        tiff = raw[idx + 6 :]
        endian = "<" if tiff[:2] == b"II" else ">"
        ifd0_off = struct.unpack_from(endian + "I", tiff, 4)[0]
        ifd0 = _read_ifd(tiff, endian, ifd0_off)
        make = str(ifd0[0x010F][2]) if 0x010F in ifd0 else ""
        model = str(ifd0[0x0110][2]) if 0x0110 in ifd0 else ""
        software = str(ifd0[0x0131][2]) if 0x0131 in ifd0 else ""

        if 0x8769 in ifd0:
            exif_ifd = _read_ifd(tiff, endian, int(ifd0[0x8769][2]))
            if 0xA434 in exif_ifd:
                lens_model = str(exif_ifd[0xA434][2])
            if 0x829A in exif_ifd:
                exposure_time = _fmt_rational(exif_ifd[0x829A][2])
            if 0x829D in exif_ifd:
                n, d = exif_ifd[0x829D][2][0]
                f_number = f"f/{n / d:.1f}" if d else ""
            if 0x8827 in exif_ifd and isinstance(exif_ifd[0x8827][2], int):
                iso = exif_ifd[0x8827][2]
            if 0x9204 in exif_ifd:
                n, d = exif_ifd[0x9204][2][0]
                exposure_bias = f"{n / d:+.1f} EV" if d else "+0.0 EV"
            if 0xA001 in exif_ifd:
                cs = exif_ifd[0xA001][2]
                color_space = {1: "sRGB", 2: "AdobeRGB", 65535: "Uncalibrated"}.get(cs, str(cs))

            if 0x927C in exif_ifd:
                mn_off = exif_ifd[0x927C][3]
                start = mn_off + 12 if tiff[mn_off : mn_off + 9] == b"SONY DSC " else mn_off
                if start < len(tiff):
                    mn = _read_ifd(tiff, endian, start)
                    if 0xB020 in mn:
                        creative_style = str(mn[0xB020][2])
                    if 0x2004 in mn and isinstance(mn[0x2004][2], int):
                        contrast = mn[0x2004][2]
                    if 0x2005 in mn and isinstance(mn[0x2005][2], int):
                        saturation = mn[0x2005][2]
                    if 0x2006 in mn and isinstance(mn[0x2006][2], int):
                        sharpness = mn[0x2006][2]
                    if 0xB025 in mn and isinstance(mn[0xB025][2], int):
                        dv = mn[0xB025][2]
                        dro = SONY_DRO_MN_MAP.get(dv, DRO_HDR_MAP.get(dv, str(dv)))
                    if 0x200E in mn and isinstance(mn[0x200E][2], int):
                        pv = mn[0x200E][2]
                        picture_effect = SONY_PICTURE_EFFECT_MN_MAP.get(pv, str(pv))
                    if 0x2026 in mn and isinstance(mn[0x2026][2], tuple) and len(mn[0x2026][2]) == 2:
                        ab_p, gm_p = mn[0x2026][2]
                        wb_shift_ab = ab_p / 1000.0
                        wb_shift_gm = gm_p / 1000.0
                    elif 0x2014 in mn and isinstance(mn[0x2014][2], tuple) and len(mn[0x2014][2]) == 2:
                        wb_shift_ab = float(mn[0x2014][2][0])
                        wb_shift_gm = float(mn[0x2014][2][1])
                    if 0xB021 in mn and isinstance(mn[0xB021][2], int) and mn[0xB021][2] > 0:
                        color_temp_k = mn[0xB021][2]
                    if 0x2011 in mn and isinstance(mn[0x2011][2], int):
                        vig = SONY_LENS_CORRECTION_MAP.get(mn[0x2011][2], str(mn[0x2011][2]))
                    if 0x2012 in mn and isinstance(mn[0x2012][2], int):
                        ca = SONY_LENS_CORRECTION_MAP.get(mn[0x2012][2], str(mn[0x2012][2]))
                    if 0x2013 in mn and isinstance(mn[0x2013][2], int):
                        dist = SONY_LENS_CORRECTION_MAP.get(mn[0x2013][2], str(mn[0x2013][2]))

    # Fallback Pillow EXIF if MakerNote parse didn't populate standard fields
    if not model:
        pil_exif = im.getexif()
        make = str(pil_exif.get(0x010F, ""))
        model = str(pil_exif.get(0x0110, ""))
        software = str(pil_exif.get(0x0131, ""))
        ex_sub = pil_exif.get_ifd(ExifTags.IFD.Exif)
        if not lens_model and 0xA434 in ex_sub:
            lens_model = str(ex_sub[0xA434])

    return ExifReport(
        source=source,
        width=im.width,
        height=im.height,
        make=make,
        model=model,
        software=software,
        lens_model=lens_model,
        exposure_time=exposure_time,
        f_number=f_number,
        iso=iso,
        exposure_bias=exposure_bias,
        color_space=color_space,
        creative_style=creative_style,
        contrast=contrast,
        saturation=saturation,
        sharpness=sharpness,
        dro=dro,
        picture_effect=picture_effect,
        wb_shift_ab=wb_shift_ab,
        wb_shift_gm=wb_shift_gm,
        color_temp_k=color_temp_k,
        vignetting_correction=vig,
        ca_correction=ca,
        distortion_correction=dist,
        mean_rgb=(mean_r, mean_g, mean_b),
        green_tint_ratio=green_tint_ratio,
        rb_ratio=rb_ratio,
    )
