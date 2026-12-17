# ForgeSlicer

**ForgeSlice** is a self-hosted mobile web app for the **Creality K1 Max, K1, K1C and K1 SE running SimpleAF**. Open it on your phone, choose a model and inspect the plate. The server ships with OrcaSlicer 2.5.4 and sends checked G-code to Moonraker only when you request it.

**Prebuilt Docker image** · `ghcr.io/addison16/forgeslicer:latest` · [Unraid, Compose and automatic updates](docs/registry.md). Use the registry instructions for managed containers. The local build commands below are for source installations.

[Updates and plug-ins](docs/updates.md) · [Build plan](docs/PLAN.md) · [Unraid and Docker](docs/docker.md) · [Printer setup](docs/printers.md) · [Nexprint on mobile](docs/nexprint.md) · [Test record](docs/VALIDATION.md)

## New in ForgeSlice 0.5.3

Open **Live → Console** under the camera to follow printer messages. Expand the console to search recent commands, replies and alerts. Scroll up to hold your place and tap **Follow** to catch up. The same [read-only console](docs/printers.md#printer-console) is available inside the start and end G-code editor.

## ForgeSlice 0.5.2

Choose **Settings → Printers → Start & end G-code** under a saved printer, or tap the same control in **Prepare**. Edit **Before print** and **After print** separately. Review the [SimpleAF requirements](docs/orca.md#edit-start-and-end-g-code), save and re-slice. New slices and editable 3MF exports use the saved settings. Existing jobs keep their original code.

## ForgeSlice 0.5.1

Open **Library → Manyfold** to see your [connected collection](docs/sources.md#connecting-your-own-library). You can also tap **Manyfold** in Discover with an empty search box. Browse, sort or search as names load. Tap **Pause**, **Resume** or **Rescan** to control the scan. Choose an STL or 3MF to save it and open Prepare. Your existing files stay under **Library → Saved**.

## ForgeSlice 0.5.0

- **Settings → Search sources → Connect Manyfold** lets you enter a server address, choose read access, test the connection and save it from your phone. **Connect Thingiverse** accepts an app token. Changes take effect immediately. See [catalog setup](docs/sources.md#connecting-your-own-library).
- **Discover → Featured models** combines Printables features, Thingiverse features when connected and rotating ForgeSlice picks from GitHub. Swipe through models or choose **View all** to filter by site and browse Trending on Nexprint.
- **Orca desktop** starts with the web app on standard Compose and Unraid installs. The phone checks for readiness automatically. Sign in to OrcaCloud and choose trusted plug-ins inside Orca.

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

1. Open `http://192.168.1.50:8486` on trusted Wi-Fi using the server address you chose. The first sign-in key appears once in the private container log. Retrieve a generated key again with `docker compose exec forgeslice cat /data/access-key`. For regular use, configure [private HTTPS](docs/docker.md#private-https-and-iphone-setup).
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
| Optional | [Spoolman](docs/spools.md) material selection, supply warnings and manually confirmed usage. [Discord notifications and local Obico alerts](docs/monitor.md). All three default to off. |

## Boundaries

- This release targets a single trusted workshop operator. The owner key grants control of every configured printer. Keep the web app, Moonraker, cameras and credentials private. Use a private VPN for remote access. Preserve the data volume and keep backups confidential.
- [STL and 3MF](docs/geometry.md) imports use one material per job. Choose a plate for multi-plate projects. Embedded scripts and multi-color assignments are excluded. Importing process settings requires your review. Unsupported modifiers require an exported STL. Uploaded models are limited to 80 MiB.
- A printer must already have working SimpleAF macros, Moonraker and the expected Klipper objects. The server does not install firmware, change Cartographer calibration or sense the physical bed. A queued slice never starts a physical print on its own.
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
