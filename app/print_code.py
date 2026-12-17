"""Operator-edited SimpleAF machine code. Never populated by a model or preset."""

import re

HOTEND = "[nozzle_temperature_initial_layer]"
BED = "[bed_temperature_initial_layer_single]"
DEFAULT = {
    "before": f"M140 S0\nM104 S0\nSTART_PRINT EXTRUDER_TEMP={HOTEND} BED_TEMP={BED}",
    "after": "END_PRINT",
}
COUNTER = "SET_PRINT_STATS_INFO TOTAL_LAYER=[total_layer_count]"
MESH = re.compile(r"\{adaptive_bed_mesh_(?:min|max)\[[01]\]\}")
LIMIT = 8192


def normalize(before: str, after: str) -> dict | None:
    """Keep the SimpleAF contract while allowing custom lines and macro parameters."""
    result = {}
    for key, value in (("before", before), ("after", after)):
        value = value.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ").strip()
        if not value or len(value.encode("utf-8", errors="replace")) > LIMIT:
            raise ValueError(f"Enter {key}-print G-code up to {LIMIT} bytes.")
        lines = [line.rstrip() for line in value.split("\n")]
        commands = []
        for number, line in enumerate(lines, 1):
            label = f"{key.capitalize()} print, line {number}"
            if len(line) > 512 or not all(ch.isprintable() for ch in line):
                raise ValueError(f"{label} needs plain text up to 512 characters.")
            # Orca also expands expressions inside comments. Permit only known values.
            plain = MESH.sub("", line.replace(HOTEND, "").replace(BED, ""))
            if any(ch in plain for ch in "[]{}"):
                raise ValueError(f"{label} contains an unsupported Orca placeholder.")
            body, _, note = line.partition(";")
            if (
                note.strip()
                .upper()
                .startswith(
                    (
                        "FORGESLICE:",
                        "LAYER",
                        "CHANGE_LAYER",
                        "EXECUTABLE_BLOCK",
                        "HEADER_BLOCK",
                        "CONFIG_BLOCK",
                    )
                )
            ):
                raise ValueError(f"{label} uses a reserved slicer comment.")
            parts = body.split()
            if not parts:
                continue
            name = parts[0].upper()
            if not re.fullmatch(r"[A-Z_][A-Z0-9_]*", name) or name in {
                "EXCLUDE_OBJECT_DEFINE",
                "SET_PRINT_STATS_INFO",
            }:
                raise ValueError(
                    f"{label} needs a G-code command or printer macro. Layer tracking is automatic."
                )
            commands.append([name, *parts[1:]])

        names = [c[0] for c in commands]
        if key == "before":
            if names.count("START_PRINT") != 1 or "END_PRINT" in names:
                raise ValueError("Before print needs one START_PRINT and no END_PRINT.")
            start = names.index("START_PRINT")
            first = [c[:2] for c in commands[:start]]
            if not all([cmd, "S0"] in first for cmd in ("M140", "M104")):
                raise ValueError("Keep M140 S0 and M104 S0 on separate lines before START_PRINT.")
            for param, variable in (("EXTRUDER_TEMP", HOTEND), ("BED_TEMP", BED)):
                values = [
                    s.partition("=")[2]
                    for s in commands[start][1:]
                    if s.partition("=")[0].upper() == param
                ]
                if values != [variable]:
                    raise ValueError(f"Keep {param}={variable} once on the START_PRINT line.")
        elif names.count("END_PRINT") != 1 or "START_PRINT" in names:
            raise ValueError("After print needs one END_PRINT and no START_PRINT.")
        result[key] = "\n".join(lines)
    return None if result == DEFAULT else result


def templates(custom, *, markers=False):
    values = normalize(**custom) if custom else None
    code = values or DEFAULT
    before, after = code["before"], code["after"]
    if values and markers:
        before = f"; ForgeSlice:before\n{before}\n; ForgeSlice:before-end"
        after = f"; ForgeSlice:after\n{after}\n; ForgeSlice:after-end"
    return before + "\n" + COUNTER, after


def verify_blocks(custom, head, tail, hotend, bed):
    """Match the complete emitted blocks against the saved templates and return them for review."""
    actual = {}
    for key, block in (("before", head), ("after", tail)):
        marker = f"\n; ForgeSlice:{key}".encode()
        left, sep, rest = block.partition(marker + b"\n")
        content, end, right = rest.partition(marker + b"-end\n")
        if (
            not sep
            or not end
            or len(content) > LIMIT * 2
            or (key == "before" and b"; EXECUTABLE_BLOCK_START" not in left)
            or (key == "after" and b"; EXECUTABLE_BLOCK_END" not in right)
        ):
            raise ValueError(f"Could not locate the {key}-print G-code in Orca output.")
        text = content.decode("utf-8")
        expected = custom[key].replace(HOTEND, hotend).replace(BED, bed)
        # Only Orca knows the final plate bounds after arranging copies.
        pattern = r"(?>-?\d{1,4}(?:\.\d{1,8})?)".join(map(re.escape, MESH.split(expected)))
        if not re.fullmatch(pattern, text):
            raise ValueError(f"Orca changed the {key}-print G-code. Review your printer settings.")
        actual[key] = text
    return actual
