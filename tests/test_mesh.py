"""Independent STL, 3MF and G-code fixtures. No slicer or printer required."""

import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np

from app.mesh import export_stl, index_gcode, inspect_model, read_layer, read_stack

POINTS = [(0, 0, 0), (1, 0, 0), (0, 2, 0), (0, 0, 3)]
FACES = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]
TETRA = (
    '<object id="1"><mesh><vertices>'
    + "".join(f'<vertex x="{x}" y="{y}" z="{z}"/>' for x, y, z in POINTS)
    + "</vertices><triangles>"
    + "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in FACES)
    + "</triangles></mesh></object>"
)


def model(objects=TETRA, build='<item objectid="1"/>', unit="millimeter"):
    return (
        f'<model unit="{unit}" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
        'xmlns:p="http://schemas.microsoft.com/3dmanufacturing/production/2015/06" requiredextensions="p">'
        f"<resources>{objects}</resources><build>{build}</build></model>"
    )


def plate(number, obj, instance):
    return f"""<plate>
    <metadata key="plater_id" value="{number}"/>
    <metadata key="plater_name" value="Part {number}"/>
    <model_instance><metadata key="object_id" value="{obj}"/>
    <metadata key="instance_id" value="{instance}"/></model_instance>
    </plate>"""


def vertices(path):
    data = path.read_bytes()
    return np.array([r[3:12] for r in struct.iter_unpack("<12fH", data[84:])]).reshape(-1, 3, 3)


