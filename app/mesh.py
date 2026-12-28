"""Geometry-only import, validated STL export and random-access Orca layer previews.

No uploaded archives or their instructions are passed to OrcaSlicer. We resolve
mesh instances in memory, then write a new binary STL with regenerated normals.
"""

from __future__ import annotations

import json
import math
import posixpath
import re
import struct
import zipfile
import zlib
from array import array
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote
from xml.parsers import expat

import numpy as np

_MIB = 1024 * 1024
_MAX_FILE = 80 * _MIB
_MAX_TRIANGLES = (_MAX_FILE - 84) // 50
_MAX_NODES = 20_000
_STL = np.dtype([("normal", "<f4", 3), ("points", "<f4", (3, 3)), ("attr", "<u2")])
_UNITS = {"micron": 0.001, "millimeter": 1, "centimeter": 10, "inch": 25.4, "foot": 304.8, "meter": 1000}
_PRODUCTION = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
_MODIFIERS = (
    "This project uses modifiers or subtractive parts. Export the finished "
    "solid from your desktop slicer as STL first."
)


class _ModelError(ValueError):
    """An import error that can safely be shown without embedding file content."""


def _binary_or_ascii_stl(path, size):
    with path.open("rb") as f:
        header = f.read(84)
        if len(header) == 84:
            count = int.from_bytes(header[80:], "little")
            if 84 + count * 50 == size:
                return np.fromfile(f, dtype=_STL, count=count)["points"].copy()
        # Binary STL can also have a 'solid' header. Only switch to text once
        # the exact record layout has been ruled out.
        if not header.lstrip().lower().startswith(b"solid") or b"\x00" in header:
            raise _ModelError("Choose an intact binary or ASCII STL, or a 3MF containing meshes.")
        f.seek(0)
        points = array("f")
        solid, facet, n = False, False, 0
        for line in iter(lambda: f.readline(4097), b""):
            if len(line) > 4096:
                raise _ModelError("An STL line is too long.")
            fields = line.strip().split()
            if not fields:
                continue
            name = fields[0].lower()
            if name == b"solid" and not solid:
                solid = True
            elif name == b"endsolid" and not facet and solid:
                solid = False
            elif name == b"facet" and solid and not facet:
                facet, n = True, 0
            elif name == b"vertex" and facet and len(fields) == 4:
                points.extend(map(float, fields[1:]))
                n += 1
            elif name == b"endfacet" and n == 3 and facet:
                facet = False
                if len(points) > 9 * _MAX_TRIANGLES:
                    raise _ModelError("Simplify the STL and try again.")
            elif name not in (b"outer", b"endloop") or not facet:
                raise _ModelError("Malformed ASCII STL. Re-export the model.")
        if solid or facet:
            raise _ModelError("This ASCII STL is incomplete.")
        return np.frombuffer(points, dtype="f").reshape(-1, 3, 3)


def _reject_xml(*_):
    raise _ModelError("3MF XML must not contain a document type or entity declarations.")


def _parse(stream, start, end=None):
    """Bounded streaming XML. No external references, DTDs or entity expansion."""
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = parser.EntityDeclHandler = _reject_xml
    stack = []

    def opened(tag, attrs):
        if len(stack) > 48 or len(attrs) > 128:
            raise _ModelError("The project XML is too complex.")
        tag = tag.rsplit(":", 1)[-1]
        start(tag, attrs, stack)
        stack.append(tag)

    def closed(_):
        tag = stack.pop()
        if end:
            end(tag, stack)

    parser.StartElementHandler = opened
    parser.EndElementHandler = closed
    # Keep a malformed, unclosed tag or oversized attribute from making
    # Expat retain an entire model as one token. Whitespace and text can
    # still stream through without retaining an XML tree.
    consumed = 0
    while chunk := stream.read(64 * 1024):
        consumed += len(chunk)
        parser.Parse(chunk, False)
        if consumed - parser.CurrentByteIndex > _MIB:
            raise _ModelError("An XML tag in the project is too large.")
    parser.Parse(b"", True)


