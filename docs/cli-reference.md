# CLI Reference

Installing the package exposes the `lupine` executable (`lupine.cli:main`). You can also invoke it as `python -m lupine.cli` or via the backwards-compatibility script `python cli.py`.

```bash
lupine <subcommand> [options]
```

- **Offline subcommands** (no camera connection opened): `detect` (enumerates OS devices only), `exif` (inspects a local JPEG).
- **Online subcommands**: Open a session with `LupineCamera()` using the default native OS transport, execute the command, and disconnect cleanly on exit.
- **Exit codes:** `0` on success; `detect` returns `1` when no PTP/WPD camera devices are found; uncaught SDK errors exit non-zero.

---

## Discovery & Inspection

### `lupine detect`
Lists all connected PTP (Linux/macOS) or WPD (Windows) camera devices.

```bash
lupine detect
```
Output format: `<friendly_name> (<manufacturer>) -> <device_id>`. Exits `1` if none are found.

### `lupine status`
Prints the camera's human-readable telemetry snapshot (`cam.get_status()`).

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--json` | `False` | Emit formatted JSON instead of aligned key/value lines |

```bash
lupine status
lupine status --json
```

### `lupine props`
Lists all Sony PTP device properties decoded from `0x9209`. Each text line displays `0xCODE`, an access tag (`RW`, `STEP`, `RO`, or `CTRL`), canonical name, formatted value, and raw value.

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--writable` | `False` | Show only properties where `writable` or `steppable` is `True` |
| `--json` | `False` | Emit JSON dictionary keyed by `"0xXXXX"` (`CameraProperty.to_dict()`) |

```bash
lupine props
lupine props --writable
lupine props --json
```

### `lupine exif`
Parses EXIF, Sony MakerNotes, and RGB color-balance metrics (`mean_rgb`, `green_tint_ratio`, `rb_ratio`) from a local JPEG file (no camera required).

| Argument / Flag | Default | Description |
| :--- | :--- | :--- |
| `image_path` | *(required)* | Path to JPEG file |
| `--json` | `False` | Emit JSON (`ExifReport.to_dict()`) |

```bash
lupine exif shot.jpg
lupine exif shot.jpg --json
```

---

## Configuration & Exposure Controls

### `lupine set`
Modifies one or more camera settings in a single session, then prints the updated camera status. Direct settings use `0x9205`; exposure settings (`--iso`, `--aperture`, `--shutter`, `--ev`) step via `0x9207`.

| Flag | Type | Examples / Accepted Values |
| :--- | :--- | :--- |
| `--wb` | `str` | `auto`, `daylight`, `shade`, `cloudy`, `incandescent`, `flash`, `kelvin`, `custom1`..`custom3`, `underwater`, or hex/int code |
| `--kelvin` | `int` | Manual color temperature `2500`..`9900` (step `100`; switches WB to `kelvin` automatically) |
| `--ab` | `str` | Amber-Blue WB shift (`A0.5`, `A2`, `B1.5`, `0`) |
| `--gm` | `str` | Green-Magenta WB shift (`M1`, `M1.5`, `G0.5`, `0`) |
| `--dro` | `str` | `off`, `auto`, `lv1`..`lv5`, `hdr_auto`, `hdr_1ev`..`hdr_6ev` |
| `--quality` | `str` | `jpeg_std`, `jpeg_fine`, `jpeg_xfine`, `raw`, `raw+jpeg_std`, `raw+jpeg_fine`, `raw+jpeg_xfine` |
| `--size` | `str` | `l`, `m`, `s` (or `large`/`24m`, `medium`/`10m`, `small`/`6m`) |
| `--aspect` | `str` | `3:2`, `16:9` |
| `--drive` | `str` | `single`, `cont_hi+`, `cont_hi`, `cont_mid`, `cont_lo`, `timer_2s`, `timer_5s`, `timer_10s`, `timer_10s_3x`, `timer_10s_5x`, `wb_bracket_lo`, `wb_bracket_hi` |
| `--focus-area` | `str` | `wide`, `zone`, `center`, `spot_s`, `spot_m`, `spot_l`, `expand_spot` |
| `--effect` | `str` | `off`, `pop_color`, `retro`, `high_contrast_mono`, `rich_mono`, `toy_normal`, etc. |
| `--iso` | `str` | `auto`, `100`, `400`, `3200`, etc. |
| `--aperture` | `float` | `2.8`, `4.0`, `5.6`, etc. (requires `M` or `A` mode) |
| `--shutter` | `str` | `1/250`, `0.4`, `2.0`, `bulb` (requires `M` or `S` mode) |
| `--ev` | `float` | `-1.0`, `-0.3`, `+0.7`, etc. |

```bash
lupine set --wb auto --ab A0.5 --gm M1.5 --dro off --quality raw+jpeg_fine
lupine set --iso 400 --shutter 1/250 --ev -0.3
```

### `lupine step`
Sends signed relative dial steps (`+N` / `-N`) via `0x9207` and prints the resulting formatted value(s).

| Flag | Type | Description |
| :--- | :--- | :--- |
| `--iso` | `int` | Relative ISO dial steps |
| `--shutter` | `int` | Relative shutter dial steps (`+1` faster, `-1` slower on A7 III) |
| `--aperture` | `int` | Relative aperture dial steps |
| `--ev` | `int` | Relative exposure bias steps |

```bash
lupine step --iso 1 --shutter -2
```

---

## Capture, LiveView & Events

### `lupine capture`
Triggers the shutter and downloads captured image(s) (single JPEG, single `.arw` RAW, or dual `.arw` + `.jpg` in RAW+JPEG mode).

