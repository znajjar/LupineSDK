"""Schema-v1 compatible camera configuration backup, diff, and restore."""

from __future__ import annotations

import base64
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .protocol.opcodes import (
    OC_SDIO_GET_ALL_EXT_DEVICE_PROP_INFO,
    OC_SDIO_GET_EXT_DEVICE_INFO,
)
from .protocol.properties import STEPPABLE_EXPOSURE_PROPS


def create_backup(camera, output_path: str | Path) -> dict[str, Any]:
    """Snapshot device metadata, raw PTP blobs, and all 60 properties to JSON."""
    metadata = camera.transport.get_device_metadata()
    vendor_opcodes = [
        f"0x{op:04X}" for op in camera.transport.get_supported_vendor_opcodes()
    ]

    rc_info, raw_ext_info, _ = camera.transport.read_command(
        OC_SDIO_GET_EXT_DEVICE_INFO, [0xC8]
    )
    camera._check_rc(rc_info, "SDIO_GetExtDeviceInfo")

    rc_props, raw_props, _ = camera.transport.read_command(
        OC_SDIO_GET_ALL_EXT_DEVICE_PROP_INFO, []
    )
    camera._check_rc(rc_props, "SDIO_GetAllExtDevicePropInfo")

    props = camera.get_all_properties()
    status = camera.get_status()

    snapshot: dict[str, Any] = {
        "schema_version": 1,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope_note": (
            "Full PC Remote PTP configuration snapshot (all Sony SDIO properties + "
            "device metadata). Sony ILCE-7M3 firmware does not expose internal system-only "
            "menus (custom buttons, Fn menu, My Menu, Wi-Fi, Picture Profiles) over USB."
        ),
        "device": metadata,
        "supported_vendor_opcodes": vendor_opcodes,
        "status_summary": status,
        "property_count": len(props),
        "writable_property_count": sum(1 for p in props.values() if p.writable),
        "properties": {
            f"0x{code:04X}": prop.to_dict() for code, prop in sorted(props.items())
        },
        "raw_payloads_base64": {
            "ext_device_info_0x9202": base64.b64encode(raw_ext_info).decode("ascii"),
            "all_ext_props_0x9209": base64.b64encode(raw_props).decode("ascii"),
        },
    }

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
    return snapshot


def diff_backup(camera, backup_path: str | Path) -> list[dict[str, Any]]:
    """Compare live camera properties against a saved JSON backup."""
    backup = json.loads(Path(backup_path).read_text(encoding="utf-8"))
    saved_props = backup.get("properties", {})
    live_props = camera.get_all_properties()

    diffs: list[dict[str, Any]] = []
    for hex_code, saved in saved_props.items():
        if saved.get("is_control"):
            continue
        code = int(saved["code_int"])
        live = live_props.get(code)
        if live is None:
            diffs.append(
                {
                    "code": hex_code,
                    "name": saved["name"],
                    "saved_value": saved["value"],
                    "saved_formatted": saved["formatted"],
                    "live_value": None,
                    "live_formatted": "<missing>",
                    "writable_now": False,
                    "steppable_now": False,
                }
            )
            continue
        if live.value != saved["value"]:
            diffs.append(
                {
                    "code": hex_code,
                    "name": live.name,
                    "saved_value": saved["value"],
                    "saved_formatted": saved["formatted"],
                    "live_value": live.value,
                    "live_formatted": live.formatted,
                    "writable_now": live.writable,
                    "steppable_now": live.steppable,
                }
            )
    return diffs


def restore_backup(
    camera,
    backup_path: str | Path,
    dry_run: bool = False,
    include_stepped: bool = False,
) -> dict[str, list[dict[str, Any]]]:
    """Restore writable (and optionally steppable) properties from a saved JSON backup.

    Always skips momentary control triggers (0xD2C1..0xD2D4) and unchanged settings.
    """
    backup = json.loads(Path(backup_path).read_text(encoding="utf-8"))
    saved_props = backup.get("properties", {})
    live_props = camera.get_all_properties()

    report: dict[str, list[dict[str, Any]]] = {
        "restored": [],
        "unchanged": [],
        "skipped_readonly": [],
        "failed": [],
    }

    for hex_code, saved in saved_props.items():
        if saved.get("is_control"):
            continue
        code = int(saved["code_int"])
        target_val = saved["value"]
        live = live_props.get(code)
        if live is None:
            report["skipped_readonly"].append(
                {"code": hex_code, "name": saved["name"], "reason": "not present on camera"}
            )
            continue
        if live.value == target_val:
            report["unchanged"].append(
                {"code": hex_code, "name": live.name, "value": live.formatted}
            )
            continue

        can_step = include_stepped and (code in STEPPABLE_EXPOSURE_PROPS) and live.steppable
        if not live.writable and not can_step:
            report["skipped_readonly"].append(
                {
                    "code": hex_code,
                    "name": live.name,
                    "saved": saved["formatted"],
                    "live": live.formatted,
                    "reason": f"read-only/disabled in current mode (gs={live.get_set}, en={live.is_enabled})",
                }
            )
            continue

        entry = {
            "code": hex_code,
            "name": live.name,
            "from": live.formatted,
            "to": saved["formatted"],
        }
        if dry_run:
            report["restored"].append({**entry, "dry_run": True})
            continue

        try:
            if can_step and not live.writable:
                camera.step_to_value(code, target_val)
            else:
                camera.set_property(code, target_val)
                time.sleep(0.35)
            report["restored"].append(entry)
        except Exception as exc:
            report["failed"].append({**entry, "error": str(exc)})

    return report