def _part(name, relative_to=""):
    # These paths are keys in a ZIP map only, never local files or URLs.
    path = unquote(name).lower()
    if (
        len(path) > 512
        or ":" in path
        or "\\" in path
        or "\x00" in path
        or ".." in path.split("/")
        or path.startswith("//")
    ):
        raise _ModelError("Unsafe path in 3MF. External and traversal paths aren't supported.")
    return posixpath.normpath(posixpath.join(posixpath.dirname(relative_to), path)).lstrip("/")


def check_archive_directory(path):
    # Bound the actual central directory before zipfile allocates a ZipInfo per
    # record. Some Orca builds emit ZIP64 records even for small projects.
    with path.open("rb") as f:
        start = max(0, path.stat().st_size - 65557 - 76)
        f.seek(start)
        before, _, eocd = f.read().rpartition(b"PK\x05\x06")
        if len(eocd) < 18 or len(eocd) - 18 != struct.unpack_from("<H", eocd, 16)[0]:
            raise _ModelError("Incomplete 3MF archive.")
        count, length = struct.unpack_from("<HI", eocd, 6)
        if before[-20:-16] == b"PK\x06\x07":
            location = struct.unpack_from("<Q", before, len(before) - 12)[0]
            if location != start + len(before) - 76 or before[-76:-72] != b"PK\x06\x06":
                raise _ModelError("Invalid ZIP64 directory in project.")
            count, length = struct.unpack_from("<QQ", before, len(before) - 76 + 32)
        if count > 2048 or length > 512 * 1024:
            raise _ModelError("This archive contains too many files.")


def _entries(archive):
    entries = {}
    total = 0
    if len(archive.infolist()) > 2048:
        raise _ModelError("This archive contains too many files.")
    for member in archive.infolist():
        if member.is_dir():
            continue
        name = _part(member.filename)
        if name in entries or member.flag_bits & 1:
            raise _ModelError("Duplicate or encrypted 3MF archive entries.")
        entries[name] = member
        # Count only members that could be read. Pre-sliced G-code, embedded
        # thumbnails and other project data are never decompressed.
        if name.endswith(".model") or name in (
            "_rels/.rels",
            "metadata/model_settings.config",
            "metadata/slic3r_pe_model.config",
        ):
            total += member.file_size
            if (
                member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or total > 192 * _MIB
                or member.file_size > 300 * member.compress_size
                or (not name.endswith(".model") and member.file_size > 4 * _MIB)
            ):
                raise _ModelError(
                    "3MF data exceeds safe expansion limits or uses unsupported compression."
                )
    return entries


def _root_model(archive, entries):
    targets = []

    def opened(tag, attrs, _):
        if tag == "Relationship" and attrs.get("Type", "").lower().endswith("/3dmodel"):
            if attrs.get("TargetMode", "").lower() == "external":
                raise _ModelError("External 3MF models aren't supported.")
            targets.append(_part(attrs["Target"]))

    if "_rels/.rels" in entries:
        with archive.open(entries["_rels/.rels"]) as stream:
            _parse(stream, opened)
    if not targets:
        targets = (
            ["3d/3dmodel.model"]
            if "3d/3dmodel.model" in entries
            else [n for n in entries if n.endswith(".model")]
        )
    if len(targets) != 1 or targets[0] not in entries or not targets[0].endswith(".model"):
        raise _ModelError("This 3MF needs a single main model. A print-only file won't work.")
    return targets[0]


@dataclass
class _Ref:
    model: str
    oid: int
    matrix: np.ndarray
    printable: bool


@dataclass
class _Plate:
    id: str
    name: str
    items: list[_Ref]


def _reference(attrs, name, unit):
    matrix = np.eye(4)
    if "transform" in attrs:
        values = np.asarray(attrs["transform"].split(None, 12), dtype=float).reshape(4, 3)
        matrix[:, :3] = values
        matrix[3, :3] *= unit
        if not np.isfinite(matrix).all() or abs(np.linalg.det(matrix[:3, :3])) < 1e-15:
            raise _ModelError("Invalid or collapsed component transform.")
    model = next((_part(v, name) for k, v in attrs.items() if k.endswith(":path")), name)
    return _Ref(model, int(attrs["objectid"]), matrix, attrs.get("printable") not in ("0", "false"))


