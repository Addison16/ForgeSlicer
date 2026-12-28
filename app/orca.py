"""Isolated single-plate OrcaSlicer jobs for SimpleAF machines.

Only generated STL and settings files cross the process boundary. In particular,
uploaded 3MF projects, profile scripts and profile names never reach OrcaSlicer.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
import zlib
from pathlib import Path
from typing import Callable

from . import print_code

_MATERIALS = json.loads((Path(__file__).resolve().parents[1] / "profiles/materials.json").read_text())
_FAMILY = {"k1max": "K1 Max", "k1": "K1", "k1c": "K1C", "k1se": "K1 SE"}
_PROFILE_KEYS = ("machine_profile", "filament_profile", "process_profile")


def machines() -> list[dict]:
    return [
        dict(
            id=key,
            name="Creality " + name,
            width=300 if key == "k1max" else 220,
            depth=300 if key == "k1max" else 220,
            height=300 if key == "k1max" else 250,
        )
        for key, name in _FAMILY.items()
    ]


def _choice(label, *choices):
    return dict(label=label, default=choices[0], choices=list(choices))


def _number(label, default, low, high, unit="", step=1, minimum_manual=None):
    field = dict(label=label, default=default, min=low, max=high, step=step, unit=unit)
    if minimum_manual is not None:
        field["manual_min"] = minimum_manual  # 0 inherits the material or profile value
    return field


def options_schema() -> dict:
    return {
        "filament": dict(
            _choice("Material", *_MATERIALS),
            presets={
                key: dict(
                    temp=row["hotend"],
                    first_temp=row["first"],
                    bed_temp=row["bed"],
                    first_bed_temp=row["bed_first"],
                    flow=100,
                    max_flow=row["max_flow"],
                    price=row["price"],
                )
                for key, row in _MATERIALS.items()
            },
        ),
        "nozzle": _choice("Nozzle (mm)", 0.4, 0.6, 0.8),
        "layer": _number("Layer height", 0.2, 0.08, 0.56, "mm", 0.01),
        "copies": _number("Copies", 1, 1, 20),
        "infill": _number("Infill density", 15, 0, 100, "%"),
        "pattern": _choice(
            "Infill pattern", "gyroid", "grid", "cubic", "rectilinear", "honeycomb", "adaptivecubic"
        ),
        "walls": _number("Wall loops", 3, 1, 12),
        "supports": _choice("Supports", "off", "normal", "tree", "normal-bed", "tree-bed"),
        "brim": _choice("Brim", "off", "auto", "outer"),
        "bed_type": _choice("Build plate", "Textured PEI Plate", "High Temp Plate"),
        "orientation": _choice("Orientation", "as-placed", "auto", "largest-face"),
        "top": _number("Top layers", 4, 0, 20),
        "bottom": _number("Bottom layers", 3, 0, 20),
        "seam": _choice("Seam", "aligned", "nearest", "back", "random"),
        "temp": _number("Nozzle", 0, 0, 285, "°C", minimum_manual=180),
        "bed_temp": _number("Bed", 0, 0, 100, "°C", minimum_manual=25),
        "flow": _number("Flow ratio", 0, 0, 120, "%", 0.1, minimum_manual=80),
        "max_flow": _number("Volumetric limit", 0, 0, 32, "mm³/s", 0.1, minimum_manual=1),
        "speed": _number("Inner wall speed", 0, 0, 300, "mm/s", minimum_manual=10),
        "ironing": _choice("Ironing", "off", "top", "topmost"),
        "raft": _number("Raft layers", 0, 0, 8),
        "price": _number("Spool price", 0, 0, 1000, "$/kg", 0.01),
        "angle": _number("Support angle", 30, 0, 80, "°"),
        "brim_width": _number("Brim width", 5, 1, 20, "mm", 0.5),
        "skirt": _number("Skirt loops", 0, 0, 8),
        "wall_generator": _choice("Wall generator", "arachne", "classic"),
        "compensation": _number("Elephant foot compensation", 0.1, 0, 0.5, "mm", 0.01),
    }


def validate_options(options: dict) -> dict:
    schema = options_schema()
    if not isinstance(options, dict) or options.keys() - schema.keys() - set(_PROFILE_KEYS):
        raise ValueError("Unknown slice settings. Refresh the page and check the preset.")
    values = {}
    for key in _PROFILE_KEYS:
        value = options.get(key)
        if value in (None, ""):
            continue
        _verify_id(value)
        values[key] = value
    for key, rule in schema.items():
        val = options.get(key, rule["default"])
        error = f"Invalid {rule['label'].lower()} setting."
        if "choices" in rule:
            if val not in rule["choices"] or type(val) is bool:
                raise ValueError(error)
        else:
            if type(val) not in (int, float) or not rule["min"] <= val <= rule["max"]:
                raise ValueError(error)
            scaled = (val - rule["min"]) / rule["step"]
            if not math.isclose(scaled, round(scaled), abs_tol=1e-6):
                raise ValueError(error)
            if val and val < rule.get("manual_min", 0):
                raise ValueError(
                    f"{rule['label']} must be at least {rule['manual_min']} or 0 for preset."
                )
            val = int(val) if rule["step"] == 1 else round(val, 4)
        values[key] = val
    nozzle = values["nozzle"]
    if not round(nozzle * 0.2, 2) <= values["layer"] <= round(nozzle * 0.7, 2):
        raise ValueError(
            f"Choose a layer height of {nozzle * 0.2:.2f}–{nozzle * 0.7:.2f} mm for that nozzle."
        )
    return values


# Imported Orca user presets are usually partial deltas. Read only these typed,
# bounded parameters. Never inherit arbitrary paths, options, scripts or code.
_IMPORT = {
    "machine": {
        "retraction_length": (0, 2.5),
        "retraction_speed": (5, 80),
        "deretraction_speed": (0, 80),
        "retraction_minimum_travel": (0, 10),
        "z_hop": (0, 2),
        "retract_when_changing_layer": (0, 1),
        "wipe": (0, 1),
        "wipe_distance": (0, 10),
        "nozzle_diameter": (0.4, 0.8),
    },
    "filament": {
        "filament_density": (0.5, 3),
        "filament_flow_ratio": (0.8, 1.2),
        "filament_cost": (0, 1000),
        "filament_max_volumetric_speed": (1, 32),
        "fan_min_speed": (0, 100),
        "fan_max_speed": (0, 100),
        "close_fan_the_first_x_layers": (0, 10),
        "full_fan_speed_layer": (0, 10),
        "slow_down_layer_time": (1, 60),
        "slow_down_min_speed": (1, 60),
        "nozzle_temperature_initial_layer": (180, 285),
        "nozzle_temperature": (180, 285),
        "textured_plate_temp": (25, 100),
        "textured_plate_temp_initial_layer": (25, 100),
        "hot_plate_temp": (25, 100),
        "hot_plate_temp_initial_layer": (25, 100),
        "pressure_advance": (0, 0.25),
        "enable_pressure_advance": (0, 1),
    },
    "process": {
        "initial_layer_speed": (5, 100),
        "initial_layer_infill_speed": (5, 140),
        "inner_wall_speed": (10, 300),
        "outer_wall_speed": (5, 220),
        "sparse_infill_speed": (10, 300),
        "internal_solid_infill_speed": (10, 250),
        "top_surface_speed": (5, 160),
        "travel_speed": (25, 500),
        "support_speed": (5, 220),
        "bridge_speed": (5, 140),
        "default_acceleration": (100, 10000),
        "outer_wall_acceleration": (100, 6000),
        "inner_wall_acceleration": (100, 10000),
        "travel_acceleration": (100, 12000),
        "initial_layer_acceleration": (100, 3000),
        "top_surface_acceleration": (100, 6000),
        "layer_height": (0.08, 0.56),
        "wall_loops": (1, 12),
        "top_shell_layers": (0, 20),
        "bottom_shell_layers": (0, 20),
        "sparse_infill_density": (0, 100),
        "support_top_z_distance": (0.05, 0.6),
        "support_object_xy_distance": (0.1, 2),
        "support_threshold_angle": (0, 80),
        "brim_width": (1, 20),
        "skirt_loops": (0, 8),
        "elefant_foot_compensation": (0, 0.5),
    },
}
# These fields map directly to editable controls. All other imported values are
# applied underneath the controls, allowing separate first and later temperatures.
_CONTROL = {
    "nozzle_diameter": "nozzle",
    "layer_height": "layer",
    "wall_loops": "walls",
    "top_shell_layers": "top",
    "bottom_shell_layers": "bottom",
    "sparse_infill_density": "infill",
    "support_threshold_angle": "angle",
    "brim_width": "brim_width",
    "skirt_loops": "skirt",
    "elefant_foot_compensation": "compensation",
}
_ENUMS = {
    "sparse_infill_pattern": "pattern",
    "seam_position": "seam",
    "wall_generator": "wall_generator",
    "filament_type": "filament",
}


def _verify_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{24}", value):
        raise ValueError("Invalid preset identifier.")


def _one(value):
    if isinstance(value, list):
        return value[0] if value else None
    return value


def _filter_profile(preset: dict) -> dict | None:
    if not isinstance(preset, dict):
        return None
    kind = preset.get("type")
    if kind not in tuple(_IMPORT):
        for key, group in (
            ("printer_settings_id", "machine"),
            ("filament_settings_id", "filament"),
            ("print_settings_id", "process"),
        ):
            if key in preset:
                kind = group
                break
        else:
            return None
    name = preset.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    numeric, defaults = {}, {}
    schema = options_schema()
    if kind == "filament" and "filament_type" in preset:
        if _one(preset["filament_type"]) not in tuple(_MATERIALS):
            return None
    for key, (low, high) in _IMPORT[kind].items():
        value = _one(preset.get(key))
        if type(value) not in (int, float, str):
            continue
        raw = str(value).strip()
        if key == "sparse_infill_density":
            raw = raw.removesuffix("%")
        if not re.fullmatch(r"\d{0,5}(?:\.\d{1,6})?", raw) or not raw:
            continue
        number = float(raw)
        if not low <= number <= high:
            continue
        if (
            key.startswith(("nozzle_temperature", "hot_plate_temp", "textured_plate_temp"))
            and not number.is_integer()
        ):
            continue
        if key in ("enable_pressure_advance", "retract_when_changing_layer", "wipe") and number not in (
            0,
            1,
        ):
            continue
        if key in _CONTROL:
            dst = _CONTROL[key]
            rule = schema[dst]
            if "choices" in rule:
                if number not in rule["choices"]:
                    continue
            elif not math.isclose(number / rule["step"], round(number / rule["step"]), abs_tol=1e-6):
                continue
            defaults[dst] = number
        else:
            numeric[key] = number
    for key, dst in _ENUMS.items():
        if (kind == "filament" and dst == "filament") or (kind == "process" and dst != "filament"):
            value = _one(preset.get(key))
            if value in schema[dst]["choices"]:
                defaults[dst] = value
    if kind == "machine" and "nozzle_diameter" in preset and "nozzle" not in defaults:
        return None
    if not numeric and not defaults:
        return None
    return dict(type=kind, name=" ".join(name.split())[:96], values=numeric, defaults=defaults)


def _public_profile(key, preset):
    return dict(
        id=key,
        type=preset["type"],
        name=preset["name"],
        defaults=preset["defaults"],
        fields=sorted(list(preset["defaults"]) + list(preset["values"])),
    )


def _read_profile(profile_dir, key):
    _verify_id(key)
    try:
        payload = (profile_dir / f"{key}.json").read_bytes()
    except FileNotFoundError as exc:
        raise ValueError("Selected preset is unavailable. Choose another preset.") from exc
    if hashlib.sha256(payload).hexdigest()[:24] != key:
        raise ValueError("Preset data changed. Import it again.")
    return json.loads(payload)


def list_profiles(profile_dir: Path) -> list[dict]:
    rows = []
    for path in profile_dir.glob("*.json"):
        with contextlib.suppress(ValueError, KeyError):
            rows.append(_public_profile(path.stem, _read_profile(profile_dir, path.stem)))
    return sorted(rows, key=lambda p: (p["type"], p["name"].casefold()))


def _documents(content):
    if len(content) > 10 * 1024 * 1024:
        raise ValueError("Preset bundle exceeds 10 MiB.")
    source = io.BytesIO(content)
    if not zipfile.is_zipfile(source):
        yield content
        return
    with zipfile.ZipFile(source) as bundle:
        items = bundle.infolist()
        if len(items) > 256 or sum(i.file_size for i in items) > 16 * 1024 * 1024:
            raise ValueError("Too many or oversized presets. Export a smaller bundle.")
        for item in items:
            if item.filename.lower().endswith(".json") and item.file_size <= 512 * 1024:
                if item.flag_bits & 1 or item.compress_type not in (
                    zipfile.ZIP_STORED,
                    zipfile.ZIP_DEFLATED,
                ):
                    raise ValueError("Use a standard, unencrypted ZIP file.")
                yield bundle.read(item)


def save_profile(profile_dir: Path, content: bytes) -> list[dict]:
    """Import JSON or an Orca bundle. Save only validated values, with content IDs."""
    try:
        profiles = [
            _filter_profile(json.loads(data.decode("utf-8-sig"))) for data in _documents(content)
        ]
    except (
        zipfile.BadZipFile,
        UnicodeError,
        RecursionError,
        json.JSONDecodeError,
        zlib.error,
        EOFError,
    ) as exc:
        raise ValueError("Choose an OrcaSlicer preset JSON or ZIP bundle.") from exc
    rows = {}
    profile_dir.mkdir(parents=True, exist_ok=True)
    for preset in filter(None, profiles):
        payload = json.dumps(preset, sort_keys=True).encode()
        key = hashlib.sha256(payload).hexdigest()[:24]
        with tempfile.NamedTemporaryFile(dir=profile_dir, delete=False) as tmp:
            tmp.write(payload)
        os.replace(tmp.name, profile_dir / f"{key}.json")
        rows[key] = _public_profile(key, preset)
    if not rows:
        raise ValueError("No supported K1 preset fields found. Export a tuned Orca user preset.")
    return list(rows.values())


def delete_profile(profile_dir: Path, key: str) -> None:
    _verify_id(key)
    (profile_dir / f"{key}.json").unlink(missing_ok=True)


def _settings(machine, options, profile_dir, custom=None, *, markers=False):
    printer = next((m for m in machines() if m["id"] == machine), None)
    if not printer:
        raise ValueError("Select a supported SimpleAF machine.")
    overrides, controls = {}, {}
    for key in _PROFILE_KEYS:
        kind = key.removesuffix("_profile")
        if not options.get(key):
            overrides[kind] = {}
            continue
        preset = _read_profile(profile_dir, options[key])
        if preset["type"] != kind:
            raise ValueError(f"Select a {kind} preset.")
        overrides[kind] = preset["values"]
        controls.update(preset["defaults"])
    opt = validate_options({**controls, **options})
    if "filament" in controls and controls["filament"] != opt["filament"]:
        raise ValueError("Material does not match the selected filament preset.")
    if "nozzle" in controls and controls["nozzle"] != opt["nozzle"]:
        raise ValueError("Nozzle size does not match the selected machine preset.")
    nozzle = opt["nozzle"]
    w, d = printer["width"], printer["depth"]
    start, end = print_code.templates(custom, markers=markers)
    machine_cfg = {
        "printer_model": printer["name"],
        "printer_variant": str(nozzle),
        "printer_structure": "corexy",
        "printable_height": printer["height"],
        "printable_area": ["0x0", f"{w}x0", f"{w}x{d}", f"0x{d}"],
        "machine_start_gcode": start,
        "machine_end_gcode": end,
        "layer_change_gcode": "SET_PRINT_STATS_INFO CURRENT_LAYER={layer_num + 1}",
        "gcode_flavor": "klipper",
        "exclude_object": 1,
        "gcode_label_objects": 1,
        "use_relative_e_distances": 1,
        "disable_m73": 1,
        "emit_machine_limits_to_gcode": 0,
        "nozzle_diameter": [nozzle],
        "min_layer_height": [round(0.2 * nozzle, 2)],
        "max_layer_height": [round(0.7 * nozzle, 2)],
        "machine_max_speed_x": [500, 500],
        "machine_max_speed_y": [500, 500],
        "machine_max_acceleration_x": [12000, 12000],
        "machine_max_acceleration_y": [12000, 12000],
        "machine_max_acceleration_extruding": [10000, 10000],
        "machine_max_acceleration_travel": [12000, 12000],
        "retraction_length": [0.45 if opt["filament"] == "TPU" else 0.6],
        "retraction_speed": [35],
        "deretraction_speed": [35],
        "z_hop": [0.3],
        "retract_lift_below": [printer["height"] - 2],
        **{k: [v] for k, v in overrides["machine"].items()},
    }
    mat = _MATERIALS[opt["filament"]]
    fil = {
        "filament_type": opt["filament"],
        "filament_diameter": 1.75,
        "filament_density": mat["density"],
        "filament_cost": mat["price"],
        "nozzle_temperature": mat["hotend"],
        "nozzle_temperature_initial_layer": mat["first"],
        "nozzle_temperature_range_low": 180,
        "nozzle_temperature_range_high": 285,
        "filament_max_volumetric_speed": mat["max_flow"],
        "filament_flow_ratio": 1,
        "fan_min_speed": mat["fan_min"],
        "fan_max_speed": mat["fan"],
        "overhang_fan_speed": mat["fan"],
        "close_fan_the_first_x_layers": 2,
        "slow_down_layer_time": 8,
        "slow_down_min_speed": 10,
    }
    for plate in ("hot_plate", "textured_plate"):
        fil[plate + "_temp"] = mat["bed"]
        fil[plate + "_temp_initial_layer"] = mat["bed_first"]
    fil.update(overrides["filament"])
    for key, field in (
        ("temp", "nozzle_temperature"),
        ("bed_temp", "hot_plate_temp"),
        ("bed_temp", "textured_plate_temp"),
    ):
        if opt[key]:
            fil[field] = fil[field + "_initial_layer"] = opt[key]
    if opt["max_flow"]:
        fil["filament_max_volumetric_speed"] = opt["max_flow"]
    if opt["flow"]:
        fil["filament_flow_ratio"] = opt["flow"] / 100
    if opt["price"]:
        fil["filament_cost"] = opt["price"]
    if fil["fan_min_speed"] > fil["fan_max_speed"]:
        raise ValueError("The selected filament preset has incompatible minimum and maximum fan speeds.")
    if fil.get("enable_pressure_advance") and "pressure_advance" not in fil:
        raise ValueError("Export a preset with a measured pressure advance value, or disable it.")
    support, brim = opt["supports"], opt["brim"]
    process = {
        "curr_bed_type": opt["bed_type"],
        "layer_height": opt["layer"],
        "initial_layer_print_height": round(nozzle * 0.5, 2),
        "line_width": round(nozzle * 1.1, 2),
        "sparse_infill_density": f"{opt['infill']}%",
        "sparse_infill_pattern": opt["pattern"] if opt["infill"] < 100 else "rectilinear",
        "wall_loops": opt["walls"],
        "top_shell_layers": opt["top"],
        "bottom_shell_layers": opt["bottom"],
        "wall_generator": opt["wall_generator"],
        "seam_position": opt["seam"],
        "brim_type": {"off": "no_brim", "auto": "auto_brim", "outer": "outer_only"}[brim],
        "brim_width": 0 if brim == "off" else opt["brim_width"],
        "brim_object_gap": 0.1,
        "skirt_loops": opt["skirt"],
        "enable_support": int(support != "off"),
        "support_type": "tree(auto)" if support.startswith("tree") else "normal(auto)",
        "support_on_build_plate_only": int(support.endswith("-bed")),
        "support_threshold_angle": opt["angle"],
        "support_top_z_distance": max(0.15, opt["layer"]),
        "support_bottom_z_distance": max(0.15, opt["layer"]),
        "raft_layers": opt["raft"],
        "elefant_foot_compensation": opt["compensation"],
        "ironing_type": {"off": "no ironing", "top": "top", "topmost": "topmost"}[opt["ironing"]],
        "enable_arc_fitting": "disabled",
        "accel_to_decel_enable": 0,
        "outer_wall_speed": [90],
        "inner_wall_speed": [150],
        "initial_layer_speed": [30],
        "initial_layer_infill_speed": [45],
        "top_surface_speed": [65],
        "sparse_infill_speed": [160],
        "internal_solid_infill_speed": [125],
        "travel_speed": [300],
        "default_acceleration": [4000],
        "initial_layer_acceleration": [750],
        "inner_wall_acceleration": [4000],
        "outer_wall_acceleration": [2000],
        "top_surface_acceleration": [2000],
        "travel_acceleration": [6000],
    }
    for key, val in overrides["process"].items():
        process[key] = [val] if key.endswith(("_speed", "_acceleration")) else val
    if opt["speed"]:
        process["inner_wall_speed"] = [opt["speed"]]

    def encode(value):
        if isinstance(value, list):
            return [encode(v) for v in value]
        return f"{value:g}" if isinstance(value, float) else str(value)

    profiles = {}
    for kind, settings in [
        ("machine", machine_cfg),
        ("process", process),
        ("filament", {k: [v] for k, v in fil.items()}),
    ]:
        profiles[kind] = {
            "type": kind,
            "from": "system",
            "name": f"ForgeSlice {kind}",
            "instantiation": "true",
            **{k: encode(v) for k, v in settings.items()},
        }
    return opt, profiles


def binary() -> Path:
    return Path(os.environ.get("ORCA_BIN", "/opt/orca/AppRun")).resolve()


def available() -> bool:
    return binary().is_file() and os.access(binary(), os.X_OK)


def _run(directory: Path, args: list[str], progress: Callable[[int], None]) -> tuple[int, list[str]]:
    # Use a local pipe even if Unraid appdata uses a filesystem without FIFOs.
    with tempfile.TemporaryDirectory(prefix="forge-progress-") as tmp:
        return _run_with_pipe(directory, args, progress, Path(tmp) / "status")


def _run_with_pipe(directory, args, progress, fifo):
    # Keep both FIFO ends open so neither Orca nor the reader blocks while the
    # process starts/exits. A callback can raise to interrupt the job.
    os.mkfifo(fifo, 0o600)
    descriptor = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb", buffering=0) as stream:
        env = {
            "HOME": str(directory),
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "LC_ALL": "C",
            "XDG_CACHE_HOME": str(directory / "cache"),
            "TMPDIR": str(directory),
        }
        with subprocess.Popen(
            [str(binary()), *args, "--pipe", str(fifo), "model.stl"],
            cwd=directory,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
        ) as child:
            start = time.monotonic()
            last = start
            pending = b""
            percent = 5
            warnings = []
            try:
                while True:
                    # Drain the final events even if Orca exited between polls.
                    done = child.poll() is not None
                    chunk = stream.read(65536)
                    if done and not chunk:
                        break
                    now = time.monotonic()
                    if now - start > 640:
                        raise ValueError("Slicing timed out. Simplify the mesh or reduce copies.")
                    pending += chunk or b""
                    lines = pending.split(b"\n")
                    pending = lines.pop()
                    previous = percent
                    for line in lines:
                        with contextlib.suppress(ValueError, KeyError, TypeError, OverflowError):
                            event = json.loads(line)
                            if not isinstance(event, dict):
                                continue
                            warning = event.get("warning")
                            if isinstance(warning, str) and warning.strip():
                                warnings.append(warning)
                            pct = int(event["total_percent"])
                            percent = max(percent, min(95, pct))
                    if done:
                        continue
                    if percent > previous or now - last > 1:
                        progress(percent)
                        last = now
                    time.sleep(0.12)
            finally:
                if child.poll() is None:
                    with contextlib.suppress(ProcessLookupError):
                        child.kill()
            return child.returncode, warnings


def _verify_gcode(path: Path, copies: int, layers: int, hotend: str, bed: str, custom=None):
    # Check the actual emitted commands rather than trusting preset names. A
    # cloned model that spills onto another plate must never be sent partially.
    with path.open("rb") as f:
        head = f.read(2**20)
        f.seek(max(0, path.stat().st_size - 2**20))
        tail = f.read()
    start = f"\nM140 S0\nM104 S0\nSTART_PRINT EXTRUDER_TEMP={hotend} BED_TEMP={bed}\n".encode()
    blocks = print_code.verify_blocks(custom, head, tail, hotend, bed) if custom else None
    total = re.search(rb"^SET_PRINT_STATS_INFO TOTAL_LAYER=(\d+)$", head, re.M)
    if (
        (not blocks and (start not in head or not re.search(rb"^END_PRINT\s*$", tail, re.M)))
        or not total
        or f"; total layer number: {layers}\n".encode() not in head
    ):
        raise ValueError(
            "Could not verify SimpleAF startup, layer count and shutdown. Check the slicer version."
        )
    # Orca can discard a final layer too small for extrusion *after* expanding
    # [total_layer_count]. Match the firmware display to the final header and
    # statistics. Update only that single counter, before indexing or hashing.
    if int(total[1]) != layers:
        corrected = path.with_suffix(".corrected")
        with path.open("rb") as src, corrected.open("wb") as dst:
            dst.write(head[: total.start(1)] + str(layers).encode() + head[total.end(1) :])
            src.seek(len(head))
            shutil.copyfileobj(src, dst)
        os.replace(corrected, path)
    if head.count(b"\nEXCLUDE_OBJECT_DEFINE NAME=") != copies:
        raise ValueError(
            "Requested copies did not fit on a single plate. Reduce the quantity or model size."
        )
    return blocks


def _prepare_plate(work, model, opt, settings):
    shutil.copyfile(model, work / "model.stl")
    for name, profile in settings.items():
        (work / f"{name}.json").write_text(json.dumps(profile))
    args = [
        "--datadir",
        "data",
        "--outputdir",
        ".",
        "--load-settings",
        "machine.json;process.json",
        "--load-filaments",
        "filament.json",
        "--arrange",
        "1",
        "--orient",
        "1" if opt["orientation"] == "auto" else "0",
        "--mtcpp",
        "3000000",
        "--mstpp",
        "600",
    ]
    if opt["orientation"] == "largest-face":
        args.append("--ground-largest-face")
    if opt["copies"] > 1:
        args.extend(["--clone-objects", str(opt["copies"])])
    return args


def export_project(model, output, machine, options, profile_dir, progress, custom=None):
    """Write an editable project with the mobile plate geometry and selected settings."""
    from . import mesh

    if not available():
        raise RuntimeError("OrcaSlicer is unavailable.")
    if model.suffix.lower() != ".stl" or output.suffix.lower() != ".3mf":
        raise ValueError("Expected a prepared STL and a 3MF destination.")
    opt, settings = _settings(machine, options, profile_dir, custom)
    with tempfile.TemporaryDirectory(prefix=".slice-", dir=output.parent) as tmp:
        work = Path(tmp).resolve()
        args = _prepare_plate(work, model, opt, settings)
        progress(10)
        code, _ = _run(work, [*args, "--export-3mf", "project.3mf"], progress)
        project = work / "project.3mf"
        if code or not project.is_file():
            raise ValueError("Orca could not export the project. Check your model and placement.")
        if not 0 < project.stat().st_size <= 80 * 1024**2:
            raise ValueError("3MF exceeds 80 MB. Try fewer copies or a smaller model.")
        progress(87)
        mesh.check_archive_directory(project)
        with zipfile.ZipFile(project) as z:
            if any(
                i.filename.lower().endswith((".gcode", ".bgcode", ".gcode.md5")) for i in z.infolist()
            ):
                raise ValueError("Unexpected toolpaths in an editable project.")
            settings_doc = json.loads(z.read("Metadata/project_settings.config"))
            if (
                settings_doc.get("machine_start_gcode") != settings["machine"]["machine_start_gcode"]
                or settings_doc.get("machine_end_gcode") != settings["machine"]["machine_end_gcode"]
                or settings_doc.get("printer_model") != settings["machine"]["printer_model"]
                or _one(settings_doc.get("filament_type")) != opt["filament"]
            ):
                raise ValueError("Orca did not preserve the requested printer and material settings.")
        meta = mesh.inspect_model(project)
        if len(meta["plates"]) != 1:
            raise ValueError("The project needs more than one plate. Reduce the number of copies.")
        printer = next(m for m in machines() if m["id"] == machine)
        if any(
            v > printer[axis] + 0.01
            for v, axis in zip(meta["dimensions"], ("width", "depth", "height"), strict=True)
        ):
            raise ValueError("The arranged model exceeds the build volume. Reduce the size or copies.")
        with project.open("rb") as fh:
            digest = hashlib.file_digest(fh, "sha256").hexdigest()
        metrics = dict(
            bytes=project.stat().st_size, sha256=digest, dimensions=meta["dimensions"], effective=opt
        )
        os.replace(project, output)
        return metrics


def project_controls(path):
    """Read a bounded subset of print controls from an already inspected 3MF."""
    try:
        with zipfile.ZipFile(path) as z:
            info = z.getinfo("Metadata/project_settings.config")
            if info.file_size > 1024**2:
                return {}
            doc = json.loads(z.read(info))
        if not isinstance(doc, dict):
            return {}
        preset = _filter_profile({**doc, "name": "Project", "type": "process"})
        choices = dict((preset or {}).get("defaults", {}))
        for field, key, mapping in (
            ("brim_type", "brim", {"no_brim": "off", "outer_only": "outer", "auto_brim": "auto"}),
            ("ironing_type", "ironing", {"no ironing": "off", "top": "top", "topmost": "topmost"}),
        ):
            value = _one(doc.get(field))
            if isinstance(value, str) and value in mapping:
                choices[key] = mapping[value]
        mode = _one(doc.get("support_type"))
        enabled = _one(doc.get("enable_support"))
        if enabled == "0":
            choices["supports"] = "off"
        elif enabled == "1" and mode in ("normal(auto)", "tree(auto)"):
            choices["supports"] = mode.split("(")[0] + (
                "-bed" if _one(doc.get("support_on_build_plate_only")) == "1" else ""
            )
        return {k: v for k, v in choices.items() if k not in ("filament", "nozzle")}
    except (
        KeyError,
        ValueError,
        TypeError,
        OSError,
        RuntimeError,
        RecursionError,
        zipfile.BadZipFile,
        zlib.error,
    ):
        return {}


def _warning_text(item):
    # Orca 2.5.4 writes {class, plate_id, text}. The class alone is not a diagnosis.
    if not isinstance(item, dict):
        return item
    for key in ("text", "message", "warning_message"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value
    kind = item.get("class")
    if kind == "config_value_substituted":
        if {"key", "old_value", "new_value"} <= item.keys():
            return (
                f"OrcaSlicer changed {item['key']} from “{item['old_value']}” to “{item['new_value']}”."
            )
        return "OrcaSlicer replaced an invalid setting without reporting the values."
    if isinstance(kind, str) and kind != "slicing_warning_non_critical":
        return kind.replace("_", " ")
    return kind


def _slice_warnings(result: dict, work: Path, reported: list[str]) -> list[str]:
    """Keep each message once across the result, plate record and progress pipe."""
    warnings = result.get("warnings") or []
    if not isinstance(warnings, list):
        warnings = [warnings]
    values = [_warning_text(item) for item in warnings]
    # Older Orca builds may only report the plate's last warning. Validation
    # warnings can arrive exclusively through the pipe.
    for plate in result.get("sliced_plates") or []:
        if isinstance(plate, dict):
            values.append(plate.get("warning_message"))
    values.extend(reported)
    messages = dict.fromkeys(
        value.replace(str(work), "[job]").strip()
        for value in values
        if isinstance(value, str) and value.strip()
    )
    if "slicing_warning_non_critical" in messages:
        del messages["slicing_warning_non_critical"]
        if not messages:
            return ["OrcaSlicer reported a slice warning without details."]
    return list(messages)


def slice_model(
    model: Path,
    output: Path,
    machine: str,
    options: dict,
    profile_dir: Path,
    progress: Callable[[int], None],
    custom=None,
) -> dict:
    """Slice one sanitized STL. Publish a verified result atomically on success."""
    if not available():
        raise RuntimeError("OrcaSlicer is unavailable. Check the Docker image or ORCA_BIN.")
    if model.suffix.lower() != ".stl" or output.suffix.lower() != ".gcode":
        raise ValueError("Expected prepared STL input and G-code output.")
    opt, settings = _settings(machine, options, profile_dir, custom, markers=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".slice-", dir=output.parent) as tmp:
        work = Path(tmp).resolve()
        args = _prepare_plate(work, model, opt, settings)
        args.extend(["--export-statistics", "--slice", "1"])
        progress(5)
        code, reported = _run(work, args, progress)
        result_file = work / "result.json"
        result = json.loads(result_file.read_text()) if result_file.is_file() else {}
        warnings = _slice_warnings(result, work, reported)
        path = work / "plate_1.gcode"
        stats = work / "plate_1.statistics.json"
        if code or result.get("return_code") != 0 or not path.is_file() or not stats.is_file():
            message = str(result.get("error_string", "")).replace(str(work), "[job]").strip()[:280]
            if message.startswith("G-code conflicts detected"):
                message = "Toolpaths overlap. Try fewer copies, a smaller brim or different supports."
            if not message or message == "Success.":
                message = f"No complete plate produced (exit {code}). Check model size and settings."
            details = "\n".join([message, *(w for w in warnings if w not in message)])
            raise ValueError("OrcaSlicer could not slice this plate. " + details)
        summary = json.loads(stats.read_text())["summary"]
        layers = int(summary["layer_count"])
        if layers < 1 or summary["volume"] <= 0:
            raise ValueError("The plate has no printable material.")
        fil = settings["filament"]
        plate = "hot_plate" if opt["bed_type"] == "High Temp Plate" else "textured_plate"
        blocks = _verify_gcode(
            path,
            opt["copies"],
            layers,
            fil["nozzle_temperature_initial_layer"][0],
            fil[plate + "_temp_initial_layer"][0],
            custom,
        )
        if opt["infill"] == 100 and opt["pattern"] != "rectilinear":
            warnings.append("Solid infill uses a rectilinear pattern.")
        progress(98)
        effective = dict(
            filament=opt["filament"],
            nozzle=opt["nozzle"],
            temp=float(fil["nozzle_temperature"][0]),
            first_temp=float(fil["nozzle_temperature_initial_layer"][0]),
            bed_temp=float(fil[plate + "_temp"][0]),
            first_bed_temp=float(fil[plate + "_temp_initial_layer"][0]),
            flow=round(float(fil["filament_flow_ratio"][0]) * 100, 3),
            max_flow=float(fil["filament_max_volumetric_speed"][0]),
            price=float(fil["filament_cost"][0]),
        )
        metrics = dict(
            time_seconds=round(summary["time"]),
            grams=round(summary["weight"], 3),
            layers=layers,
            filament_mm=round(summary["filaments"][0]["length"], 1),
            warnings=warnings,
            effective=effective,
            cost=round(summary["weight"] * effective["price"] / 1000, 4),
        )
        if blocks:
            metrics["print_code"] = blocks
        os.replace(path, output)
        return metrics
