# ForgeSlicer

**ForgeSlice** is a self-hosted mobile slicer for Creality K1 Max, K1, K1C and K1 SE printers running SimpleAF. Find a model on your phone, slice it with OrcaSlicer 2.5.4 and review the toolpath before sending it to Moonraker. Follow the print with a camera, temperatures and a live console.

[Release notes](https://github.com/Addison16/ForgeSlicer/releases/latest) · [Docker image](https://github.com/users/Addison16/packages/container/forgeslicer) · [Unraid and Compose setup](docs/registry.md) · [Apache 2.0](LICENSE) · [Container notices](docker/NOTICES.md)

## New in ForgeSlice 0.6.19

**Bambu sign-in on a phone.** Tap a Login field for the keyboard. With a compatible Orca sign-in link, use **Continue in browser** to sign in through Google. Return the local link to ForgeSlice over HTTPS. [Browser sign-in and tap controls](docs/updates.md#bambu-lab)

## Print monitoring

**Watch for spaghetti without an AI account.** In **Settings → AI print monitoring**, choose **Built-in** to check for tangled filament on the ForgeSlice server’s CPU. Choose **ChatGPT** or **Local model** to check for a wider range of print failures. Try **Test photo** and start with **Warn only**. **Pause and warn** requires two different photos showing the same problem. Check **Live** for the result and **Failure alerts** for optional Discord notifications. [Set up monitoring](docs/monitor.md) · [Built-in detector results and limits](docs/detector.md)

## Upload progress

**Follow an upload from your phone.** File transfers show the percentage, bytes and elapsed time. After you confirm **Print**, the panel tracks the printer check, upload, verification, queue check and start confirmation. Close it and tap **View progress** on the same job to reopen it. [Follow a transfer](docs/printers.md#follow-a-transfer)

## Transfer history and bug logs

**Check a file without starting a print.** ForgeSlice verifies large uploads in smaller blocks and can recover from repeated interruptions. In **Jobs → Transfer history**, tap **Check file only** to compare a previous upload with the slice. **Send to** shows the saved route and port. When both connections are saved for the same local IP, check for **LAN IP · port 7125**.

**Settings → Bug logs** shows recent errors, transfer stages and retry details. Copy or save a report without including addresses, credentials, filenames or G-code. [Read the troubleshooting guide](docs/printers.md#bug-logs)

**Check what happened after a lost Moonraker reply.** ForgeSlice rechecks readiness after an interrupted status request. If a print start reply goes missing, it checks which file is active without sending another start. Use **Check Live** or open the job’s **Transfer history** to see where the transfer stopped. [Troubleshoot a transfer](docs/printers.md#when-a-transfer-stops)

## Slice previews and warnings

**Inspect a sliced print in 3D.** Open a finished slice in **Jobs**. Drag to rotate, pinch to zoom and slide two fingers to pan, just like **Prepare**. Expand the preview for more room. Move the layer slider to see inside or choose **Single layer** to inspect one pass.

**Read OrcaSlicer’s warnings.** Affected jobs show a warning count. Open a job to see what Orca found and what it recommends. Review the same messages before uploading or printing. [Slice warnings](docs/orca.md#slice-warnings)

## Bambu setup

**Bambu setup on a phone.** The guide follows the actual Orca window, including the setup wizard, Preferences and the sign-in dialog. Tap to click. In **Pan**, swipe to move the view and pinch to zoom. Use **Fit** to recover the full desktop. [Bambu setup and controls](docs/updates.md#bambu-lab)

## Model previews

**Inspect the underside.** In **Prepare**, tap **Bottom** below the preview or drag upward to look under the model. In **Jobs**, open a sliced plate and choose **Layer 1 → Bottom** to check the first layer from the bed side. [How the preview works](docs/geometry.md#inspect-the-underside)

## Desktop connection

**Bambu Lab account** and **Open desktop** automatically retry through the signed-in web app if the desktop WebSocket fails to open. Keep the screen open during the retry.

On a single-container install, tapping **Bambu Lab account** starts Orca and opens the guide when it’s ready. Existing two-container installs keep using their own desktop. [Startup and privacy](docs/updates.md#desktop-plug-ins)

## Bambu Lab sign-in

**Settings → Printers → Bambu Lab account** opens the Orca desktop. On **Home → Bambu Cloud → Login**, tap a field for the phone keyboard or select **Google**. When Orca offers a compatible link, **Continue in browser** opens sign-in in a new tab. On a phone, finish by pasting the local return address into ForgeSlice over HTTPS. [Setup, browser sign-in and printer selection](docs/updates.md#bambu-lab)

## Desktop plug-ins

**Use your Orca subscriptions from your phone.** Open **Settings → Orca desktop → Activate subscriptions**. Follow the guide beside the live desktop. **Discover → MakerWorld** can send a model number or search to an installed browsing tab. These plug-ins run inside desktop Orca. [Set up plug-ins and printer access](docs/updates.md#desktop-plug-ins)

## Using the library and slicer

**Open Manyfold without waiting for another scan.** ForgeSlice saves the first complete list on your server and refreshes it every six hours. Tap **Library → Manyfold → Rescan** to look for changes sooner.

**Set infill and supports together.** Tap the percentage beside **Slice plate** to adjust [density, pattern and supports](docs/orca.md#infill-and-supports). Choose **Off** or **On** before selecting Normal or Tree supports.

## Signing in

**One password for all your browsers.** If you still use a sign-in key, open **Settings → Set password** on a device that’s already signed in. Choose a passphrase of at least 12 characters. That browser stays signed in, the old key stops working and other browsers can use the new password. [First-time setup and password reset](docs/docker.md#workshop-password)

## Mobile controls

| On your phone | What you can do |
| --- | --- |
| **Library → Manyfold** | [Connect your catalog](docs/sources.md#connecting-your-own-library), browse the [saved list](docs/sources.md#browsing-manyfold), search and sort, then choose the STL or 3MF to import. |
| **Prepare or Jobs → Bottom** | [Look underneath](docs/geometry.md#inspect-the-underside) the model or a sliced layer. Select layer 1 to check the bed-facing details. |
| **Prepare → Start & end G-code** | [Edit the commands](docs/orca.md#edit-start-and-end-g-code) for the selected printer. Inspect the final values and re-slice when the code changes. |
| **Add printer → Bambu Lab printer** | [Find a Bambu printer on your network](docs/bambu.md), enter its access code and follow it on Live. |
| **Live → Console** | [Follow Moonraker messages](docs/printers.md#printer-console) under the camera. Expand to search, filter alerts or hold the scroll position. |
| **Settings → About ForgeSlice** | Check the installed application version and open its release notes or license. |

**Docker for Linux x86-64** · Use `ghcr.io/addison16/forgeslicer:0.6.18` to pin the release, or `ghcr.io/addison16/forgeslicer:latest` for current builds. The [registry guide](docs/registry.md) covers upgrades and automatic updates for both the web app and Orca desktop.

[Printer setup](docs/printers.md) · [Updates and plug-ins](docs/updates.md) · [Nexprint on mobile](docs/nexprint.md) · [Build plan](docs/PLAN.md) · [Test record](docs/VALIDATION.md)

## Updating a source installation

To update an existing Git installation, save any desktop projects, disconnect, back up your data and wait for idle printers and jobs. In the original ForgeSlicer directory run the following once.

```bash
git pull --ff-only && bash tools/unraid.sh install
```

Keep the same `.env` and data volumes. The installer also starts the desktop on upgrades from web-only setups. Use `--web-only` if you prefer to leave it off. The [Unraid update timer](docs/updates.md#unraid-commands) is optional. Unattended Orca updates pause while the desktop is running.

## More workshop tools

- **Discover** shows matching library files first. Each site fills in as it responds, and you can retry just the unavailable catalogs.
- **Prepare → Export editable 3MF** carries the arranged plate, material, copies and SimpleAF settings to desktop Orca. Save the project to your phone or send it to the shared folder. On return, **Compare settings** lets you select which supported print settings to reuse.
- **Jobs** searches by model, material or printer. Filter ready slices and editable projects separately. Open **Plate cost & pricing** to estimate a selling price with waste, machine time, labor, extras and target margin.
- **Settings → Workshop health** shows storage, updates, jobs and printer connectivity. **Orca desktop** links to the Plugin Hub and checks local plug-in files before copying.
- [Unraid commands](docs/updates.md#unraid-commands) handle installation, upgrades, the optional update timer and verified private backups.

## OrcaSlicer and plug-ins

- **Settings → OrcaSlicer** shows the installed engine and checks stable releases. An optional [Unraid timer](docs/updates.md#connect-the-host-timer) enables one-tap Docker updates, idle checks and image rollback.
- **Settings → Mobile add-ons** lets you install and review small tools that change plate settings. Apply one in Prepare.
- **Settings → Orca desktop** opens the Linux desktop from your phone. Manage OrcaCloud and local plug-ins inside Orca and exchange models with the library. Desktop plug-ins stay separate from the mobile slice queue. [Setup and limitations](docs/updates.md#desktop-plug-ins).

## First run on Unraid

For an existing installation, see [upgrading with your current data](docs/updates.md#unraid-commands). For a simulator trial, use an x86-64 host with Docker Compose v2 or newer. Open a terminal in the folder where you keep Docker projects. If you already extracted the ZIP, open the directory containing `compose.yaml` and run just the last command. Replace the example address with the **Unraid server's private LAN address**. Use the printer's own address later when adding a printer.

```bash
git clone https://github.com/Addison16/ForgeSlicer.git
cd ForgeSlicer
bash tools/start-unraid.sh 192.168.1.50
```

This builds the app and an isolated printer simulator. The first build downloads dependencies and verifies a real test slice. It uses a persistent Docker volume by default. For a specific appdata path, [prepare the storage and .env file first](docs/docker.md). Running the script again keeps your existing settings.

1. Open `http://192.168.1.50:8486` on trusted Wi-Fi using the server address you chose. On a new install, enter the [one-time setup code](docs/docker.md#workshop-password) and choose your password. If you set `FORGESLICE_PASSWORD`, use it directly. For regular use, configure [private HTTPS](docs/docker.md#private-https-and-iphone-setup).
2. Tap **Add printer** and name it **Simulator**. Choose **Creality K1 Max** and use `http://simulator:17125`. Leave the API key and camera settings blank. The simulator never contacts a printer.
3. In **Discover** open **XYZ Test Cube**. Tap **Prepare model** and **Slice plate**. The default profile produces 100 layers. Review first-layer contact and print estimates, then try **Upload only**. Return to the job, tap **Print** and confirm both checks to run the simulator. Try its camera, pause and resume.
4. Remove the simulator under **Settings** and run `docker compose --profile simulator stop simulator`. Add your real printer using its Moonraker address. The usual form is `http://PRINTER-IP:7125`. Verify your hardware, macros and camera before transferring any G-code.
5. For the first real job, start with **Upload only** and inspect the file in Fluidd. Follow the [supervised first-print checklist](docs/printers.md#add-a-real-printer). On iPhone, open your private HTTPS address in Safari and choose **Share → Add to Home Screen**.

## What you can do

| Area | Tools |
| --- | --- |
| Discover | Native [catalog search](docs/sources.md) across Printables, Wikimedia Commons and a curated GitHub collection. Connect Thingiverse with an app token or your own Manyfold library. Paste supported model links or import from Files. |
| Nexprint | [Browse ELEGOO models](docs/nexprint.md) in the app or open the official site. Choose a downloaded STL, 3MF or model ZIP from your phone or an optional read-only Unraid inbox. |
| Library | Manyfold browsing and on-demand imports, saved originals, locally rendered thumbnails, collections, favorites, license metadata, file downloads and private notes. Six [original sample designs](samples/README.md) ship with the app. |
| Prepare | Touch orbit and pinch, preview colors, rotate by axis, scale, fit check, plate selection, copies, automatic placement and orientation. Import [supported OrcaSlicer preset values](docs/orca.md) or save named setups. |
| Slice | 0.4, 0.6 and 0.8 mm nozzles. PLA, PETG, ABS, ASA and TPU. Layer height, shell, infill, tree or normal supports, adhesion, raft, temperatures, ironing, flow, speed and cost. |
| Jobs | Background slice queue, cancellation, persistent job history, layer slider, weight, estimated time and cost, G-code downloads and re-slicing. Sending and starting each require a deliberate action. |
| Live | Printer console, display messages, local MJPEG or JPEG camera, expanded view, temperatures, layer count, progress, time estimate, light, speed, pause, resume, cancellation and emergency stop. |
| Optional | [Spoolman](docs/spools.md) material selection, supply warnings and manually confirmed usage. [AI print monitoring and Discord alerts](docs/monitor.md) with ChatGPT, a local vision model, the built-in spaghetti detector or a configured Obico server. Optional integrations default to off. |

## Boundaries

- This release targets a single trusted workshop operator. The workshop password grants control of every configured printer. Keep the web app, Moonraker, cameras and credentials private. Use a private VPN for remote access. Preserve the data volume and keep backups confidential.
- [STL and 3MF](docs/geometry.md) imports use one material per job. Choose a plate for multi-plate projects. Embedded scripts and multi-color assignments are excluded. Importing process settings requires your review. Unsupported modifiers require an exported STL. Uploaded models are limited to 80 MiB.
- [Bambu Lab printers](docs/bambu.md) can be monitored and controlled on Live. Slice and send their prints in Orca desktop.
- A K1 printer must already have working SimpleAF macros, Moonraker and the expected Klipper objects. The server does not install firmware, change Cartographer calibration or sense the physical bed. A queued slice never starts a physical print on its own.
- Sites can require verification or change access. MakerWorld and private purchases use manual file import. Check license terms with the creator before selling prints.
- An alert or camera view cannot guarantee a successful print. Treat displays of delivered G-code separately from actual print completion.

## Development

The backend uses FastAPI, SQLite, NumPy and Pillow. A separate process handles each slice. The client runs as static ES modules with a local WebGL viewer and a canvas fallback. Use Python 3.12 with one Uvicorn worker per volume.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m playwright install chromium webkit
export ORCA_BIN=/absolute/path/to/unpacked/OrcaSlicer/AppRun
python -m unittest discover -s tests -v
python -m tools.samples_check
FORGE_TEST_BROWSER=webkit python -m unittest discover -s tests -p test_mobile.py -v
python -m uvicorn app.main:app --host 127.0.0.1 --port 8486 --workers 1 --no-access-log
```

The test suite uses temporary data and local fixtures. The browser tests and real slices require Chromium and the pinned OrcaSlicer installation. Verify the test log for skips. The workflow in `.github/workflows/verify.yml` builds the Compose services and runs the checks on an Ubuntu runner.

## Credits

The application code uses the [Apache License 2.0](LICENSE). See the [starter prints](samples/README.md) and the third-party notices below for individual asset terms.

ForgeSlice is an independent project for [pellcorp's SimpleAF](https://pellcorp.github.io/creality-wiki/). Its installer fetches a checksum-pinned [OrcaSlicer release](https://github.com/OrcaSlicer/OrcaSlicer/releases/tag/v2.5.4) separately during the build. See the [OrcaSlicer source](https://github.com/OrcaSlicer/OrcaSlicer/tree/v2.5.4), [Moonraker API](https://moonraker.readthedocs.io/en/latest/external_api/introduction/), [Spoolman](https://github.com/Donkie/Spoolman) and [Obico ML API](https://github.com/TheSpaghettiDetective/obico-server/tree/release/ml_api). The bundled Manrope typeface and Lucide icons include their [font](static/fonts/OFL.txt) and [icon](static/LICENSE-Lucide.txt) license notices. Check upstream licenses before redistributing built images.