def _read_model(stream, name, counts):
    objects, items = {}, []
    unit = 1
    oid = None
    components = []
    points, faces = array("d"), array("I")

    def opened(tag, a, parents):
        nonlocal unit, oid, points, faces, components
        parent = parents[-1] if parents else ""
        if not parents:
            if tag != "model" or a.get("unit", "millimeter") not in _UNITS:
                raise _ModelError("Unsupported 3MF model or measurement unit.")
            unit = _UNITS[a.get("unit", "millimeter")]
            for prefix in a.get("requiredextensions", "").split():
                if a.get("xmlns:" + prefix) != _PRODUCTION:
                    raise _ModelError(
                        "This project needs an unsupported 3MF extension. Export a mesh STL."
                    )
        elif tag == "object" and parent == "resources":
            if oid is not None or int(a["id"]) in objects:
                raise _ModelError("Duplicate or nested 3MF object.")
            oid = int(a["id"])
            points, faces, components = array("d"), array("I"), []
            if a.get("type", "model") not in ("model", "other"):
                raise _ModelError("Only printable 3MF mesh objects are supported.")
        elif tag == "vertex" and parent == "vertices" and oid is not None:
            counts[0] += 1
            if counts[0] > 2_500_000:
                raise _ModelError("The project contains too many vertices.")
            points.extend((float(a["x"]), float(a["y"]), float(a["z"])))
        elif tag == "triangle" and parent == "triangles" and oid is not None:
            counts[1] += 1
            if counts[1] > _MAX_TRIANGLES:
                raise _ModelError("The project contains too many triangles.")
            faces.extend((int(a["v1"]), int(a["v2"]), int(a["v3"])))
        elif tag == "component" and parent == "components" and oid is not None:
            components.append(_reference(a, name, unit))
        elif tag == "item" and parent == "build":
            items.append(_reference(a, name, unit))
        else:
            return
        if tag in ("object", "item", "component"):
            counts[2] += 1
            if counts[2] > _MAX_NODES:
                raise _ModelError("The project contains too many objects or instances.")

    def closed(tag, parents):
        nonlocal oid
        if tag != "object" or not parents or parents[-1] != "resources":
            return
        if components and not faces and not points:
            objects[oid] = components
        elif faces and points and not components:
            verts = np.frombuffer(points, dtype="d").reshape(-1, 3)
            verts *= unit
            indices = np.frombuffer(faces, dtype="I").reshape(-1, 3)
            if indices.max() >= len(verts) or not np.isfinite(verts).all():
                raise _ModelError("Invalid triangle indices or coordinates in the 3MF.")
            objects[oid] = verts[indices].astype("f")
        else:
            raise _ModelError("Each 3MF object needs a mesh or components.")
        oid = None

    _parse(stream, opened, closed)
    return objects, items


