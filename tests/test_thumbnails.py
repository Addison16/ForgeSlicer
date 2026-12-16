"""Offline gallery coverage, including bad uploads and heavy overdraw."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
from PIL import Image

from app import mesh, thumbnails


class Thumbnails(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "upload"
        self.output = Path(folder.name) / "thumb.webp"

    def assert_visible(self):
        with Image.open(self.output) as image:
            self.assertEqual(image.format, "WEBP")
            self.assertEqual(image.size, (384, 384))
            rgb = np.array(image)
        orange = (rgb[:, :, 0] > 120) & (rgb[:, :, 2] < 95)
        self.assertGreater(orange.mean(), 0.03)
        self.assertFalse(orange[:10].any() or orange[-10:].any())
        self.assertFalse(orange[:, :10].any() or orange[:, -10:].any())

    def test_real_binary_stl(self):
        source = Path(__file__).resolve().parents[1] / "samples/helix.stl"
        self.path.write_bytes(source.read_bytes())
        expected = mesh.inspect_model(self.path)
        info = thumbnails.render(self.path, self.output)
        self.assertEqual(info, expected)
        self.assertEqual(self.path.read_bytes(), source.read_bytes())
        self.assert_visible()

    def test_3mf_reads_geometry_not_embedded_art_or_print_data(self):
        with ZipFile(self.path, "w") as z:
            z.writestr("Metadata/thumbnail.png", b"invalid PNG")
            z.writestr(
                "3D/3dmodel.model",
                """<model unit="millimeter">
              <resources><object id="1"><mesh><vertices>
                <vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/>
                <vertex x="0" y="1" z="0"/><vertex x="0" y="0" z="1"/>
              </vertices><triangles>
                <triangle v1="0" v2="1" v3="3"/><triangle v1="0" v2="2" v3="1"/>
                <triangle v1="0" v2="3" v3="2"/><triangle v1="1" v2="2" v3="3"/>
              </triangles></mesh></object></resources>
              <build><item objectid="1" transform="1 0 0 0 1 0 0 0 1 50000 -2 117"/></build>
            </model>""",
            )
        info = thumbnails.render(self.path, self.output)
        self.assertEqual(info["triangles"], 4)
        self.assertEqual(info["dimensions"], [1.0, 1.0, 1.0])
        self.assert_visible()

    def test_depth_and_horizontal_edges(self):
        first = [[2, 2, 1], [2, 8, 1], [8, 8, 1]]
        second = [[8, 8, 2], [8, 2, 2], [2, 2, 2]]
        front = [[2, 2, 3], [2, 8, 3], [8, 8, 3]]
        with np.errstate(all="raise"):
            z = thumbnails._raster(np.array([front, second, first]), 10)
        self.assertTrue((z[2:9, 2:9] > 0).all())
        self.assertEqual(np.count_nonzero(z), 49)
        ids = z & ((1 << thumbnails._FACE_BITS) - 1)
        self.assertEqual(ids[6, 4], 0)
        self.assertEqual(ids[4, 6], 1)

    def test_repeated_large_faces_stay_within_budget(self):
        # Naive expansion at 512 px would visit hundreds of millions of pixels.
        tri = np.array([[[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]], dtype="f")
        repeated = np.repeat(tri, 10000, axis=0)
        preview, side, floor = thumbnails._project(repeated)
        self.assertLess(len(preview), len(repeated))
        self.assertLess(side, thumbnails._SIZE)
        self.assertTrue(np.isfinite(floor))
        self.assertGreater(np.count_nonzero(thumbnails._raster(preview, side)), 500)

    def test_invalid_upload_is_not_rendered(self):
        for data in (
            b"nonsense",
            b"solid a\nfacet normal 0 0 0\n" + b"vertex 0 0 0\n" * 3 + b"endfacet\nendsolid a\n",
        ):
            self.path.write_bytes(data)
            with self.assertRaises(ValueError):
                thumbnails.render(self.path, self.output)
            self.assertFalse(self.output.exists())