class Geometry(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "source"
        self.target = self.path.with_name("result.stl")

    def project(self, root, meta="", **others):
        with ZipFile(self.path, "w", compression=ZIP_DEFLATED) as z:
            z.writestr("3D/3dmodel.model", root)
            if meta:
                z.writestr("Metadata/model_settings.config", f"<config>{meta}</config>")
            for k, v in others.items():
                z.writestr(k, v)

    def binary(self):
        with self.path.open("wb") as f:
            f.write(struct.pack("<80sI", b"solid bogus header", len(FACES)))
            for face in FACES:
                points = [v for i in face for v in POINTS[i]]
                f.write(struct.pack("<12fH", 1, 2, 3, *points, 65535))

    def test_binary_and_rotation(self):
        self.binary()
        self.assertEqual(inspect_model(self.path)["dimensions"], [1, 2, 3])
        # World X → Y → Z rotations, then center and drop to the bed.
        result = export_stl(self.path, self.target, scale=2, rotate=(90, 0, 90), bounds=(100, 80, 25))
        self.assertEqual(result["dimensions"], [6, 2, 4])
        self.assertEqual(inspect_model(self.target)["dimensions"], [6, 2, 4])
        mesh = vertices(self.target)
        np.testing.assert_allclose(mesh.min((0, 1)), [47, 39, 0], atol=1e-6)
        np.testing.assert_allclose(mesh.max((0, 1)), [53, 41, 4], atol=1e-6)
        data = self.target.read_bytes()
        self.assertNotIn(b"bogus", data)
        for row in struct.iter_unpack("<12fH", data[84:]):
            self.assertAlmostEqual(np.linalg.norm(row[:3]), 1, places=6)
            self.assertEqual(row[-1], 0)

    def test_ascii_stl_multiple_solids(self):
        text = ""
        for face in FACES:
            text += "solid tet\nfacet normal 0 0 0\nouter loop\n"
            for i in face:
                text += "vertex %E %E %E\n" % POINTS[i]
            text += "endloop\nendfacet\nendsolid tet\n"
        self.path.write_text(text)
        self.assertEqual(inspect_model(self.path)["triangles"], 4)
        self.path.write_text(text[:-15])
        with self.assertRaises(ValueError):
            inspect_model(self.path)

    def test_reject_invalid_coordinates(self):
        self.binary()
        with self.path.open("r+b") as f:
            f.seek(96)
            f.write(struct.pack("<f", float("nan")))
        with self.assertRaises(ValueError):
            inspect_model(self.path)
        self.path.write_bytes(b"solid fake\nG28\nendsolid\n")
        with self.assertRaises(ValueError):
            inspect_model(self.path)

    def test_bad_orientation_scale_or_bounds(self):
        self.binary()
        for kwargs in (
            {"rotate": (0, float("nan"), 0)},
            {"scale": 0},
            {"bounds": (1, 2, 2.99)},
            {"bounds": (1, 1, 3)},
            {"bounds": (3, 3, 3), "scale": 1.1},
            {"plate": "3"},
        ):
            with self.subTest(**kwargs), self.assertRaises(ValueError):
                export_stl(self.path, self.target, **kwargs)
        self.assertFalse(self.target.exists())

    def test_project_units_and_untrusted_data(self):
        self.project(
            model(unit="inch"),
            **{
                "Metadata/plate_1.gcode": "G28\nM104 S285",
                "Metadata/project_settings.config": '{"layer_height":1000}',
            },
        )
        info = export_stl(self.path, self.target)
        self.assertEqual(info["dimensions"], [25.4, 50.8, 76.2])
        self.assertEqual(info["triangles"], 4)
        self.assertNotIn(b"G28", self.target.read_bytes())

    def test_root_relationship_and_external_component(self):
        obj = (
            '<object id="3"><components>'
            '<component p:path="/3D/Objects/wheel%20one.model" objectid="1"/>'
            '<component p:path="/3D/Objects/wheel%20one.model" objectid="1" '
            'transform="1 0 0 0 1 0 0 0 1 10 0 0"/></components></object>'
        )
        item = '<item objectid="3" transform="0 1 0 -1 0 0 0 0 1 60 80 0"/>'
        with ZipFile(self.path, "w") as z:
            z.writestr(
                "_rels/.rels",
                '<Relationships><Relationship Target="/3D/wheels.model" '
                'Type="https://example.test/3dmodel"/></Relationships>',
            )
            z.writestr("3D/wheels.model", model(obj, item))
            z.writestr("3D/Objects/wheel one.model", model(build=""))
        info = inspect_model(self.path)
        self.assertEqual(info["dimensions"], [2, 11, 3])
        self.assertEqual(info["triangles"], 8)

    def test_mirror_preserves_winding(self):
        self.project(model(build='<item objectid="1" transform="-1 0 0 0 1 0 0 0 1 0 0 0"/>'))
        export_stl(self.path, self.target)
        a, b, c = vertices(self.target).transpose(1, 0, 2)
        volume = np.sum(np.cross(a, b) * c) / 6
        self.assertAlmostEqual(volume, 1)

    def test_select_plate_by_instance(self):
        items = (
            '<item objectid="1"/><item objectid="1" printable="0"/>'
            '<item objectid="1" transform="2 0 0 0 2 0 0 0 2 40 50 1"/>'
        )
        self.project(model(build=items), plate(1, 1, 0) + plate(2, 1, 2))
        info = inspect_model(self.path)
        self.assertEqual(info["triangles"], 8)
        self.assertEqual(
            info["plates"][1], dict(id="2", name="Part 2", triangles=4, dimensions=[2, 4, 6])
        )
        with self.assertRaisesRegex(ValueError, "one plate"):
            export_stl(self.path, self.target, bounds=(100, 100, 100))
        export_stl(self.path, self.target, plate="2", bounds=(10, 10, 10))
        self.assertEqual(inspect_model(self.target)["dimensions"], [2, 4, 6])
        with self.assertRaises(ValueError):
            export_stl(self.path, self.target, plate="99")
        self.project(model(build=items), plate(1, 1, 0))
        with self.assertRaisesRegex(ValueError, "Unassigned"):
            inspect_model(self.path)

    def test_bad_projects(self):
        cycle = '<object id="1"><components><component objectid="1"/></components></object>'
        for source, metadata, extras in [
            (model(objects=""), "", {}),
            (model(cycle), "", {}),
            (model(unit="fathom"), "", {}),
            (model(build=""), "", {}),
            (model().replace('v2="3"', 'v2="5"'), "", {}),
            (model().replace('requiredextensions="p"', 'requiredextensions="x"'), "", {}),
            (model(), '<object id="1"><part subtype="negative_part"/></object>', {}),
            (model(), plate(1, 1, 0) + plate(2, 1, 0), {}),
            ('<!DOCTYPE x [<!ENTITY a "bad">]>' + model(), "", {}),
            (model(), "", {"../bad": b"x"}),
            (model(), "", {"3d/3Dmodel.MODEL": b"x"}),
            (model(), "", {"3D/bomb.model": b" " * 200_000}),
            (
                model().replace('objectid="1"', 'objectid="1" p:path="https://invalid.test/x.model"'),
                "",
                {},
            ),
        ]:
            self.project(source, metadata, **extras)
            with self.subTest(root=source[:50], meta=metadata[:50], entries=list(extras)):
                with self.assertRaises(ValueError):
                    inspect_model(self.path)


class LayerPreview(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.gcode = Path(folder.name) / "slice.gcode"
        self.index = Path(folder.name) / "index"

    def test_orca_and_modal_state(self):
        self.gcode.write_text("""M83
G1 X10 Y10
G1 X14 E.5 ; purge
;LAYER_CHANGE
;Z:0.2
G1 Z.2
G1 E-.8 F1800
G1 X20 Y20
G1 E.8
G1 X25 E.03
G1 X30
;LAYER_CHANGE
; layer num/total_layer_count: 2/2
G1 Z.6
G1 Z.4
G1 Y27 E.3
M82
G92 E0
G1 X31 E.8
G1 X32 E.5
G91
G1 X-2 E.4
G90
G1 X35 E.9
""")
        self.assertEqual(index_gcode(self.gcode, self.index, (300, 300, 300)), 2)
        last = read_layer(self.gcode, self.index, 1)
        self.assertEqual(last["z"], 0.4)
        self.assertEqual(last["segments"], [[30, 20, 30, 27], [30, 27, 31, 27], [32, 27, 30, 27]])
        self.assertFalse(last["simplified"])
        self.assertEqual(read_layer(self.gcode, self.index, 0)["segments"], [[20, 20, 25, 20]])
        stack = np.frombuffer(read_stack(self.gcode, self.index), dtype="<f4")
        np.testing.assert_allclose(stack[:6], [2, 0, 0.2, 1, 0.4, 4])
        np.testing.assert_allclose(stack[6:12], [20, 20, 25, 20, 0, 0.2])
        np.testing.assert_allclose(stack[12:].reshape(-1, 6), [s + [0.2, 0.4] for s in last["segments"]])
        for invalid in (-1, 2):
            with self.assertRaises(ValueError):
                read_layer(self.gcode, self.index, invalid)

    def test_stack_sampling_keeps_layer_numbers_and_full_layer_access(self):
        self.gcode.write_text(
            "M83\n"
            + "".join(f";LAYER_CHANGE\nG1 Z{n / 5}\nG1 X{n} E1\nG1 X{n + 10} E1\n" for n in range(1, 6))
        )
        self.assertEqual(index_gcode(self.gcode, self.index), 5)
        with patch("app.mesh._STACK_LAYERS", 2), patch("app.mesh._STACK_SEGMENTS", 3):
            stack = np.frombuffer(read_stack(self.gcode, self.index), dtype="<f4")
        np.testing.assert_allclose(stack[:12], [5, 1, 0.2, 1, 0.4, 1, 0.6, 1, 0.8, 2, 1, 3])
        self.assertEqual(len(stack), 12 + 3 * 6)
        np.testing.assert_allclose(stack[-2:], [0.8, 1])
        self.assertEqual(read_layer(self.gcode, self.index, 2)["total"], 2)

    def test_clockwise_and_anticlockwise_arcs(self):
        self.gcode.write_text("""M83
; CHANGE_LAYER
G1 X10 Y10 Z0.15
G2 X20 Y10 I5 J0 E1
; CHANGE_LAYER
G1 Z0.3
G3 X10 Y10 I-5 J0 E1
""")
        self.assertEqual(index_gcode(self.gcode, self.index), 2)
        for i in (0, 1):
            segments = read_layer(self.gcode, self.index, i)["segments"]
            self.assertGreater(len(segments), 10)
            self.assertGreater(max(s[3] for s in segments), 14.9)
        with self.assertRaisesRegex(ValueError, "arc"):
            index_gcode(self.gcode, self.index, (21, 14, 30))

    def test_no_layer_comments_and_bounds(self):
        self.gcode.write_text("M83\nG1 X10 Y10 Z0.2\nG1 X20 E1\nG1 Z0.4\nG1 X31 E1\n")
        self.assertEqual(index_gcode(self.gcode, self.index), 2)
        self.assertEqual(read_layer(self.gcode, self.index, 1)["segments"], [[20, 10, 31, 10]])
        with self.assertRaisesRegex(ValueError, "volume"):
            index_gcode(self.gcode, self.index, (30, 30, 30))
        self.gcode.write_text(";LAYER_CHANGE\nG1 X0 Y0\nG1 E.8\n")
        self.assertEqual(index_gcode(self.gcode, self.index), 0)


if __name__ == "__main__":
    unittest.main()