def _plate_map(archive, entries, items):
    plates = []
    info, instance, members = {}, {}, []

    def opened(tag, a, parents):
        nonlocal instance, info, members
        if tag == "plate":
            info, members = {}, []
        elif tag == "model_instance":
            instance = {}
        elif tag == "part" and a.get("subtype", "normal_part") != "normal_part":
            raise _ModelError(_MODIFIERS)
        elif tag == "metadata" and parents:
            key, value = a.get("key"), a.get("value", "")
            if key in ("part_type", "volume_type") and value not in ("0", "ModelPart", "normal_part"):
                raise _ModelError(_MODIFIERS)
            if key == "modifier" and value == "1":
                raise _ModelError(_MODIFIERS)
            if parents[-1] == "model_instance":
                instance[key] = value
            elif parents[-1] == "plate":
                info[key] = value

    def closed(tag, _):
        if tag == "model_instance":
            members.append((int(instance["object_id"]), int(instance.get("instance_id", 0))))
        elif tag == "plate":
            pid = str(int(info.get("plater_id", info.get("index", len(plates) + 1))))
            label = info.get("plater_name", "").strip()[:80] or f"Plate {pid}"
            if len(plates) >= 128 or any(p[0] == pid for p in plates):
                raise _ModelError("Invalid or duplicate project plate ID.")
            plates.append((pid, label, members))

    for meta in ("metadata/model_settings.config", "metadata/slic3r_pe_model.config"):
        if meta in entries:
            with archive.open(entries[meta]) as stream:
                _parse(stream, opened, closed)

    # Instance IDs are zero-based, per object in build order. Include hidden
    # instances in the count so later instances keep their correct plate.
    counts = Counter()
    by_pair = {}
    for ref in items:
        key = ref.oid, counts[ref.oid]
        counts[ref.oid] += 1
        by_pair[key] = ref
    if not plates or (len(plates) == 1 and not plates[0][2]):
        pid, label = plates[0][:2] if plates else ("1", "Plate 1")
        return [_Plate(pid, label, [i for i in items if i.printable])]
    results, seen = [], set()
    for pid, label, keys in plates:
        selected = []
        for key in keys:
            if key in seen or key not in by_pair:
                raise _ModelError(
                    "A plate has an invalid object reference. Export individual plates as STL."
                )
            seen.add(key)
            if by_pair[key].printable:
                selected.append(by_pair[key])
        if selected:
            results.append(_Plate(pid, label, selected))
    if not results or any(item.printable and key not in seen for key, item in by_pair.items()):
        raise _ModelError("Unassigned 3MF objects. Export the desired plate as STL.")
    return results


def _read_3mf(path):
    check_archive_directory(path)
    with zipfile.ZipFile(path) as archive:
        entries = _entries(archive)
        root = _root_model(archive, entries)
        models = {}
        counts = [0, 0, 0]
        for name, member in entries.items():
            if name.endswith(".model"):
                with archive.open(member) as stream:
                    models[name], build = _read_model(stream, name, counts)
                    if name == root:
                        items = build
        plates = _plate_map(archive, entries, items)

    # Matrix convention in the 3MF Core Specification §3.3 is row vectors.
    # Child transforms are therefore *pre*-multiplied into the parent transform.
    nodes = triangles = 0
    active = set()

    def visit(ref, parent, parts):
        nonlocal nodes, triangles
        nodes += 1
        key = (ref.model, ref.oid)
        if key in active or len(active) >= 48 or nodes > _MAX_NODES:
            raise _ModelError("Cyclic or oversized 3MF assembly.")
        matrix = ref.matrix @ parent
        obj = models[ref.model][ref.oid]
        if isinstance(obj, list):
            active.add(key)
            for child in obj:
                visit(child, matrix, parts)
            active.remove(key)
        else:
            triangles += len(obj)
            if triangles > _MAX_TRIANGLES:
                raise _ModelError("Too many triangles after expanding all 3MF copies.")
            if np.linalg.det(matrix[:3, :3]) < 0:
                obj = obj[:, ::-1]
            points = obj.reshape(-1, 3) @ matrix[:3, :3] + matrix[3, :3]
            parts.append(points.reshape(-1, 3, 3).astype("f"))

    result = []
    for plate in plates:
        parts = []
        for item in plate.items:
            visit(item, np.eye(4), parts)
        if parts:
            result.append((plate.id, plate.name, np.concatenate(parts)))
    return result


def _extents(mesh):
    if not len(mesh) or not np.isfinite(mesh).all() or np.abs(mesh).max() > 1e6:
        raise _ModelError("Mesh is empty or contains invalid coordinates.")
    vertices = mesh.reshape(-1, 3)
    lo, hi = vertices.min(axis=0), vertices.max(axis=0)
    return lo, hi


def _dimensions(mesh):
    lo, hi = _extents(mesh)
    return [round(float(d), 4) for d in hi - lo]


