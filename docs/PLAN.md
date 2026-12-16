# ForgeSlice build and acceptance plan

A phone should be enough to find a design, prepare it for a particular SimpleAF printer, inspect the actual toolpath, and follow the print. Keep models, profiles, printer keys and slicing on the owner's server. External catalogs receive only requests for the selected sources. A print always needs an explicit decision at the machine's job review screen.

## 1. Discover and collect

- Give a new installation an original printable collection that works offline. Provide independent searchable sources, attribution, licenses when available, direct model links, file selection, local uploads, favorites and a persistent library. If one site fails, keep other results usable.
- Check file type and resource bounds. Convert geometry from STL and 3MF into a clean mesh without accepting third-party printer instructions. Support plate selection.
- Acceptance test — search, import, reload and reopen a model on a narrow phone. Reject a malformed file and continue working.

## 2. Prepare and slice

- Fit the chosen plate to a touch-operated 3D stage. Show physical dimensions, rotation, scale and bed fit. Keep everyday controls within thumb reach and advanced controls one tap away.
- Run real OrcaSlicer on the server with SimpleAF macros and chosen material, process and printer. Persist jobs across page closes. Keep failed or interrupted work recoverable. Show toolpath layers, material cost, weight and time before sending.
- Acceptance test — slice a known STL and a 3MF with the bundled engine. Check first and last macros, bounds, nonempty paths and estimated use. Reject invalid settings.

## 3. Send and watch

- Keep each machine's address, available camera and API key separate. Offer upload only and a distinct, confirmed start. Check printer identity, file integrity and state. Never auto-start the next slice.
- Include live video with still-image fallback, temperatures, time, layer, progress and deliberate controls. Retain job history and reusable presets.
- Acceptance test — exercise a Moonraker simulator including offline, busy and changed-file responses. At the physical printer match the nozzle and material, inspect the bed and first layer, verify camera orientation and controls.

## 4. Install and verify

- Package a non-root Docker service for an x86-64 Unraid host. Keep persistent data in a single volume. Require sign-in and provide private HTTPS guidance for home-screen installation.
- Release checks cover unit tests, real slicing, simulated printer transfers, layout and interactions at phone and desktop widths. Record untested hardware and provider prerequisites separately. On-site acceptance belongs to the actual firmware, camera, hot end, bed and material combination.
