# ForgeSlice 0.6.13 verification

- Slice the overhang fixture with supports disabled. Check that the cantilever message and support advice survive a reload. Re-slice with supports enabled and check that the old warning clears. Verify multiple warnings, older category-only jobs, safe display of special characters and both transfer confirmations.
- Compare the 3D preview with individual layers from the same G-code. Test the sampling limits, first and last layers, project isolation and unchanged download bytes. Check orbit, pinch, layer clipping, underside and reset with WebGL and the Canvas fallback.
- In phone-sized Chromium and WebKit, expand a finished slice. Check the preview and controls in portrait and landscape, then switch modes, close the preview and check the viewing angle and layer. Simulate a missing overview and verify that single layers still load.

## ForgeSlice 0.6.12 verification

- Fresh Compose and standalone containers must reach the real Orca setup wizard without a certificate prompt. The phone check verifies that the wizard fits the viewport, magnifies the area around Next and returns to the wizard. No installation choices or account credentials are submitted.
- Phone tests cover a main window in the lower-right corner, off-center Preferences, a plug-in message, Login, missing position data, repeated taps, pan, pinch, cancellation, orientation changes and the phone keyboard. API tests check that window titles and IDs stay private and invalid bounds are discarded.
- To verify an account, use **Settings → Printers → Bambu Lab account** on a private connection. Check that the Bambu row is visible on Home, sign in using that row and confirm the expected device in Orca. The automated checks do not authenticate with Bambu Lab.

## ForgeSlice 0.6.10 verification

- The Docker check blocks the desktop WebSocket in a phone-sized WebKit browser and requires the Bambu guide, a live Orca canvas with multiple colors, and release of the single controller on exit. Chromium checks the normal WebSocket path on Compose and standalone installations.
- API tests cover session ownership, origin checks, a private HTTPS proxy, overlapping controllers, update locks, invalid and expired connections, input size, binary output and cleanup. These tests use disposable accounts and never enter Bambu credentials.

## ForgeSlice 0.6.9 verification

- A disposable read-only container starts with no desktop or shared desktop service. A phone-sized browser requests Bambu setup, confirms the file access warning when needed, receives real Orca pixels, then disconnects. The test ages the readiness marker and checks that the desktop refreshes it. The separate Compose desktop is also exercised.
- Mobile tests cover automatic startup, the shared access prompt, retry, switching to local discovery, timeout, busy status and reconnect. API tests cover authentication, origin, update locks, duplicate requests, launch failure, cleanup and stale markers. No real Bambu account or printer is used.

## ForgeSlice 0.6.8 verification

- Settings tests cover a 440 × 956 screen with a 62-point top inset, a 440 × 894 window below the system status bar and a screen without a bottom inset. They measure each tab’s tap area and the space after the last setting. Both browsers also check the tabs before and after a shorter window expands to the full screen height.
- On an iPhone, open the updated app from the Home Screen in portrait. Check that the tabs reach the screen edge and that you can tap **Live** and **Library** after rotating back to portrait. Browser tests simulate the dimensions. They cannot verify how iOS launches an existing Home Screen icon.

## ForgeSlice 0.6.6 verification

