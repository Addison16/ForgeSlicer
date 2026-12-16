"""Rebuild ForgeSlice's original, millimeter-scale sample models.

From the repository root, use Python 3.12 with cadquery 2.7.0, numpy 2.3.5.
Run python tools/samples.py, then see tools/samples_render.py for the images.
The application can use the checked-in STLs without these optional dependencies.
"""

import json
import math
import struct
import sys
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / "samples"


# Circular shells use CCW rings viewed from above. The order of rings follows
# the solid's cross section, from the underside up and over the rim, then in.
def shell(rings):
    triangles = []
    first, last = rings[0], rings[-1]
    for before, after in zip(rings, rings[1:]):
        assert len(before) == len(after)
        for j in range(len(before)):
            i = j - 1
            triangles.extend(((before[i], before[j], after[j]), (before[i], after[j], after[i])))
    for ring, direction in ((first, -1), (last, 1)):
        # Ring centers may be offset in X/Y for a two-part print.
        center = np.mean(ring, axis=0)
        for j in range(len(ring)):
            triangles.append((center, ring[(j - direction) % len(ring)], ring[j]))
    return np.array(triangles)


def circle(n, z, radius, phase=0):
    a = np.arange(n) * math.tau / n + phase
    r = radius(a) if callable(radius) else radius
    return np.stack([r * np.cos(a), r * np.sin(a), np.full(n, z)], axis=1)


def helix():
    """Cachepot. 2.65 mm nominal wall below the beveled rim, 3 mm floor."""
    count = 22
    n = count * 12
    h = 110

    def radius(z):
        t = z / h
        return 38 + 8 * t + 6 * math.sin(math.pi * t) - 1.4 * math.sin(2 * math.pi * t)

    def outside(z, inset=0):
        # Rotating the vertices themselves follows the print's diagonal ridges.
        turn = 1.36 * z / h

        def ribs(a):
            return radius(z) - inset + 2.35 * (1 + np.cos(count * (a - turn)))

        return circle(n, z, ribs, turn)

    heights = np.linspace(0.65, h - 0.65, 40)
    rings = [
        outside(0, 0.35),
        *[outside(z) for z in heights],
        outside(h - 0.2, 0.13),
        outside(h, 0.56),
        circle(n, h, radius(h) - 2.05, 1.36),
        circle(n, h - 0.6, radius(h) - 2.65, 1.36),
    ]
    for z in np.linspace(h - 4, 4, 12):
        rings.append(circle(n, z, radius(z) - 2.65, 1.36))
    rings.append(circle(n, 3, radius(3) - 3.65, 1.36))
    return shell(rings)


def orbit():
    """Slip-on lid and diamond grip body. 0.35 mm radial clearance."""
    # Diamond rows alternate peaks with matching valley centers.
    n = 40
    rings = [circle(n, 0, 30), circle(n, 1, 31), circle(n, 2.2, 31)]
    body = []
    old = rings[-1]
    previous = old
    for row in range(1, 15):
        next_ring = circle(n, 2.2 + 2.2 * row, 31, row * math.pi / n)
        for j in range(n):
            i = (j + 1) % n
            # Each diamond shares valley edges with its four neighbors.
            if row == 1:
                body.append((old[j], old[i], next_ring[j]))
            else:
                middle = old[j].copy()
                corners = [previous[i], old[i], next_ring[j], old[j]]
                middle[:2] = (old[j] + old[i])[:2] / (2 * math.cos(math.pi / n)) * 32.55 / 31.0
                for k, corner in enumerate(corners):
                    body.append((corner, corners[(k + 1) % 4], middle))
        previous, old = old, next_ring
    for j in range(n):
        body.append((previous[j], old[j], old[j - 1]))
    finish = [
        np.roll(old, 7, axis=0),
        circle(n, 34, 31),
        circle(n, 35, 30),
        circle(n, 35, 29.3),
        circle(n, 40.6, 29.3),
        circle(n, 41, 28.9),
        circle(n, 41, 27.6),
        circle(n, 40.6, 27.2),
        circle(n, 3.2, 27.2),
        circle(n, 2.4, 26.4),
    ]
    # Connect the knurl to each end of the shell without internal caps.
    base = shell(rings)
    upper = shell(finish)
    body = np.concatenate([base[:-n], body, upper[: -n * 2], upper[-n:]])
    # A 120-groove rim adds grip to the lift-off lid.
    d = 360

    def grooves(a):
        return 31.8 + 0.55 * np.cos(120 * a)

    rim = [
        circle(d, 0, 30.8),
        circle(d, 0.8, 31.5),
        circle(d, 1.7, grooves),
        circle(d, 8.9, grooves),
        circle(d, 9.6, 31.5),
        circle(d, 9.6, 30.1),
        circle(d, 9.15, 29.65),
        circle(d, 2.8, 29.65),
        circle(d, 2.45, 29.3),
    ]
    lid = shell(rim)
    return np.concatenate([body - [36, 0, 0], lid + [36, 0, 0]])


