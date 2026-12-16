"""Optional integration check. Uses the real local slicer, never a printer.

From the repository root in a ForgeSlice Python environment, run
ORCA_BIN=/path/to/extracted/AppRun python -m tools.samples_check
"""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from app import mesh, orca

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    "comb": ("k1se", {"filament": "PETG", "copies": 2, "brim": "outer"}),
    "axis": ("k1c", {"filament": "PLA", "supports": "tree", "layer": 0.16}),
    "orbit": ("k1", {"filament": "PLA", "nozzle": 0.6, "layer": 0.28}),
    "arc": ("k1c", {"filament": "PETG", "nozzle": 0.6, "layer": 0.30, "pattern": "cubic"}),
    "helix": ("k1se", {"filament": "PLA", "nozzle": 0.8, "layer": 0.40}),
    "loft": ("k1", {"filament": "PETG", "layer": 0.26, "pattern": "honeycomb"}),
}


class OriginalModels(unittest.TestCase):
    def test_gallery(self):
        entries = json.loads((ROOT / "samples" / "index.json").read_text())
        self.assertCountEqual([item["id"] for item in entries], CASES.keys())
        for item in entries:
            with self.subTest(model=item["id"]):
                self.assertEqual(item["filename"], item["id"] + ".stl")
                self.assertTrue((ROOT / "samples" / item["filename"]).is_file())
                self.assertEqual(item["image"], f"/static/gallery/{item['id']}.webp")
                self.assertEqual((ROOT / item["image"][1:]).read_bytes()[8:12], b"WEBP")
        self.assertEqual((ROOT / "static/gallery/hero.webp").read_bytes()[8:12], b"WEBP")

    def test_model_pipeline(self):
        self.assertTrue(orca.available(), "Install OrcaSlicer or set ORCA_BIN.")
        machines = {m["id"]: m for m in orca.machines()}
        for name, (printer, options) in CASES.items():
            with self.subTest(model=name, printer=printer), TemporaryDirectory() as tmp:
                folder = Path(tmp)
                prepared = folder / "prepared.stl"
                code = folder / "plate.gcode"
                index = folder / "layers.idx"
                model = ROOT / "samples" / f"{name}.stl"
                bounds = tuple(machines[printer][dim] for dim in ("width", "depth", "height"))
                info = mesh.inspect_model(model)
                output = mesh.export_stl(model, prepared, bounds=bounds)
                self.assertEqual(info["dimensions"], output["dimensions"])
                stats = orca.slice_model(
                    prepared, code, printer, options, ROOT / "profiles", lambda _: None
                )
                count = mesh.index_gcode(code, index, bounds=bounds)
                self.assertGreater(stats["grams"], 0)
                self.assertGreater(stats["time_seconds"], 0)
                self.assertEqual(count, stats["layers"])
                for number in (0, count - 1):
                    self.assertTrue(mesh.read_layer(code, index, number)["segments"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