def _load(path, plate=""):
    path = Path(path)
    size = path.stat().st_size
    if size > _MAX_FILE or not size:
        raise _ModelError("Upload a nonempty STL or 3MF up to 80 MiB.")
    with path.open("rb") as f:
        is_project = f.read(4) == b"PK\x03\x04"
    try:
        with np.errstate(over="raise", invalid="raise"):
            if is_project:
                parts = _read_3mf(path)
            else:
                parts = [("1", "Plate 1", _binary_or_ascii_stl(path, size))]
    except _ModelError:
        raise
    except (
        ValueError,
        IndexError,
        OverflowError,
        FloatingPointError,
        expat.ExpatError,
        LookupError,
        zipfile.BadZipFile,
        zlib.error,
        NotImplementedError,
        EOFError,
        struct.error,
        np.linalg.LinAlgError,
    ) as exc:
        raise ValueError("Invalid model data. Export a fresh STL or 3MF with printable meshes.") from exc
    if not parts:
        raise ValueError("No printable build objects. Use a model 3MF or STL.")
    selected = [mesh for pid, _, mesh in parts if not plate or pid == str(plate)]
    if not selected:
        raise ValueError("Choose an existing plate.")
    mesh = selected[0] if len(selected) == 1 else np.concatenate(selected)
    return mesh, {
        "format": "3mf" if is_project else "stl",
        "dimensions": _dimensions(mesh),
        "triangles": len(mesh),
        "plates": [
            {"id": pid, "name": label, "dimensions": _dimensions(data), "triangles": len(data)}
            for pid, label, data in parts
        ],
    }


def inspect_model(path: Path) -> dict:
    """Read a model without extracting files. Dimensions are X, Y, Z in mm."""
    return _load(path)[1]


def _rotation(angles):
    x, y, z = np.deg2rad(angles)
    cx, cy, cz = np.cos([x, y, z])
    sx, sy, sz = np.sin([x, y, z])
    return (
        np.array([[1, 0, 0], [0, cx, sx], [0, -sx, cx]])
        @ np.array([[cy, 0, -sy], [0, 1, 0], [sy, 0, cy]])
        @ np.array([[cz, sz, 0], [-sz, cz, 0], [0, 0, 1]])
    )


def _write_stl(mesh, target):
    # Stream in batches, regenerating face normals and zeroing attribute bytes.
    with Path(target).open("wb") as out:
        out.write(struct.pack("<80sI", b"ForgeSlice | millimeters", len(mesh)))
        for start in range(0, len(mesh), 65536):
            block = mesh[start : start + 65536]
            records = np.zeros(len(block), dtype=_STL)
            records["points"] = block
            normals = np.cross(block[:, 1] - block[:, 0], block[:, 2] - block[:, 0])
            lengths = np.linalg.norm(normals, axis=1, keepdims=True)
            np.divide(normals, lengths, out=records["normal"], where=lengths > 0)
            records.tofile(out)


def export_stl(
    path: Path,
    target: Path,
    plate: str = "",
    scale: float = 1.0,
    rotate=(0, 0, 0),
    bounds: tuple | None = None,
) -> dict:
    """Rotate in world X, Y, Z order (degrees), uniformly scale, center and drop.

    Bounds are required for slicing. A boundless preview may include all plates.
    """
    if not math.isfinite(scale) or not 0 < scale <= 1000:
        raise ValueError("Choose a positive scale up to 1000×.")
    if len(rotate) != 3 or not all(math.isfinite(n) for n in rotate):
        raise ValueError("Provide three rotation angles.")
    mesh, info = _load(path, plate)
    if bounds is not None and len(info["plates"]) > 1 and not plate:
        raise ValueError("Choose one plate before slicing.")
    lo, hi = _extents(mesh)
    mesh = ((mesh.reshape(-1, 3) - (lo + hi) * 0.5) @ (_rotation(rotate) * scale)).reshape(-1, 3, 3)
    lo, hi = _extents(mesh)
    dims = hi - lo
    center = np.array([0.0, 0.0, 0.0])
    if bounds is not None:
        box = np.asarray(bounds, dtype=float)
        if box.shape != (3,) or not np.isfinite(box).all() or np.any(box <= 0):
            raise ValueError("Invalid printer build volume.")
        if np.any(dims > box + 1e-5):
            sizes = " × ".join(f"{v:.2f}" for v in dims)
            raise ValueError(f"Part is {sizes} mm. Rotate or scale it to fit the printer.")
        if np.any(dims < 1e-5):
            raise ValueError("This model is flat. Select a solid with thickness.")
        center[:2] = box[:2] * 0.5
    center[2] = dims[2] * 0.5
    mesh += center - (lo + hi) * 0.5
    _write_stl(mesh, target)
    info["dimensions"] = [round(float(d), 4) for d in dims]
    return info


