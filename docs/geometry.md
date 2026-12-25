# Preparing a model

1. Choose an STL or a 3MF **with geometry**. A sliced file that contains only G-code has no mesh to import.
2. Check the dimensions in millimeters. STL carries no units. A 1-inch part that appears as 1 mm needs a scale factor of 25.4, or 2540%.
3. For an Orca or Bambu multi-plate project, pick the plate you want. Repeat with another plate to create a separate job.
4. Orient the model and review its footprint. The preparation step applies rotations around world X, Y and Z in that order, then centers the assembly and drops its lowest point onto the bed. Orca can rearrange copies and change the orientation when requested. If a part exceeds a dimension before automatic placement, rotate or scale it first.
5. Review the sliced toolpaths. Check bed contact, overhangs, supports, placement and scale before starting the printer.

## Inspect the underside

In **Prepare**, tap **Bottom** below the preview or drag upward to orbit under the part. The build plate and its shadow disappear below bed level. Tap **Top** to look down or **Reset view** to return to the starting angle. These controls leave the print orientation and scale unchanged.

In **Jobs**, open a sliced plate, select **Layer 1** and tap **Bottom** to inspect the paths that touch the bed. The view flips front to back, keeping left and right in place. Moving the slider shows the next selected layer from the same side. **Top** restores the bed grid. Changing the view leaves the G-code unchanged.

## What the importer keeps

- Binary and ASCII STL triangles. On export, ForgeSlice regenerates the face normals and clears the STL header and attribute bytes.
- 3MF Core meshes, units, printable build items, transformed components, mirrored instances and packaged Production extension model references. The importer preserves relative positions within a plate. Orca and Bambu plate selection uses the object and instance pairs in the project.
- One flattened, single-material mesh per selected plate. A multi-color project loses colors, texture, painted supports and other slicer overrides. Assemble separate objects in your desktop slicer first if you need custom object-level treatment.

The original file remains available in the library. Only a newly written STL reaches OrcaSlicer. Embedded G-code, printer scripts, remote resources and project presets are never executed. Detected subtractive or modifier parts, unresolved plate assignments and unsupported required extensions stop the import. Export the finished printable solids as STL to resolve these cases.

For saved Orca projects, **Compare settings** is optional. Review and apply only supported process settings such as wall count, infill and supports. [Export an editable 3MF](updates.md#move-a-plate-between-your-phone-and-orca) to carry a mobile plate into Orca desktop.

## Limits and checks

- 80 MiB per file, up to 1,677,719 triangles across the expanded build, 2.5 million stored vertices and 128 plate records.
- Up to 2,048 ZIP entries, a 512 KiB directory and 192 MiB of expanded model and configuration data. Only stored and Deflate geometry and metadata are read. The importer rejects DTDs, traversal paths, external object paths and cyclic assemblies.
- Mesh extents must fit the chosen machine. The indexed path also checks extrusion centerlines against the configured volume. These checks cannot detect physical obstructions, unsupported features, bad adhesion, firmware macro motion or nozzle clearance. Copied parts, supports and brim require additional room.
- Layer previews draw positive extrusion moves. They omit travel, retracts and firmware macros. The index preserves relative and absolute coordinates and handles G92 resets. G2/G3 XY arcs with I and J offsets are approximated. For layers over 50,000 segments the browser receives a sampled drawing. The G-code stays unchanged.

## Developer references

- [3MF Core, matrices and units (§3.3–3.4)](https://github.com/3MFConsortium/spec_core/blob/master/3MF%20Core%20Specification.md)
- [OrcaSlicer project importer and plate fields](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/src/libslic3r/Format/bbs_3mf.cpp)
- [Klipper motion state](https://github.com/Klipper3d/klipper/blob/master/klippy/extras/gcode_move.py)

Run `python -m unittest discover -s tests -p test_mesh.py -v` to verify fixture imports, transformations, plate selection, bounds and preview indexing without a printer.