def triangulate(solid):
    assert solid.val().isValid()
    verts, triangles = solid.val().tessellate(0.025, 0.12)
    return np.array([v.toTuple() for v in verts])[triangles]


def arc():
    """One continuous bent stand. The open edge lies flat on the print bed."""
    import cadquery as cq

    # Front is left, up is positive Y. The upper shelf inclines by 17 degrees.
    profile = (
        cq.Workplane("XY")
        .moveTo(-40, 0)
        .lineTo(30, 0)
        .threePointArc((42, 8), (41, 20))
        .lineTo(10, 93)
        .threePointArc((-2, 100), (-12, 92))
        .lineTo(-31, 29)
        .lineTo(-44, 33)
        .lineTo(-41, 43)
        .threePointArc((-43.5, 47), (-48, 45))
        .lineTo(-52, 32)
        .threePointArc((-51, 29), (-49, 27))
        .lineTo(-30, 21)
        .threePointArc((-26, 21.5), (-24.5, 24))
        .lineTo(-5, 89)
        .threePointArc((-1, 92), (3, 90))
        .lineTo(34, 17)
        .threePointArc((34, 11), (28, 7))
        .lineTo(-40, 7)
        .threePointArc((-43.5, 3.5), (-40, 0))
        .close()
    )
    # Keep 12.5 mm of clear shelf for the device.
    return triangulate(
        profile.extrude(68).edges("|Z").fillet(1.25).faces(">Z or <Z").edges().chamfer(0.75, 0.55)
    )


def comb():
    """Freestanding 5-way cable keeper for desk or nightstand."""
    import cadquery as cq

    model = cq.Workplane("XY").rect(76, 19).extrude(27).edges("|Z").fillet(5.5)
    for x in [-28, -14, 0, 14, 28]:
        model = model.cut(cq.Workplane("XY").center(x, 1.7).circle(3.8).extrude(27))
        model = model.cut(cq.Workplane("XY").center(x, 7).rect(4.8, 12).extrude(27))
    model = model.edges("|Z").fillet(1.6).faces(">Z or <Z").edges().chamfer(0.55, 0.75)
    return triangulate(model)


def loft():
    """Cluster of honeycomb desk cups with a shared base."""
    import cadquery as cq

    # Pointy-topped hexagons. Their apothems exceed center distances/2
    # by a millimeter so all three cells print connected.
    def tube(x, y, h, a, z=0):
        return (
            cq.Workplane("XY", origin=(0, 0, z))
            .center(x, y)
            .polygon(6, 2 * a, circumscribed=True)
            .extrude(h)
            .edges("|Z")
            .fillet(4.0 if not z else 2.0)
        )

    cells = [(0, 29, 94), (-24.25, -13, 56), (24.25, -13, 34)]
    model = None
    for x, y, h in cells:
        cell = tube(x, y, h, 25.25)
        model = cell if model is None else model.union(cell)
    for x, y, h in cells:
        model = model.cut(tube(x, y, h, 22.85, 2.7))
    return triangulate(model)