# OrcaSlicer writes compact G1 words, including decimal values without a
# leading zero. E is a separate axis, not the start of scientific notation.
_WORD = re.compile(rb"([XYZEIJ])([+-]?(?:\d+(?:\.\d*)?|\.\d+))")
_LAYER_MARKERS = (b"LAYER_CHANGE", b"CHANGE_LAYER", b"LAYER:", b"LAYER NUM/TOTAL_LAYER_COUNT:")
_MAX_PREVIEW = 50_000


@dataclass(slots=True)
class _Motion:
    x: float = 0
    y: float = 0
    z: float = 0
    e: float = 0
    relative: bool = False
    relative_e: bool = False

    def values(self):
        return [self.x, self.y, self.z, self.e, self.relative, self.relative_e]

    def step(self, line):
        """Apply one command. Return arc deltas or straight-line marker on deposition."""
        if not line.startswith((b"G", b"M")):
            return None
        cmd = line.split(None, 1)[0]
        if cmd in (b"M82", b"M83"):
            self.relative_e = cmd == b"M83"
        elif cmd in (b"G90", b"G91"):
            self.relative = cmd == b"G91"
        elif cmd == b"G92":
            axes = dict(_WORD.findall(line))
            self.x = float(axes.get(b"X", self.x))
            self.y = float(axes.get(b"Y", self.y))
            self.z = float(axes.get(b"Z", self.z))
            self.e = float(axes.get(b"E", self.e))
        elif cmd in (b"G0", b"G1", b"G2", b"G3"):
            x, y, e = self.x, self.y, self.e
            i = j = 0.0
            for axis, value in _WORD.findall(line):
                n = float(value)
                if axis == b"X":
                    self.x = x + n if self.relative else n
                elif axis == b"Y":
                    self.y = y + n if self.relative else n
                elif axis == b"Z":
                    self.z = self.z + n if self.relative else n
                elif axis == b"E":
                    self.e = e + n if self.relative_e or self.relative else n
                elif axis == b"I":
                    i = n
                elif axis == b"J":
                    j = n
            if self.e > e:
                if cmd in (b"G2", b"G3") and (i or j):
                    return (i, j, cmd == b"G2")
                if x != self.x or y != self.y:
                    return ()
        return None


def _draw(x, y, x2, y2, arc):
    if arc:
        i, j, cw = arc
        cx, cy = x + i, y + j
        angle = math.atan2(-j, -i)
        delta = math.atan2(y2 - cy, x2 - cx) - angle
        rotation = -math.tau if cw else math.tau
        sweep = delta % rotation or rotation
        r = math.hypot(i, j)
        count = min(2048, math.ceil(abs(sweep) * max(8.0, r)))
        for n in range(1, count):
            a = angle + sweep * n / count
            nx, ny = round(cx + r * math.cos(a), 4), round(cy + r * math.sin(a), 4)
            yield [x, y, nx, ny]
            x, y = nx, ny
    yield [x, y, x2, y2]


