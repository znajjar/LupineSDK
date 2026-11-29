"""Lupine SDK command-line interface for Sony Alpha cameras (ILCE-7M3)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Sequence

from .automation import exposure_bracket, focus_stack, timelapse, wb_shift_bracket
from .camera import LupineCamera
from .exif import inspect_image
from .transport import list_devices


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lupine",
        description="Lupine SDK — Programmatic USB control for Sony Alpha cameras (WPD / libusb PTP)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("detect", help="List connected PTP/WPD camera devices")

    p_status = sub.add_parser("status", help="Show current camera status")
    p_status.add_argument("--json", action="store_true", help="Output JSON")

    p_props = sub.add_parser("props", help="List Sony PTP camera properties")
    p_props.add_argument("--writable", action="store_true", help="Show only writable/steppable properties")
    p_props.add_argument("--json", action="store_true", help="Output JSON")

    p_set = sub.add_parser("set", help="Set camera color, WB, file, drive, focus, or exposure properties")
    p_set.add_argument("--wb", help="White balance preset (auto, daylight, shade, cloudy, incandescent, flash, kelvin, ...)")
    p_set.add_argument("--kelvin", type=int, help="Manual color temperature in Kelvin (2500..9900, step 100)")
    p_set.add_argument("--ab", help="WB Amber-Blue shift (e.g. A1, A0.5, B1, 0)")
    p_set.add_argument("--gm", help="WB Green-Magenta shift (e.g. M1, M1.5, G0.5, 0)")
    p_set.add_argument("--dro", help="DRO/HDR mode (off, auto, lv1..lv5, hdr_auto, hdr_1ev..hdr_6ev)")
    p_set.add_argument("--quality", help="File quality (jpeg_std, jpeg_fine, jpeg_xfine, raw, raw+jpeg_fine, ...)")
    p_set.add_argument("--size", help="JPEG image size (l, m, s)")
    p_set.add_argument("--aspect", help="Aspect ratio (3:2, 16:9)")
    p_set.add_argument("--drive", help="Drive mode (single, cont_hi+, cont_hi, cont_mid, cont_lo, timer_2s, timer_10s, ...)")
    p_set.add_argument("--focus-area", help="Focus area (wide, zone, center, spot_s, spot_m, spot_l, expand_spot)")
    p_set.add_argument("--effect", help="Picture effect (off, pop_color, retro, high_contrast_mono, ...)")
    p_set.add_argument("--iso", help="ISO sensitivity (e.g. 400 or auto; steps via 0x9207)")
    p_set.add_argument("--aperture", type=float, help="F-number (e.g. 2.8; steps via 0x9207)")
    p_set.add_argument("--shutter", help="Shutter speed (e.g. 1/250, 0.4, bulb; steps via 0x9207)")
    p_set.add_argument("--ev", type=float, help="Exposure bias EV (e.g. -0.3, +1.0; steps via 0x9207)")

    p_step = sub.add_parser("step", help="Send signed relative dial steps (+N / -N) via 0x9207")
    p_step.add_argument("--iso", type=int, help="Relative ISO steps")
    p_step.add_argument("--shutter", type=int, help="Relative shutter speed steps")
    p_step.add_argument("--aperture", type=int, help="Relative aperture steps")
    p_step.add_argument("--ev", type=int, help="Relative exposure bias steps")

    p_cap = sub.add_parser("capture", help="Trigger shutter and download photo(s) (JPEG, RAW, or RAW+JPEG)")
    p_cap.add_argument("output", nargs="?", default="capture.jpg", help="Output file path")
    p_cap.add_argument("--no-af", action="store_true", help="Skip half-press autofocus")
    p_cap.add_argument("--bulb", type=float, default=None, help="Hold shutter open for N seconds (BULB mode)")
    p_cap.add_argument("--timeout", type=float, default=12.0, help="Download wait timeout (s)")

    p_lv = sub.add_parser("liveview", help="Save a LiveView JPEG frame")
    p_lv.add_argument("output", nargs="?", default="liveview.jpg", help="Output JPEG path")

    p_stream = sub.add_parser("stream", help="Start local MJPEG LiveView HTTP server")
    p_stream.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p_stream.add_argument("--port", type=int, default=8080, help="Bind port (default: 8080)")
    p_stream.add_argument("--fps", type=float, default=15.0, help="Target FPS (default: 15)")

    p_watch = sub.add_parser("watch", help="Stream async push (WPD/USB) & property-change events")
    p_watch.add_argument(
        "--mode", choices=["auto", "wpd", "usb", "push", "poll", "hybrid"], default="hybrid"
    )
    p_watch.add_argument("--interval", type=float, default=0.25, help="Poll interval seconds")
    p_watch.add_argument("--duration", type=float, default=None, help="Optional watch duration seconds")

    p_focus = sub.add_parser("focus", help="Step focus in MF/DMF mode (-7..+7)")
    p_focus.add_argument("step", type=int, help="Focus step (-7 near to +7 far)")

    sub.add_parser("movie", help="Toggle movie recording start/stop")
    sub.add_parser("afmf", help="Toggle AF/MF focus control")

    p_ael = sub.add_parser("aelock", help="Set AE Lock state")
    p_ael.add_argument("state", choices=["on", "off"], help="on or off")

    p_mag = sub.add_parser("magnifier", help="Enable or cancel Focus Magnifier")
    p_mag.add_argument("state", choices=["on", "off"], help="on or off")

    p_key = sub.add_parser("key", help="Send remote D-pad directional press")
    p_key.add_argument("direction", choices=["up", "down", "left", "right"])

    p_tl = sub.add_parser("timelapse", help="Run a tethered timelapse sequence")
    p_tl.add_argument("--count", type=int, required=True, help="Number of frames")
    p_tl.add_argument("--interval", type=float, default=2.0, help="Interval in seconds")
    p_tl.add_argument("--out", default="timelapse", help="Output directory")
    p_tl.add_argument("--af", action="store_true", help="Autofocus before each shot")

    p_fs = sub.add_parser("focus-stack", help="Capture a focus-stacked sequence")
    p_fs.add_argument("--count", type=int, required=True, help="Number of frames")
    p_fs.add_argument("--step-size", type=int, default=2, help="Focus step (-7..+7)")
    p_fs.add_argument("--out", default="focus_stack", help="Output directory")

    p_eb = sub.add_parser("exposure-bracket", help="Capture EV exposure-bracketed frames")
    p_eb.add_argument("--evs", nargs="+", type=float, default=[-1.0, 0.0, 1.0], help="EV offsets")
    p_eb.add_argument("--out", default="bracket", help="Output directory")

    p_wb = sub.add_parser("wb-bracket", help="Capture a 4-shot WB shift A/B comparison grid")
    p_wb.add_argument("--out", default="wb_bracket", help="Output directory")

    p_bak = sub.add_parser("backup", help="Save a full PTP configuration snapshot to JSON")
    p_bak.add_argument(
        "output",
        nargs="?",
        default=None,
        help="Backup JSON path (default: backups/a7iii_backup_<timestamp>.json)",
    )

    p_diff = sub.add_parser("diff", help="Compare live camera settings against a backup JSON")
    p_diff.add_argument("backup_file", help="Path to backup JSON file")

    p_res = sub.add_parser("restore", help="Restore writable camera settings from a backup JSON")
    p_res.add_argument("backup_file", help="Path to backup JSON file")
    p_res.add_argument("--dry-run", action="store_true", help="Show changes without writing to camera")
    p_res.add_argument(
        "--include-stepped",
        action="store_true",
        help="Also restore ISO/Shutter/Aperture/EV via 0x9207 stepping",
    )

    p_exif = sub.add_parser("exif", help="Inspect EXIF, Sony MakerNotes, and RGB tint ratio of a JPEG")
    p_exif.add_argument("image_path", help="Path to JPEG image")
    p_exif.add_argument("--json", action="store_true", help="Output JSON")

    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "detect":
        devices = list_devices()
        if not devices:
            print("No PTP/WPD camera devices found.")
            return 1
        for d in devices:
            print(f"{d.friendly_name} ({d.manufacturer}) -> {d.device_id}")
        return 0

    if args.command == "exif":
        rep = inspect_image(args.image_path)
        if args.json:
            print(json.dumps(rep.to_dict(), indent=2))
        else:
            for k, v in rep.to_dict().items():
                print(f"{k:22s}: {v}")
        return 0

    with LupineCamera() as cam:
        if args.command == "status":
            status = cam.get_status()
            if args.json:
                print(json.dumps(status, indent=2))
            else:
                for k, v in status.items():
                    print(f"{k:18s}: {v}")
        elif args.command == "props":
            props = cam.get_all_properties()
            if args.writable:
                props = {
                    k: v for k, v in props.items() if v.writable or v.steppable
                }
            if args.json:
                print(
                    json.dumps(
                        {f"0x{k:04X}": v.to_dict() for k, v in sorted(props.items())},
                        indent=2,
                    )
                )
            else:
                for code, prop in sorted(props.items()):
                    tag = (
                        "CTRL"
                        if prop.is_control
                        else ("RW" if prop.writable else ("STEP" if prop.steppable else "RO"))
                    )
                    print(f"0x{code:04X}  {tag:4s}  {prop.name:28s} = {prop.formatted} (raw={prop.value!r})")
        elif args.command == "set":
            if args.wb is not None:
                cam.set_white_balance(args.wb)
            if args.kelvin is not None:
                cam.set_color_temperature(args.kelvin)
            if args.ab is not None or args.gm is not None:
                cam.set_wb_shift(ab=args.ab, gm=args.gm)
            if args.dro is not None:
                cam.set_dro(args.dro)
            if args.quality is not None:
                cam.set_compression(args.quality)
            if args.size is not None:
                cam.set_image_size(args.size)
            if args.aspect is not None:
                cam.set_aspect_ratio(args.aspect)
            if args.drive is not None:
                cam.set_drive_mode(args.drive)
            if args.focus_area is not None:
                cam.set_focus_area(args.focus_area)
            if args.effect is not None:
                cam.set_picture_effect(args.effect)
            if args.iso is not None:
                cam.set_iso(args.iso)
            if args.aperture is not None:
                cam.set_f_number(args.aperture)
            if args.shutter is not None:
                cam.set_shutter_speed(args.shutter)
            if args.ev is not None:
                cam.set_exposure_bias(args.ev)
            for k, v in cam.get_status().items():
                print(f"{k:18s}: {v}")
        elif args.command == "step":
            if args.iso is not None:
                p = cam.step_iso(args.iso)
                print(f"ISO -> {p.formatted}")
            if args.shutter is not None:
                p = cam.step_shutter(args.shutter)
                print(f"Shutter -> {p.formatted}")
            if args.aperture is not None:
                p = cam.step_aperture(args.aperture)
                print(f"Aperture -> {p.formatted}")
            if args.ev is not None:
                p = cam.step_exposure_bias(args.ev)
                print(f"Exposure Bias -> {p.formatted}")
        elif args.command == "capture":
            if args.bulb is not None:
                res = cam.capture_bulb(
                    duration_seconds=args.bulb,
                    output_path=args.output,
                    autofocus=not args.no_af,
                    timeout=max(args.timeout, args.bulb + 10.0),
                )
            else:
                res = cam.capture(
                    output_path=args.output,
                    autofocus=not args.no_af,
                    timeout=args.timeout,
                )
            if not res:
                save_dest = cam.get_property("pc_save_destination", refresh=True)
                if save_dest.value == 2:
                    print(
                        "Shutter triggered, but camera 'Still Img. Save Dest.' is set to Camera Only "
                        "(change it to PC+Camera or PC Only to download over USB)."
                    )
                else:
                    print(
                        "No image downloaded (autofocus may not have locked under Focus Priority — "
                        "try '--no-af' or manual focus, or check camera 'Still Img. Save Dest.')."
                    )
            else:
                for f in res.files:
                    print(f"Captured {f.format} ({len(f.data):,} bytes) -> {f.path}")
        elif args.command == "liveview":
            frame = cam.get_liveview_frame(args.output)
            print(f"Saved LiveView frame ({len(frame.jpeg):,} bytes) to {args.output}")
        elif args.command == "stream":
            print(f"Serving Lupine LiveView at http://{args.host}:{args.port}/ (Ctrl+C to stop)")
            try:
                cam.liveview_stream(fps=args.fps).serve_mjpeg(host=args.host, port=args.port)
            except KeyboardInterrupt:
                print("\nLiveView server stopped.")
        elif args.command == "watch":
            cam.on("*", lambda ev: print(f"[{ev.source}] {ev.kind} code={ev.event_code} params={ev.params} data={ev.data}", flush=True))
            print(f"Watching camera events (mode={args.mode}, interval={args.interval}s)... Ctrl+C to stop")
            with cam.monitor_events(mode=args.mode, poll_interval=args.interval):
                try:
                    if args.duration is not None:
                        time.sleep(args.duration)
                    else:
                        while True:
                            time.sleep(0.5)
                except KeyboardInterrupt:
                    print("\nStopped watching.")
        elif args.command == "focus":
            cam.focus_step(args.step)
            print(f"Sent focus step {args.step:+d}")
        elif args.command == "movie":
            cam.toggle_movie_record()
            print("Toggled movie recording.")
        elif args.command == "afmf":
            cam.toggle_af_mf()
            print("Toggled AF/MF.")
        elif args.command == "aelock":
            cam.set_ae_lock(args.state == "on")
            print(f"AE Lock -> {args.state}")
        elif args.command == "magnifier":
            cam.focus_magnifier(args.state == "on")
            print(f"Focus magnifier -> {args.state}")
        elif args.command == "key":
            cam.remote_key(args.direction)
            print(f"Pressed remote key {args.direction}")
        elif args.command == "timelapse":
            results = timelapse(
                cam,
                count=args.count,
                interval_seconds=args.interval,
                output_dir=args.out,
                autofocus=args.af,
                on_capture=lambda i, r: print(f"[{i}/{args.count}] saved {r.primary.path if r.primary else 'none'}"),
            )
            print(f"Timelapse complete ({len(results)} frames in {Path(args.out).resolve()})")
        elif args.command == "focus-stack":
            results = focus_stack(
                cam,
                count=args.count,
                step_size=args.step_size,
                output_dir=args.out,
                on_capture=lambda i, r: print(f"[{i}/{args.count}] saved {r.primary.path if r.primary else 'none'}"),
            )
            print(f"Focus stack complete ({len(results)} frames in {Path(args.out).resolve()})")
        elif args.command == "exposure-bracket":
            results = exposure_bracket(
                cam,
                ev_offsets=args.evs,
                output_dir=args.out,
                on_capture=lambda i, ev, r: print(f"[{i}] EV={ev:+.1f} -> {r.primary.path if r.primary else 'none'}"),
            )
            print(f"Exposure bracket complete ({len(results)} frames in {Path(args.out).resolve()})")
        elif args.command == "wb-bracket":
            summary = wb_shift_bracket(cam, output_dir=args.out)
            print(json.dumps(summary, indent=2))
        elif args.command == "backup":
            out = args.output or f"backups/a7iii_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            snap = cam.create_backup(out)
            print(
                f"Backup saved to {out} "
                f"({snap['property_count']} properties total, "
                f"{snap['writable_property_count']} writable in current mode)"
            )
        elif args.command == "diff":
            diffs = cam.diff_backup(args.backup_file)
            if not diffs:
                print("No differences — live camera matches backup.")
            else:
                for d in diffs:
                    rw = "RW" if d["writable_now"] else ("STEP" if d.get("steppable_now") else "RO")
                    print(
                        f"{d['code']} [{rw}] {d['name']}: "
                        f"backup={d['saved_formatted']} -> live={d['live_formatted']}"
                    )
        elif args.command == "restore":
            report = cam.restore_backup(
                args.backup_file,
                dry_run=args.dry_run,
                include_stepped=args.include_stepped,
            )
            print(json.dumps(report, indent=2))

    return 0


if __name__ == "__main__":
    sys.exit(main())
