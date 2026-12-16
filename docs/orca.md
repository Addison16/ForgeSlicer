# Slicing with SimpleAF

The default build runs [OrcaSlicer 2.5.4](https://github.com/OrcaSlicer/OrcaSlicer/releases/tag/v2.5.4) on the server. It uses a clean project for each plate and generates single-material Klipper G-code for the K1 family. No desktop session, FUSE mount, webcam pass-through or GPU is needed.

## First plate

1. Confirm the existing printer works in Fluidd. Check that the installed [SimpleAF start and end macros](https://pellcorp.github.io/creality-wiki/slicer_settings/) match the example below. Keep your current Cartographer or other probe setup on the machine.
2. Select your printer, installed nozzle, filament and plate. Review the [starting material values](../profiles/materials.json) against your spool label and the settings you have already tested.
3. Choose **XYZ Test Cube** from the included models. Start with one copy at 100% scale. Slice it and check the first and last layers, temperatures and placement before upload.
4. Use **Upload only** first. Check the G-code in Fluidd and compare its setup with a known working print. Follow [the printer checklist](printers.md) for the first supervised run.

| SimpleAF machine | Nominal X × Y × Z | Nozzles |
| --- | --- | --- |
| K1 Max | 300 × 300 × 300 mm | 0.4, 0.6, 0.8 mm |
| K1, K1C, K1 SE | 220 × 220 × 250 mm | 0.4, 0.6, 0.8 mm |

A smaller usable area, clips, modifications, a custom macro sequence or limited travel can make a nominally fitting job unsuitable for your machine. Check the preview against your actual bed and hardware. Use a layer height from 20% to 70% of nozzle diameter. The first layer uses half the nozzle diameter.

## What reaches the printer

The default PLA first layer uses the following startup commands. Other material and profile choices change the temperatures.

```gcode
M140 S0
M104 S0
START_PRINT EXTRUDER_TEMP=215 BED_TEMP=60
```

The printer handles homing, mesh generation, purge and probe choices through its installed SimpleAF macros. ForgeSlice leaves optional mesh limits to that configuration. It emits Klipper object definitions, relative extrusion, layer progress updates and a final `END_PRINT`. The firmware must support `EXCLUDE_OBJECT_DEFINE` and `SET_PRINT_STATS_INFO`. Stock Creality firmware and customized macro names require separate integration.

The [geometry importer](geometry.md) supplies a sanitized STL for each selected plate. The worker gives that mesh and three generated JSON presets to OrcaSlicer in a temporary directory. Orca arranges the plate and checks toolpaths. Copies that cannot fit on one plate are rejected. Automatic orientation and resting on the largest face can change placement. Review the sliced layers after either option. A solid infill selection uses rectilinear fill.

Before publishing a result, ForgeSlice checks that the actual SimpleAF commands, first-layer temperatures, header, layer statistics and number of requested copies agree. Orca sometimes drops an unprintably small final layer after expanding its layer-count variable. In that case the worker updates the display counter to match the final layer statistics before indexing and hashing the file. It leaves motion commands alone. The worker also checks extrusion coordinates against the configured build volume.

## Bring over desktop settings

1. In OrcaSlicer, export user presets as JSON or a ZIP preset bundle. In ForgeSlice open **Profiles & saved setups** and tap **Import**.
2. Select each imported preset in the corresponding machine, process or filament field. Check the selected nozzle and material. If your preset inherits these fields without recording them, select them yourself.
3. Open **Filament & speed**. Zero uses the selected profile or material default for temperatures, flow, volumetric limit, inner wall speed and cost. A manual temperature sets both initial and later layers. Save the setup to reuse it.

ForgeSlice reads a bounded set of tuning values from each user preset. These are applied to the built-in K1 settings. Desktop inheritance, printer credentials, custom scripts, output paths and embedded machine G-code stay out of the job. The visible controls take precedence. The import accepts a maximum 10 MiB archive with up to 256 entries and 16 MiB expanded. ZIP entries containing preset JSON can be up to 512 KiB each.

| Preset | Examples of accepted settings |
| --- | --- |
| Machine | Nozzle diameter, retraction, wipe and Z hop |
| Process | Layer height, shell counts, infill, limited speeds and acceleration, support gap, seam and brim width |
| Filament | PLA, PETG, ABS, ASA or TPU, density, flow, temperature, cooling, pressure advance and cost |

Unsupported settings are ignored. A preset that specifies an unsupported material or nozzle is skipped. A preset with no usable tuning is skipped too. Conflicting explicit nozzle or material selections stop slicing. The complete field and range definitions are in [the adapter](../app/orca.py). These profiles are starting points. Compare them with your calibrated values before printing.

Estimated time covers Orca's planned motion and may differ from the printer's actual warmup and calibration time. Cost represents the calculated filament weight multiplied by the configured price per kilogram. It excludes setup waste, electricity and labor.

## Verify the engine

The image build verifies the official Linux amd64 AppImage SHA-256 before extracting it and runs a non-root 100-layer slice of the supplied XYZ cube. The [installer](../docker/install-orca.sh) uses a pinned download and digest. See [updates and rollback](updates.md) to select a newer build. The [upstream release source](https://github.com/OrcaSlicer/OrcaSlicer/tree/v2.5.4) and [CLI reference](https://github.com/OrcaSlicer/OrcaSlicer/wiki/cli_mode) describe the separate OrcaSlicer program.

To run the adapter suite from a checkout with an extracted AppImage, use Python 3.12 on Linux.

```bash
ORCA_BIN=/opt/orca/AppRun python3 -m unittest discover -s tests -p test_orca.py -v
```

The suite skips live engine cases if that binary is missing. A missing engine in the app fails the job. No substitute toolpaths are generated. Jobs have a 600-second slicer time limit and a 640-second process deadline. Reduce copy count or simplify the mesh when a job reaches either limit.