def index_gcode(path: Path, index: Path, bounds: tuple | None = None) -> int:
    """Capture file offsets and modal state for each printable Orca layer.

    The index never stores G-code and has no per-movement memory cost.
    If bounds are supplied, also reject out-of-volume deposition centerlines.
    """
    rows = []
    m = _Motion()
    marked = new_layer = False
    offset = 0
    if bounds is not None:
        w, d, h = (float(n) + 0.001 for n in bounds)
    with Path(path).open("rb") as code:
        for raw in code:
            line_start = offset
            offset += len(raw)
            line = raw.strip()
            if line.startswith(b";"):
                if line[1:].lstrip().upper().startswith(_LAYER_MARKERS):
                    if not marked:
                        rows.clear()  # ignore any prime line before Orca's first layer
                    marked = new_layer = True
                continue
            if not line or line[:1] not in b"GMgm":
                continue
            before = m.values() if new_layer or not marked else None
            x, y = m.x, m.y
            arc = m.step(line.partition(b";")[0].strip().upper())
            if arc is None:
                continue
            if bounds is not None:
                if not (
                    -0.001 <= m.z <= h
                    and -0.001 <= x <= w
                    and -0.001 <= m.x <= w
                    and -0.001 <= y <= d
                    and -0.001 <= m.y <= d
                ):
                    raise ValueError("Sliced toolpaths leave the build volume. Check printer settings.")
                if arc and any(
                    not (-0.001 <= s[2] <= w and -0.001 <= s[3] <= d) for s in _draw(x, y, m.x, m.y, arc)
                ):
                    raise ValueError("Sliced arc leaves the build volume. Check printer settings.")
            if new_layer or not rows or (not marked and abs(m.z - rows[-1][1]) > 0.0001):
                rows.append([line_start, round(m.z, 5), before])
                if len(rows) > 50_000:
                    raise ValueError("Excessive layer count. Check the slicer profile.")
                new_layer = False
    Path(index).write_text(json.dumps(rows, separators=(",", ":"), allow_nan=False), encoding="ascii")
    return len(rows)


def read_layer(path: Path, index: Path, layer: int) -> dict:
    """Read just one layer. Extrusion-only coordinates are in millimeters."""
    rows = json.loads(Path(index).read_text(encoding="ascii"))
    if not 0 <= layer < len(rows):
        raise ValueError("Choose an available layer.")
    with Path(path).open("rb") as code:
        return _layer(code, rows, layer, _MAX_PREVIEW)


def _layer(code, rows, layer, limit):
    offset, z, state = rows[layer]
    end = rows[layer + 1][0] if layer + 1 < len(rows) else math.inf
    m = _Motion(*state)
    segments = []
    step, total = 1, 0
    code.seek(offset)
    for raw in code:
        if offset >= end:
            break
        offset += len(raw)
        x, y = m.x, m.y
        arc = m.step(raw.partition(b";")[0].strip().upper())
        if arc is None:
            continue
        for segment in _draw(x, y, m.x, m.y, arc):
            if total % step == 0:
                segments.append(segment)
                if len(segments) > limit:
                    segments = segments[::2]
                    step *= 2
            total += 1
    return {"z": z, "segments": segments, "simplified": step > 1, "total": total}


# A phone receives one bounded drawing, not hundreds of individual layer requests.
_STACK_SEGMENTS = 150_000
_STACK_BYTES = 7 * _MIB
_STACK_LAYERS = 512


def read_stack(path: Path, index: Path) -> bytes:
    """Read indexed extrusion paths, including jobs saved before 3D review.

    Little-endian float32: layer count, sampled flag, (Z, cumulative segment
    count) per layer, then (x0, y0, x1, y1, bottom Z, top Z) per segment.
    Preserve the original layer numbers and heights even where detail is sampled.
    """
    rows = json.loads(index.read_text(encoding="ascii"))
    count = len(rows)
    if not 1 <= count <= 50_000:
        raise ValueError("No printable layers in this job.")
    stride = max(1, math.ceil(path.stat().st_size / _STACK_BYTES), math.ceil(count / _STACK_LAYERS))
    selected = set(range(0, count, stride)) | {count - 1}
    header = np.empty(2 + 2 * count, dtype="<f4")
    header[:2] = count, len(selected) < count
    data = np.empty((_STACK_SEGMENTS, 6), dtype="<f4")
    used = 0
    with path.open("rb") as code:
        for n, (_, z, _) in enumerate(rows):
            if n in selected:
                limit = min(_MAX_PREVIEW, (_STACK_SEGMENTS - used) // len(selected))
                layer = _layer(code, rows, n, limit)
                selected.remove(n)
                if layer["simplified"]:
                    header[1] = 1
                end = used + len(layer["segments"])
                if end > used:
                    data[used:end, :4] = layer["segments"]
                    data[used:end, 4] = rows[n - 1][1] if n else 0
                    data[used:end, 5] = z
                    used = end
            header[2 + 2 * n : 4 + 2 * n] = z, used
    return header.tobytes() + data[:used].tobytes()