| Argument / Flag | Default | Description |
| :--- | :--- | :--- |
| `output` | `capture.jpg` | Output file path (in RAW+JPEG mode, saves both `.arw` and `.jpg` with the same stem) |
| `--no-af` | `False` | Skip the half-press autofocus hold (`autofocus=False`) |
| `--bulb` | `None` | Hold shutter open for `N` seconds using `capture_bulb()` (camera must be in `BULB`; effective download timeout is `max(--timeout, N + 10.0)`) |
| `--timeout` | `12.0` | Download wait timeout in seconds |

```bash
lupine capture shot.jpg
lupine capture shot.jpg --no-af --timeout 20
lupine capture long_exp.jpg --bulb 5.0 --no-af
```

### `lupine liveview`
Captures and saves a single LiveView JPEG frame (`1024×680` on A7 III).

| Argument | Default | Description |
| :--- | :--- | :--- |
| `output` | `liveview.jpg` | Output JPEG path |

```bash
lupine liveview preview.jpg
```

### `lupine stream`
Starts the local MJPEG LiveView HTTP preview server (serves HTML UI at `/`, MJPEG stream at `/stream.mjpg`, single JPEG at `/snapshot.jpg`, and JSON status at `/status.json`). Stop with `Ctrl+C`.

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--host` | `127.0.0.1` | Bind host address |
| `--port` | `8080` | Bind TCP port |
| `--fps` | `15.0` | Target frame rate |

```bash
lupine stream --host 127.0.0.1 --port 8080 --fps 15
```

### `lupine watch`
Streams asynchronous push events (WPD `Advise` / USB Interrupt-IN) and/or property-diff poll events to stdout until `Ctrl+C` or `--duration` expires.

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--mode` | `hybrid` | One of `auto`, `wpd`, `usb`, `push`, `poll`, `hybrid` |
| `--interval` | `0.25` | Property-diff poll interval in seconds |
| `--duration` | `None` | Optional duration in seconds before exiting automatically |

```bash
lupine watch --mode hybrid --interval 0.25
lupine watch --mode usb --duration 30
```

---

## Momentary Controls

| Command | Arguments | Description |
| :--- | :--- | :--- |
| `lupine focus <step>` | `step`: `int` (`-7`..`+7`, non-zero) | Step lens focus in MF/DMF mode (`-` near, `+` far) |
| `lupine movie` | *(none)* | Toggle movie recording start/stop |
| `lupine afmf` | *(none)* | Toggle AF/MF focus control |
| `lupine aelock <state>` | `state`: `on` \| `off` | Engage or release Auto Exposure Lock |
| `lupine magnifier <state>` | `state`: `on` \| `off` | Enable or cancel Focus Magnifier |
| `lupine key <direction>` | `direction`: `up` \| `down` \| `left` \| `right` | Send a remote D-pad press |

```bash
lupine focus 3
lupine movie
lupine afmf
lupine aelock on
lupine magnifier on
lupine key right
```

---

## Automation Workflows

### `lupine timelapse`
Captures a timed sequence into `--out` as `tl_0001.jpg`, `tl_0002.jpg`, ...

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--count` | *(required)* | Number of frames |
| `--interval` | `2.0` | Interval between shot starts in seconds |
| `--out` | `timelapse` | Output directory |
| `--af` | `False` | Autofocus before each shot |

```bash
lupine timelapse --count 10 --interval 5 --out tl_out
```

### `lupine focus-stack`
Captures frames while nudging focus (`focus_step`) between shots (`fs_0001.jpg`, ...).

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--count` | *(required)* | Number of frames |
| `--step-size` | `2` | Focus step per frame (`-7`..`+7`, non-zero) |
| `--out` | `focus_stack` | Output directory |

```bash
lupine focus-stack --count 5 --step-size 2 --out fs_out
```

### `lupine exposure-bracket`
Steps EV compensation across `--evs`, captures each frame, and restores the original EV afterwards.

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--evs` | `-1.0 0.0 1.0` | Space-separated EV offsets (`float`) |
| `--out` | `bracket` | Output directory |

```bash
lupine exposure-bracket --evs -1 0 1 --out eb_out
```

### `lupine wb-bracket`
Captures the 4-shot WB shift/DRO A/B series (`stock`, `mild_magenta`, `warm_natural`, `warm_natural_dro_off`), builds `contact_sheet.jpg`, restores original WB/DRO settings, and prints the JSON summary.

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--out` | `wb_bracket` | Output directory |

```bash
lupine wb-bracket --out wb_out
```

---

## Configuration Backup, Diff & Restore

### `lupine backup`
Saves a full schema-v1 JSON snapshot of all 60 PTP properties, metadata, and raw binary payloads.

| Argument | Default | Description |
| :--- | :--- | :--- |
| `output` | `backups/a7iii_backup_<YYYYMMDD_HHMMSS>.json` | Destination JSON file path |

```bash
lupine backup backups/baseline.json
```

### `lupine diff`
Compares live camera state against a backup JSON file (ignoring momentary control triggers) and prints each differing property tagged with `[RW]`, `[STEP]`, or `[RO]`.

```bash
lupine diff backups/baseline.json
```

### `lupine restore`
Restores writable (and optionally steppable exposure) settings from a backup JSON file and prints the JSON report (`restored`, `unchanged`, `skipped_readonly`, `failed`).

| Argument / Flag | Default | Description |
| :--- | :--- | :--- |
| `backup_file` | *(required)* | Path to backup JSON file |
| `--dry-run` | `False` | Report planned changes without writing to the camera |
| `--include-stepped` | `False` | Also restore enabled exposure properties (`ISO`, `Shutter`, `Aperture`, `EV`, `Flash Comp`) via `0x9207` stepping |

```bash
lupine restore backups/baseline.json --dry-run
lupine restore backups/baseline.json --include-stepped
```