def axis():
    """20 mm XYZ test block with recessed alignment glyphs."""
    import cadquery as cq

    cube = cq.Workplane("XY").box(20, 20, 20).edges().chamfer(0.55)
    letters = {
        "X": [
            (-6, 6),
            (-3, 6),
            (0, 2),
            (3, 6),
            (6, 6),
            (1.5, 0),
            (6, -6),
            (3, -6),
            (0, -2),
            (-3, -6),
            (-6, -6),
            (-1.5, 0),
        ],
        "Y": [
            (-6, 6),
            (-3, 6),
            (0, 1.5),
            (3, 6),
            (6, 6),
            (1.35, -1),
            (1.35, -6),
            (-1.35, -6),
            (-1.35, -1),
        ],
        "Z": [
            (-5, 6),
            (5, 6),
            (5, 3.8),
            (-2, -3.6),
            (5, -3.6),
            (5, -6),
            (-5, -6),
            (-5, -3.8),
            (2, 3.6),
            (-5, 3.6),
        ],
    }
    for (letter, points), face in zip(letters.items(), (">X", "<Y", ">Z")):
        cube = (
            cube.faces(face)
            .workplane(centerOption="CenterOfBoundBox")
            .polyline(points)
            .close()
            .cutBlind(-0.55)
        )
    return triangulate(cube) + [0, 0, 10]


MODELS = [
    (
        helix,
        "Helix Planter",
        "Home",
        "#ff6624",
        "A spiral cachepot with 22 raised flutes. Use a nursery pot and saucer inside. The base has no drainage hole.",
    ),
    (
        axis,
        "XYZ Test Cube",
        "Calibration",
        "#ffb929",
        "A 20 mm block with recessed axis labels. Print at 100% scale and measure across the flat faces to check dimensional accuracy.",
    ),
    (
        arc,
        "Arc Phone Stand",
        "Desk",
        "#327bf8",
        "A curved desktop stand for phones up to 12.5 mm thick. Print on its side as supplied, then turn the flat foot downward.",
    ),
    (
        orbit,
        "Orbit Box",
        "Storage",
        "#b18aff",
        "A two-piece box with a diamond grip and lift-off lid. Both pieces print together. The slip fit has 0.35 mm radial clearance.",
    ),
    (
        comb,
        "Cable Comb",
        "Desk",
        "#47dabb",
        "A five-slot organizer for cords up to 4.5 mm across. Print on the supplied end face, then turn the slots upward.",
    ),
    (
        loft,
        "Loft Organizer",
        "Storage",
        "#efddc3",
        "Three connected honeycomb cups at different heights for pens, markers and small desk tools. Print upright.",
    ),
]


def write_stl(path, triangles):
    # Re-index after rounding to remove numerical noise from CAD tessellation.
    vertices, indices = np.unique(np.round(triangles.reshape((-1, 3)), 5), axis=0, return_inverse=True)
    faces = indices.reshape((-1, 3))
    edges = Counter(
        (int(a), int(b)) for face in faces for a, b in zip(face, (face[1], face[2], face[0]))
    )
    assert all(v == 1 and edges[b, a] == 1 for (a, b), v in edges.items()), path
    mesh = vertices.astype("<f4")[faces]
    a, b, c = mesh.transpose((1, 0, 2)).astype(float)
    normal = np.cross(b - a, c - a)
    lengths = np.linalg.norm(normal, axis=1)
    assert np.min(lengths) > 1e-7, path
    volume = np.sum(a * normal) / 6
    assert volume > 0 and np.min(mesh[:, :, 2]) == 0, path
    print(
        path.name,
        len(mesh),
        "faces",
        (np.ptp(vertices, axis=0)).round(1),
        "mm,",
        round(volume / 1000, 2),
        "cm³ solid volume",
    )
    rows = np.zeros(len(mesh), dtype=[("n", "<f4", (3,)), ("v", "<f4", (3, 3)), ("attr", "<u2")])
    rows["n"] = normal / lengths[:, None]
    rows["v"] = mesh
    path.write_bytes(struct.pack("<80sI", b"ForgeSlice original | mm", len(mesh)) + rows.tobytes())


if __name__ == "__main__":
    DIRECTORY.mkdir(exist_ok=True)
    index = []
    for make, title, category, color, description in MODELS:
        name = make.__name__
        filename = name + ".stl"
        index.append(
            dict(
                id=name,
                title=title,
                description=description,
                category=category,
                color=color,
                creator="ForgeSlice",
                license="CC0",
                filename=filename,
                image=f"/static/gallery/{name}.webp",
            )
        )
        if len(sys.argv) == 1 or name in sys.argv[1:]:
            write_stl(DIRECTORY / filename, make())
    (DIRECTORY / "index.json").write_text(json.dumps(index, indent=2) + "\n")
