"""Run with ORCA_BIN pointing to an extracted OrcaSlicer AppRun."""

import io
import json
import struct
import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import orca, print_code, updates


def prism(path, x=10, y=10, z=10):
    faces = ((0, 1, 3, 2), (4, 6, 7, 5), (4, 5, 1, 0), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))
    with path.open("wb") as stl:
        stl.write(b" " * 80 + struct.pack("<I", 12))
        for face in faces:
            for order in ((0, 2, 1), (0, 3, 2)):
                coords = [(face[i] >> bit & 1) * n for i in order for bit, n in enumerate((x, y, z))]
                stl.write(struct.pack("<12fH", 0, 0, 0, *coords, 0))


class Workdir(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.profiles = self.root / "profiles"
        self.model = self.root / "file with & spaces.stl"
        self.output = self.root / "out.gcode"
        self.progress = []
        prism(self.model)

    def render(self, machine="k1max", **options):
        return orca.slice_model(
            self.model, self.output, machine, options, self.profiles, self.progress.append
        )


class Validation(Workdir):
    def test_slice_warning_details(self):
        text = "It seems object model.stl has floating regions.\nPlease enable support generation."

        result = {
            "warnings": [
                {"class": "slicing_warning_non_critical", "plate_id": 1, "text": text},
                {
                    "class": "config_value_substituted",
                    "key": "speed",
                    "old_value": "x",
                    "new_value": "0",
                },
                {"message": "Check the brim."},
                "Check the brim.",
            ],
            "sliced_plates": [{"id": 1, "warning_message": text}],
        }
        reported = [text, f"Check {self.root}/model.stl"]
        self.assertEqual(
            orca._slice_warnings(result, self.root, reported),
            [
                text,
                "OrcaSlicer changed speed from “x” to “0”.",
                "Check the brim.",
                "Check [job]/model.stl",
            ],
        )

    def test_plate_warning_fallback_and_failure(self):
        self.assertEqual(
            orca._slice_warnings({"sliced_plates": [{"warning_message": ""}]}, self.root, []), []
        )
        self.assertEqual(
            orca._slice_warnings(
                {"warnings": [{"class": "slicing_warning_non_critical"}]}, self.root, []
            ),
            ["OrcaSlicer reported a slice warning without details."],
        )
        result = {
            "return_code": 1,
            "error_string": "Slicing failed.",
            "warnings": [{"class": "slicing_warning_non_critical"}],
            "sliced_plates": [{"warning_message": "Empty layers at Z 4.2 mm."}],
        }
        self.assertEqual(orca._slice_warnings(result, self.root, []), ["Empty layers at Z 4.2 mm."])

        def failed(work, args, progress):
            (work / "result.json").write_text(json.dumps(result))
            return 1, []

        with patch.object(orca, "available", return_value=True), patch.object(orca, "_run", failed):
            with self.assertRaisesRegex(ValueError, "Slicing failed.\nEmpty layers at Z 4.2 mm."):
                self.render()
        self.assertFalse(self.output.exists())

    def test_pipe_only_warnings_survive_exit(self):
        writer = """
import json, sys
with open(sys.argv[sys.argv.index('--pipe') + 1], 'w') as stream:
    print(json.dumps(dict(total_percent=40, message='Generating walls')), file=stream)
    print(json.dumps(dict(warning='Check the first layer.')), file=stream)
"""
        with patch.object(orca, "binary", return_value=Path(sys.executable)):
            code, messages = orca._run(self.root, ["-c", writer], self.progress.append)
        self.assertEqual(code, 0)
        self.assertEqual(messages, ["Check the first layer."])

    def test_simpleaf_code_contract(self):
        base = print_code.DEFAULT
        self.assertIsNone(print_code.normalize(**base))
        for before in (
            "",
            "M117 No start",
            base["before"].replace("M140 S0", ";M140 S0"),
            base["before"] + " EXTRUDER_TEMP=250",
            base["before"] + "\nEND_PRINT",
            base["before"].replace(print_code.BED, "60"),
            base["before"] + "\n; LAYER_CHANGE",
            base["before"] + "\n; {unknown()}",
            base["before"] + "\nSTART_PRINT",
            base["before"] + "\nM117 hello\0",
            base["before"] + "\n" + "M117 hi\n" * 1200,
        ):
            with self.subTest(before=before[:64]), self.assertRaises(ValueError):
                print_code.normalize(before, base["after"])
        for after in ("", "; END_PRINT", "END_PRINT\nEND_PRINT", "END_PRINT\n; ForgeSlice:after-end"):
            with self.assertRaises(ValueError):
                print_code.normalize(base["before"], after)
        custom = print_code.normalize(base["before"], "END_PRINT\nM117 Done")
        start, end = print_code.templates(custom, markers=True)
        head = (
            "; EXECUTABLE_BLOCK_START\n"
            + start.replace(print_code.HOTEND, "210").replace(print_code.BED, "60")
            + "\n"
        ).encode()
        tail = ("\n" + end + "\n; EXECUTABLE_BLOCK_END\n").encode()
        for a, b in (
            (head, tail.replace(b"Done", b"Changed")),
            (head.replace(b"210", b"260"), tail),
            (head, tail[:20]),
        ):
            with self.assertRaises(ValueError):
                print_code.verify_blocks(custom, a, b, "210", "60")

    def test_machines(self):
        self.assertEqual(
            {p["id"]: p["width"] for p in orca.machines()}, dict(k1max=300, k1=220, k1c=220, k1se=220)
        )
        self.assertEqual(orca.validate_options({})["layer"], 0.2)
        for nozzle in (0.4, 0.6, 0.8):
            for ratio in (0.2, 0.7):
                orca.validate_options({"nozzle": nozzle, "layer": nozzle * ratio})

    def test_unrecognized_or_unsafe_options(self):
        invalid = [
            dict(post_process="test"),
            dict(copies=False),
            dict(copies=21),
            dict(copies=2.25),
            dict(nozzle="0.4"),
            dict(layer=0.32),
            dict(nozzle=0.8, layer=0.08),
            dict(temp=10),
            dict(temp=300),
            dict(flow=150),
            dict(max_flow=float("nan")),
            dict(infill="40%"),
            dict(machine_profile="../machine.json"),
            dict(pattern="unknown"),
            dict(speed=-1),
            dict(bed_temp=107),
            dict(supports="tree\nM112"),
        ]
        for options in invalid:
            with self.subTest(options=options), self.assertRaises(ValueError):
                orca.validate_options(options)

    def test_partial_preset_and_bounded_import(self):
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w") as z:
            z.writestr(
                "../../outside.json",
                json.dumps(
                    {
                        "name": "K1",
                        "printer_settings_id": "K1",
                        "machine_start_gcode": "unsafe",
                        "post_process": "unsafe",
                        "retraction_length": ["0.72"],
                        "nozzle_diameter": ["0.6"],
                        "printable_height": "999",
                        "retraction_speed": ["500"],
                    }
                ),
            )
            z.writestr(
                "config/print.json",
                json.dumps(
                    {
                        "name": "Quality",
                        "type": "process",
                        "layer_height": "0.24",
                        "top_shell_layers": "5",
                        "sparse_infill_density": "24%",
                        "sparse_infill_pattern": "grid",
                        "inner_wall_speed": ["135"],
                    }
                ),
            )
            z.writestr(
                "filament.json",
                json.dumps(
                    {
                        "name": "Blue",
                        "type": "filament",
                        "filament_type": ["PETG"],
                        "nozzle_temperature_initial_layer": ["247"],
                        "nozzle_temperature": ["243"],
                        "filament_end_gcode": ["unsafe"],
                        "filament_cost": ["19.15"],
                    }
                ),
            )
            z.writestr("bundle_structure.json", "{}")
        records = orca.save_profile(self.profiles, raw.getvalue())
        self.assertEqual(len(records), 3)
        self.assertEqual(len(orca.list_profiles(self.profiles)), 3)
        refs = {p["type"] + "_profile": p["id"] for p in records}
        opts, cfg = orca._settings("k1max", refs, self.profiles)
        self.assertEqual(
            (opts["layer"], opts["top"], opts["pattern"], opts["infill"]), (0.24, 5, "grid", 24)
        )
        self.assertEqual(cfg["machine"]["nozzle_diameter"], ["0.6"])
        self.assertEqual(cfg["machine"]["retraction_length"], ["0.72"])
        self.assertEqual(cfg["machine"]["retraction_speed"], ["35"])
        self.assertEqual(cfg["process"]["inner_wall_speed"], ["135"])
        self.assertEqual(cfg["filament"]["filament_type"], ["PETG"])
        self.assertEqual(cfg["filament"]["nozzle_temperature"], ["243"])
        self.assertNotIn("unsafe", json.dumps(cfg))
        self.assertFalse((self.root / "outside.json").exists())
        _, cfg = orca._settings("k1max", {**refs, "temp": 235}, self.profiles)
        self.assertEqual(cfg["filament"]["nozzle_temperature_initial_layer"], ["235"])
        with self.assertRaises(ValueError):
            orca._settings("k1max", {**refs, "filament": "PLA"}, self.profiles)
        with self.assertRaises(ValueError):
            orca._settings("k1max", {**refs, "nozzle": 0.4}, self.profiles)
        orca.delete_profile(self.profiles, refs["machine_profile"])
        self.assertEqual(len(orca.list_profiles(self.profiles)), 2)
        with self.assertRaises(ValueError):
            orca._settings("k1max", refs, self.profiles)

    def test_reject_invalid_preset(self):
        for raw in (
            b"not json",
            b"{}",
            b'{"type":"machine","name":"X","post_process":"x"}',
            b'{"type":"machine","name":"X","nozzle_diameter":["0.2"],"retraction_length":["1"]}',
            b'{"type":"filament","name":"Y","filament_type":["PC"],"filament_cost":["52"]}',
        ):
            with self.assertRaises(ValueError):
                orca.save_profile(self.profiles, raw)
        with self.assertRaises(ValueError):
            orca.delete_profile(self.profiles, "../secret")

    def test_modified_preset_fails_closed(self):
        [preset] = orca.save_profile(self.profiles, b'{"name":"X","type":"process","wall_loops":"4"}')
        (self.profiles / (preset["id"] + ".json")).write_bytes(b"{}")
        with self.assertRaises(ValueError):
            orca._settings("k1max", {"process_profile": preset["id"]}, self.profiles)

    def test_no_fake_slice_on_missing_executable(self):
        with patch.dict("os.environ", ORCA_BIN=str(self.root / "missing")):
            with self.assertRaisesRegex(RuntimeError, "OrcaSlicer"):
                self.render()
        self.assertFalse(self.output.exists())

    def test_no_output_when_cancelled(self):
        def cancel(_):
            raise RuntimeError("Cancelled")

        with patch.object(orca, "available", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "Cancelled"):
                orca.slice_model(self.model, self.output, "k1max", {}, self.profiles, cancel)
        self.assertEqual(list(self.root.glob(".slice-*")), [])
        self.assertFalse(self.output.exists())


@unittest.skipUnless(orca.available(), "Set ORCA_BIN or run inside the ForgeSlice image")
class RealOrca(Workdir):
    def test_editable_orca_project(self):
        source = self.root / "model.stl"
        prism(source, 12, 14, 16)
        target = self.root / "portable.3mf"
        orca.export_project(
            source,
            target,
            "k1max",
            {"walls": 5, "filament": "PETG", "copies": 2, "infill": 22},
            self.profiles,
            lambda p: None,
        )
        self.assertEqual(orca.project_controls(target)["walls"], 5)
        with zipfile.ZipFile(target) as z:
            self.assertFalse(any(name.lower().endswith(".gcode") for name in z.namelist()))
            config = json.loads(z.read("Metadata/project_settings.config"))
            self.assertEqual(config["printer_model"], "Creality K1 Max")
            self.assertEqual(config["filament_type"], ["PETG"])
            self.assertEqual(config["sparse_infill_density"], "22%")

    def test_simpleaf_integration(self):
        stats = self.render()
        self.assertTrue(stats["grams"] > 0 and stats["time_seconds"] > 0 and stats["cost"] > 0)
        self.assertEqual(stats["layers"], 50)
        defaults = orca.options_schema()["filament"]["presets"]["PLA"]
        self.assertEqual(stats["effective"], dict(defaults, filament="PLA", nozzle=0.4))
        self.assertEqual(self.progress, sorted(self.progress))
        self.assertEqual(self.progress[-1], 98)
        code = self.output.read_text()
        self.assertIn(f"generated by OrcaSlicer {updates.installed()}", code)
        self.assertIn("M140 S0\nM104 S0\nSTART_PRINT EXTRUDER_TEMP=215 BED_TEMP=60\n", code)
        self.assertIn("SET_PRINT_STATS_INFO TOTAL_LAYER=50", code)
        self.assertEqual(code.count("\nSET_PRINT_STATS_INFO CURRENT_LAYER="), 50)
        self.assertEqual(code.count("\nEXCLUDE_OBJECT_DEFINE "), 1)
        self.assertIn("\nEND_PRINT\n", code)
        self.assertIn("; gcode_flavor = klipper", code)
        self.assertIn("; printable_area = 0x0,300x0,300x300,0x300", code)
        self.assertNotIn("file with & spaces", code)

    def test_all_printer_ids_and_options(self):
        for printer, options in (
            (
                "k1",
                dict(
                    copies=3,
                    nozzle=0.6,
                    layer=0.3,
                    supports="tree-bed",
                    bed_type="High Temp Plate",
                    filament="PETG",
                    ironing="top",
                ),
            ),
            (
                "k1c",
                dict(
                    nozzle=0.8,
                    layer=0.48,
                    infill=100,
                    orientation="largest-face",
                    filament="ABS",
                    ironing="topmost",
                ),
            ),
            (
                "k1se",
                dict(
                    supports="normal-bed",
                    angle=45,
                    brim="outer",
                    pattern="adaptivecubic",
                    filament="ASA",
                    orientation="auto",
                ),
            ),
        ):
            with self.subTest(printer=printer):
                stats = self.render(printer, **options)
                if options.get("infill") == 100:
                    self.assertIn("Solid infill uses a rectilinear pattern.", stats["warnings"])
                code = self.output.read_text()
                self.assertEqual(code.count("\nEXCLUDE_OBJECT_DEFINE "), options.get("copies", 1))
                self.assertIn("; printable_height = 250", code)
                self.assertIn("; filament_type = " + options["filament"], code)
                self.assertIn("; nozzle_diameter = " + str(options.get("nozzle", 0.4)), code)
                if "ironing" in options:
                    self.assertIn("; ironing_type = " + options["ironing"] + "\n", code)
                if "supports" in options:
                    self.assertIn("; enable_support = 1", code)
                    self.assertIn("; support_on_build_plate_only = 1", code)

    def test_profile_control_precedence(self):
        [preset] = orca.save_profile(
            self.profiles,
            json.dumps(
                {
                    "name": "Soft",
                    "type": "filament",
                    "filament_type": ["TPU"],
                    "nozzle_temperature": ["223"],
                    "nozzle_temperature_initial_layer": ["227"],
                    "filament_start_gcode": ["never print this"],
                    "filament_flow_ratio": ["0.982"],
                }
            ).encode(),
        )
        actual = self.render(filament_profile=preset["id"], bed_temp=50, max_flow=3.4)["effective"]
        self.assertEqual(actual["flow"], 98.2)
        self.assertEqual(actual["first_temp"], 227)
        self.assertEqual(actual["bed_temp"], 50)
        code = self.output.read_text()
        self.assertIn("START_PRINT EXTRUDER_TEMP=227 BED_TEMP=50", code)
        self.assertIn("M104 S223", code)
        self.assertIn("; filament_max_volumetric_speed = 3.4", code)
        self.assertIn("; filament_flow_ratio = 0.982", code)
        self.assertNotIn("never print this", code)

    def test_oversized_batch_rejected(self):
        prism(self.model, 200, 200, 1)
        with self.assertRaises(ValueError):
            self.render("k1", copies=2)
        self.assertFalse(self.output.exists())
        self.assertFalse(list(self.root.glob(".slice-*")))
