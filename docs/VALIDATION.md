# ForgeSlice 0.1.0 test record

This is a software test record for the initial build. A physical printer, the final Docker image and a real iPhone still need commissioning.

## Completed

| Check | Result |
| --- | --- |
| `python -m unittest discover -s tests -v` | 91 passed with the actual pinned OrcaSlicer 2.5.4 executable, Python 3.12 and Chromium. No skipped tests in this run. |
| `python -m tools.samples_check` | Two additional checks passed. The samples cover all six original models and include alternative machine, material and nozzle choices. |
| Slicer | Verified SimpleAF start and end commands, layer counts, builds on four K1 profiles, STL and selected-plate 3MF import, copies, settings, motion bounds and preview. The original XYZ cube produces 100 layers with the default K1 Max setup. |
| Catalogs | Live Printables search and file lists worked. A download prompted for site verification. GitHub supplied printable K1 models in STL and 3MF and a NASA STL. Wikimedia returned STL files with intermittent search limits. Thingiverse and Manyfold used fixtures. |
| Phone workflow | Simulated mobile Chromium completed sign-in, printer setup, import, slice, layer review, upload, explicit start and live feed via a loopback Moonraker simulator. Pause, resume and cancel worked. Separate tests covered pinch, fit, favorites, reload and widths from 320 to 1420 pixels. |
| Optional integrations | Mock HTTP tests covered Spoolman, Discord and the local Obico ML API. No inventory, account or webhook was changed. |
| Packaging | Compose's default and simulator configurations passed validation. Static checks passed. No Docker daemon was available here. Building the production image runs a real slice inside it as the unprivileged service user. |

The accompanying phone video condenses an actual browser session with a simulated camera and printer. Slicing ran locally with OrcaSlicer. The printed model image and progress in the simulator are synthetic. The simulator never executes G-code.

## Site acceptance

- Build and start the container on Unraid. Verify health, sign-in and storage after restart. Check the simulator before adding a real printer.
- Check the SimpleAF version and expected macros, the camera, material, nozzle, plate type, available build area and any custom start procedure. Match them to your known working setup in Fluidd.
- Open ForgeSlice in Safari, check the private HTTPS address and add it to your Home Screen. Try gestures and review a real slice.
- Use **Upload only** on the actual printer, compare the G-code in Fluidd and verify that it remains idle. For the first physical test, remain at the printer, check the clear bed and confirm the print. Observe homing, probing and first-layer adhesion before relying on remote views.
- Verify optional services one at a time using your own credentials and your actual equipment. If the application cannot confirm a transfer, check the printer before sending another one.
