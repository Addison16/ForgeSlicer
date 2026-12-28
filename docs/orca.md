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

## Slice warnings

**Jobs** shows a warning count on each affected slice. Open the job to read the messages above the layer preview. They appear again when you choose **Upload only** or **Print**. If OrcaSlicer refers to `model.stl`, it means the prepared model for that job.

For a floating cantilever or unsupported region, choose **Edit & re-slice** and review the orientation and [support settings](#infill-and-supports). Re-slice to check the new result. Older jobs that saved only the warning category also need a new slice to recover the details.

## Infill and supports

In **Prepare**, tap the infill percentage beside **Slice plate**. You can also scroll below the material and layer controls.

- Set **Infill density** from 0% to 100% with the slider, a preset or the number field. New plates start at 15%. Choose the pattern directly below. At 0% there is no sparse infill. Wall and shell settings still apply. At 100% Orca uses rectilinear fill. A custom pattern returns when you move back into the 1–99% range.
- Set **Supports** to **Off** to disable automatic supports. Choose **On** for **Normal** or **Tree** supports, then adjust **Build plate only** and the support angle. Raft layers are a separate setting under **Bed & adhesion**.
- A saved setup or an imported project can change these choices. Check them before slicing and inspect the layer preview before printing.

## Edit start and end G-code

1. Open **Settings → Printers** and tap **Start & end G-code** under the intended printer. You can also select a connected printer in **Prepare** and open the same editor below the selector. Offline machine profiles use the built-in defaults.
2. Edit **Before print** and **After print**. Use one command per line. Long lines wrap on a phone. Keep the two first-layer temperature variables on the same line as `START_PRINT`. The editor checks for `M140 S0` and `M104 S0` before this macro and for a single `END_PRINT` in the other section. ForgeSlice adds layer tracking automatically.
3. Tap **Save G-code**. This only saves the templates on the ForgeSlice server. They apply to future slices and 3MF exports for that printer. Choose **Reset** beside either section and save to restore its default. Close without saving to discard edits.
4. Select **Edit & re-slice** for an earlier job. Expand **Custom print G-code** in the new job to inspect the actual commands with temperatures and any adaptive mesh coordinates filled in. Check the downloaded G-code and the macros on your printer before sending it. Keep the printer supervised during the first run.

ForgeSlice accepts plain G-code and calls to your installed macros. Supported template variables are `[nozzle_temperature_initial_layer]`, `[bed_temperature_initial_layer_single]` and the two X/Y components of `{adaptive_bed_mesh_min[0]}` and `{adaptive_bed_mesh_max[0]}` (indices 0 and 1). Check the [SimpleAF slicer guide](https://pellcorp.github.io/creality-wiki/slicer_settings/) and your own probe limits before using adaptive bounds. Each section allows 8 KiB with up to 512 characters per line. Other Orca expressions and reserved slicer markers are rejected. Imported profiles and models cannot set these fields.

The worker captures the printer settings when a job enters the queue and verifies the generated start and end blocks. It cannot check the effect of every command, prove a macro exists or validate your physical setup. Custom jobs can only transfer to the original printer with matching code. After changing the code, re-slice before sending to that printer. Old downloads remain unchanged. Changing the machine type or Moonraker address clears customized code for that connection. All signed-in operators share printer settings. Keep secrets out of G-code and exported projects.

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