- Mobile tests cover the Settings and printer picker shortcuts, an existing network library, first-time setup, Stealth mode, a hidden login panel, offline help, a canceled login, reconnecting and switching guides. A simulated desktop checks key forwarding, temporary keyboard input, portrait and landscape framing and a reduced viewport while typing.
- API tests exercise the desktop snapshot with private machine data, invalid settings, file links, pipes, large files and unexpected window titles. Only recognized setup and dialog labels pass through.
- A live check still requires the operator’s Bambu login and printer. On an updated web and studio pair, follow the [Bambu setup steps](updates.md#bambu-lab), check the correct device in Orca, disconnect, reconnect and confirm the expected account. No print is needed.

## ForgeSlice 0.6.5 verification

- Mobile tests cover the MakerWorld search link, a pasted model, phone file import, separate Bambu setup paths, missing desktops and plug-in review. A mock remote keyboard checks model ID transfer, Linux Preferences, file picker input, switching guides within one connection and mobile layout in both orientations.
- API checks cover authentication, stale or malformed records, file links and pipes, unexpected metadata, fixed download origin, mismatched digests, download size, duplicate copies and the offline case. Tests use a harmless fixture for the download.
- The Compose smoke test checks the studio inventory, a comment-only file in the shared directory, real Orca pixels over noVNC, and changing guides while connected. It does not sign in to an external account, run third-party plug-ins or control a physical printer.

## ForgeSlice 0.6.4 verification

- Mobile layout tests cover all five tabs, Settings and job review in Chromium and WebKit. They measure the navigation edge, page height and scroll position with simulated safe areas, viewport resizing and portrait and landscape dimensions. They also check that the slice and review controls stay above the navigation bar.
- The Jobs test starts with an empty queue. It exercises the first arrival, search, clearing filters, progress updates, inserting and removing a job above the current view and deleting the last job. It verifies the position and keyboard focus of the last visible job.
- The preview test checks the visible model color at the center of the bed before interaction and after changing color. The Live test disconnects a simulated printer while the camera fills the screen and verifies that navigation is reachable.
- These browser tests simulate phone viewports. The installed app on physical iOS hardware and a physical printer remain deployment checks.

## ForgeSlice 0.6.3 verification

- Phone tests compare Prepare and Library navigation with simulated 62 px top and 34 px bottom safe areas. They check short, filtered and scrolling lists, Manyfold, viewport changes and desktop navigation. A physical iPhone is outside this test environment.
- Chromium and WebKit exercise the slider, presets, input limits, pattern changes at 0% and 100%, Tree support settings and the Off switch. The downloaded OrcaSlicer G-code must specify 37% Grid infill, disabled supports and a cleared build-plate-only flag.
- A 14-page Manyfold fixture checks pause, resume, filtering, duplicate removal, reopening, failure recovery and manual updates. The API tests cover sharing a scan, server restarts, automatic refresh of an expired list, an incomplete response and switching accounts. All use isolated test servers.

## ForgeSlice 0.6.2 verification

- Mobile tests cover first-time password setup, confirmation, sign-in from a separate browser context, password changes, session revocation and the generated-key upgrade path.
- HTTP tests cover legacy session compatibility, first-run ownership checks, restarts, console recovery, conflicting updates, credential redaction and Docker-managed passwords. CI checks the saved verifier after restoring a private snapshot and switching to registry images.

## ForgeSlice 0.6.1 verification

- The release checks cover the application version reported by the API, catalog client and mobile About panel. The release workflow checks the version and revision on the actual Docker image.
- The [verification workflow](../.github/workflows/verify.yml) exercises the local simulator, catalog fixtures, browser flows, Orca desktop, slicing and backup restoration. Physical printers and individual Manyfold installations require local verification.

## Development history

The entries below retain the version numbers reported by earlier builds. The v0.6.0 packaging tag preceded the 0.5.1 through 0.5.3 application changes. [Release 0.6.1](releases/v0.6.1.md) includes all three.

## ForgeSlice 0.5.3 verification

- Chromium and WebKit tests exercise the live console at 320, 390 and 844 pixel widths. They check hold and follow, search, alert filtering, markup shown as text, switching printers, camera independence on console failure and reading messages without discarding G-code edits.
- The HTTP tests cover sign-in, printer revisions, unchanged history, bounded output, masking the configured printer key and a fixed read-only Moonraker endpoint. The local printer simulator supplies messages for print activity and controls. No physical printer is used.

## ForgeSlice 0.5.2 verification

- An authenticated test saves printer-specific G-code, slices a cube using OrcaSlicer 2.5.4, checks temperatures and adaptive mesh values, verifies the original templates in an exported 3MF and tests a simulated upload. Changing the code leaves the earlier file intact and blocks transfer to a mismatched printer.
- Mobile tests in Chromium and WebKit cover editing, error handling, reload, cancel, independent resets, reviewing the expanded code, confirmation and re-slicing after a change. The editor fits 320, 390 and 844 pixel viewports.
- Separate checks reject changed Orca output, unsupported expressions, missing SimpleAF macros, stale edits and code supplied through the slice form. These checks do not run commands on physical hardware.

## ForgeSlice 0.5.1 verification

Local Linux checks passed with Chromium and OrcaSlicer 2.5.4 (136 tests and two sample checks). All 14 mobile tests passed in WebKit. Both browsers also passed the expanded Manyfold checks for authenticated covers and Discover search.

- A 42-model fixture spans 14 overlapping pages. The phone tests check partial results after an outage, retry, pause and resume, duplicate removal, search, sort, more results, replacement on rescan and layout at 320, 390 and 844 pixels. Browsing by itself leaves Saved empty.
- A token-protected local HTTP fixture exercises the Manyfold adapter, cover decoding, selecting an STL, importing it into Prepare and slicing the 100-layer cube. Opening the same file again leaves one saved copy.
- Server tests cover guest access, rejecting stale selections after changing servers, OAuth reuse for one connected library and cover size, type and origin checks.

These tests use controlled catalogs and simulated hardware. An actual Manyfold server, physical phone and printer remain deployment checks.

## ForgeSlice 0.5.0 verification

The local Linux run passed 130 checks with Chromium and OrcaSlicer 2.5.4, two sample checks and all 13 phone tests in WebKit.

- The phone test uses a local HTTP fixture implementing Manyfold's model and file responses. It checks a refused anonymous request, connects with a token, saves the address, reloads the page, searches and imports the XYZ cube. The real slicer produced 100 layers. The test also disconnects the catalog. Separate checks cover OAuth read scope, switching hosts without forwarding credentials, restoring Docker defaults and keeping credentials out of the API responses.
- Live listing checks returned 18 Printables features and 18 ForgeSlice selections from GitHub. Phone tests cover small screens, site filters, the file picker, catalog outages, the Nexprint shortcut and the feature switch. Automated checks use fixtures for provider responses, including Thingiverse.
- The Unraid tests cover default studio startup, web-only mode, the previous `--studio` flag and recovery. The [Docker workflow](../.github/workflows/verify.yml) checks the default service list and a real desktop connection.
- Target-specific checks still include an actual Manyfold deployment, a signed-in Thingiverse account, an Unraid host, physical iPhone and printer, and third-party desktop plug-ins.


## ForgeSlice 0.4.0 verification

The local Linux suite passed 120 checks and two additional sample checks with Chromium and OrcaSlicer 2.5.4. All nine phone tests passed in WebKit 26.5. An earlier timeout on the simulated Nexprint frame led to isolating catalog fixtures from the service worker and keeping the search button in place while results arrive. The browser suite checks that retries only contact failed sites and that saved results stay accessible. A separate WebKit test exercised a simulated desktop at 320, 390 and 844 pixels.

- A real Orca export preserved a two-copy PETG plate. The phone test exported and re-imported an editable 3MF, applied selected infill and sliced again. Project jobs reject printer transfers.
- Plug-in tests covered Linux wheel metadata, incompatible targets, changed files and explicit confirmation. The checks do not install third-party code. Diagnostics and pricing tests cover redaction, saved rates, margin limits and zero-margin rounding.
- Disposable host fixtures exercised installation, schedule registration and removal, a failed health check, a busy workshop, a failed backup and restart. The [Docker workflow](../.github/workflows/verify.yml) adds shared folder transfer, a real Orca desktop connection, backup, rollback and recovery into empty volumes.
- Physical iPhone and K1 behavior, real Unraid scheduling, live ELEGOO downloads, signed-in OrcaCloud and individual plug-ins still need validation on the target systems. See the [installation guide](updates.md).

## ForgeSlice 0.3.0 verification

The local 0.3.0 suite passed 108 tests and two sample checks on Linux with Chromium and OrcaSlicer 2.5.4. All five phone tests also passed in WebKit 26.5. A separate WebKit check used a synthetic remote screen at 320, 390 and 844 pixels to verify the controls, zoom and disconnect.

- The phone workflow installed a mobile add-on, confirmed its changes and sliced the sample using the edited settings. The API checks cover authenticated desktop access, exchange file handling, add-on validation, version comparisons, and busy or offline printers.
- Host script tests use a Docker command fixture to exercise a newer version, a changed release, a failed build, a cancelled request, an unhealthy candidate and rollback. No live future release was available for these scenarios.
- The [Docker workflow](../.github/workflows/verify.yml) builds the actual containers, connects a phone-sized browser to the Orca desktop, checks for rendered pixels and exercises image replacement with a disposable local tag of the same build. It does not access a customer's account or printer.
- Still hardware or account dependent are real iPhone gestures, OrcaCloud authentication and subscriptions, individual desktop plug-ins, a live Unraid timer and physical K1 output. Follow the [setup guide](updates.md) and test on the simulator first.

## ForgeSlice 0.2.0 verification

The Nexprint update passed 98 automated tests and two additional sample checks with OrcaSlicer 2.5.4 and Chromium. Four mobile tests also passed in a separate WebKit run.

- An actual public Nexprint search for `K1 Max` verified the search URL and model link pattern. Browser integration tests used an isolated external-page fixture. No live ELEGOO account, download grant or physical iPhone was involved.
- A mobile test selected one STL from a ZIP and generated 100 layers with OrcaSlicer. Tests also covered a 3MF containing pre-sliced instructions, unsupported entries, model source links, the read-only inbox and stale downloads.
- The optional [Nexprint inbox](nexprint.md) configuration passed Compose validation. Check real permissions on your own share. Confirm sign-in and a permitted download in your browser before relying on the integrated catalog.

## Original 0.1.0 test record

The [original GitHub check](https://github.com/Addison16/ForgeSlicer/actions/runs/49775473156) subsequently built and started both Docker services successfully.

### Completed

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
