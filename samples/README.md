# ForgeSlice starter prints

These six original models work offline. The dimensions below are the bounding box on the print bed at 100% scale. The gallery shows each item in use, including the assembled box. Keep the supplied orientation for slicing.

| Model | X × Y × Z (mm) | Print and use |
|---|---|---|
| [XYZ Test Cube](axis.stl) | 20 × 20 × 20 | A small first job. Leave it at 100%, let it cool and measure between the flat faces, away from the recessed letters and chamfered edges. |
| [Helix Planter](helix.stl) | 108.8 × 108.9 × 110 | Print upright with ordinary walls and infill. This is a solid-bottom cachepot with 22 ribs. Use a nursery pot and saucer to catch water. |
| [Cable Comb](comb.stl) | 76 × 19 × 27 | Stand it on the long edge after printing. The five 4.8 mm slots take cords up to about 4.5 mm across. |
| [Arc Phone Stand](arc.stl) | 95 × 100.1 × 68 | The stand prints on its side. Rest the long foot on the desk, with the small hooked ledge toward you. The ledge fits a device and case up to about 12.5 mm thick. |
| [Orbit Box](orbit.stl) | 136.9 × 65.1 × 41 | Body and lid are separate on the same plate. Turn the lid over and lower it onto the body's neck. The nominal radial clearance is 0.35 mm. |
| [Loft Organizer](loft.stl) | 99 × 99.1 × 94 | Three connected cups print upright in a single piece. |

For a 0.4 mm nozzle, a useful starting point is a 0.20 mm layer height, three walls, 15% infill and supports off. Review the first layer, small details and clearances before printing. The models have been checked digitally. Fits and finish depend on the actual printer and filament.

## Rebuild the models and renders

These are optional developer tools. The app reads the checked-in files directly. Run the following from the repository root in a separate Python 3.12 environment. Blender 4.3.2 provides the offline Cycles renderer.

```sh
python -m pip install cadquery==2.7.0 numpy==2.3.5
python tools/samples.py
blender -b --factory-startup --python-exit-code 1 --python tools/samples_render.py
```

To update only the planter, append `helix` to the Python command and `-- helix hero` to the Blender command. The generator checks paired triangle edges, nonzero face areas, positive signed volumes and bed alignment. The renderer also checks watertightness and self-intersections before producing each image.

The six STL models and their matching WebP renders in [the gallery](../static/gallery/) are released under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/). Models from external sites retain their own licenses.

## Test the real slicer

With the server dependencies installed, run `ORCA_BIN=/path/to/extracted/AppRun python -m tools.samples_check` from the repository root. This checks all six models across K1, K1C and K1 SE presets with different nozzle sizes, materials and settings, compares layer counts and reads the first and final layer previews. It uses a temporary directory and never connects to a printer.
