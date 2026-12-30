# OrcaSlicer, plug-ins and updates on Unraid

ForgeSlice has two ways to use Orca. **Prepare** uses the mobile controls and a fresh command-line process for every plate. **Orca desktop** runs the Linux desktop application on demand in a standalone installation or in the separate studio service in Compose. They share a version and an exchange folder. Each has its own settings.

**Prebuilt Docker image** · `ghcr.io/addison16/forgeslicer:latest` · [Unraid, Compose and automatic updates](registry.md). Use the registry instructions for managed containers. The local build commands below are for source installations.

| I want to | Where to go |
| --- | --- |
| Check the installed version or a new stable release | Settings → OrcaSlicer version → Check for updates |
| Add a mobile slicing tool | Settings → Mobile add-ons → Explore |
| Use a full Orca preset, OrcaCloud subscription, page or script plug-in | Settings → Orca desktop → Open desktop |
| Copy a local Python plug-in or wheel | Settings → Orca desktop → Check a local plug-in |
| Move a model between the two workflows | Settings → Orca desktop → Manage exchange files |
| Switch the Docker image from my phone | Connect the [Unraid timer](#unraid-commands) once |

## Unraid commands

Use the Unraid terminal in your existing private ForgeSlicer checkout. Save desktop projects, close the desktop connection, wait for idle printers and jobs, and [back up existing data](docker.md) first. Keep your Compose project name, volume settings, `.env` and overrides. Update a Git checkout with `git pull --ff-only`. ZIP users should update the source files in place and skip the Git command.

```bash
bash tools/unraid.sh install
bash tools/unraid.sh status
```

The installer reuses your `.env`, builds with the previous service still running and checks service health before reporting success. On a failed switch it attempts to restart the former image. For upgrades from versions before 0.3, check printers manually first because those versions lack the host idle check. An offline printer can defer maintenance. Check **Settings → Workshop health → Check printers** and remove unused simulator entries.

- For a fresh install include `--bind 192.168.1.50` with **your Unraid server's LAN address**. With no address the default is localhost. [Choose your workshop password](docker.md#workshop-password) on your phone. Use the [simulator steps](../README.md#first-run-on-unraid) to test before adding a real printer.
- Standard installs and upgrades start the web service and Orca desktop together. The old `--studio` flag still works. For a web-only install use `bash tools/unraid.sh install --web-only`. If the desktop is running, save work and run `docker compose stop studio` first. To bring back a stopped desktop, select **studio → Start** in your Docker dashboard. If the service has never been created, enable **studio** in your Compose project and deploy the stack.
- Adding `--timer` to the install command installs a persistent Unraid schedule and polls once. Use a private, root-owned checkout under `/mnt/` without spaces. Restrict access to the checkout, its parents, overrides and environment to trusted administrators. The timer runs host commands as root. Disable any separate User Scripts schedule first. If timer setup fails, the app can still run. Use `bash tools/unraid.sh timer-on` to retry or `bash tools/unraid.sh timer-off` to remove the managed schedule. No host commands run in the web process.
- The timer polls every five minutes. **Manual checks** remains the default. Select **Settings → OrcaSlicer version → Notify me in ForgeSlice** to keep the desktop available. To allow **Update when idle**, stop the desktop first. A running desktop pauses unattended upgrades to protect unsaved work. The timer updates the Orca engine in your checked-out app. New ForgeSlice source versions still need a pull and install.
- On other Linux hosts omit `--timer` and use the [manual schedule](#connect-the-host-timer) if desired.

### Back up the workshop

Choose a private directory outside the project and every mounted volume. Save open desktop files and disconnect. This example assumes the directory already exists.

```bash
bash tools/unraid.sh backup /mnt/user/private/forgeslice-backups
```

The command checks for idle printers and jobs, briefly stops running ForgeSlice services, archives the data and exchange folders and, when a desktop container exists, its home except the cache. It attempts to restart the services even if archiving fails. Check `bash tools/unraid.sh status` after any interruption. The snapshot includes the active Orca pin, `.env` as `environment` and the standard `compose.override.yaml` when present. Back up other custom Compose files and the external Nexprint inbox separately.

Only use a completed snapshot with `SHA256SUMS`. It contains credentials, private projects and possibly signed-in desktop sessions. Store it encrypted in an access-controlled location. To verify, run `sha256sum -c SHA256SUMS` inside the snapshot. This checks integrity against the manifest. Keep that manifest trusted.

### Restore into empty storage

1. Disable the timer and keep the original volumes intact. Use a separate private host or clean installation with new, empty volumes. Before starting any services, review `environment` for host-specific addresses, paths and credentials. Restore the reviewed values to `.env` and copy `orca.local` into `docker/`. Keep the same ForgeSlice source revision when possible.
2. Build and create the stopped services with `docker compose build forgeslice` and `docker compose create --no-build --pull never forgeslice studio`. Run `bash tools/unraid.sh restore-empty /absolute/path/to/your/snapshot` from the project folder. Use only your own trusted archives. The script checks checksums, requires stopped containers and empty destination folders, then extracts the data as the application user with networking disabled. It leaves the services stopped and your host configuration unchanged.
3. If any command fails, inspect the destination before retrying. On success run `docker compose up -d --no-build --pull never --wait --wait-timeout 240 forgeslice studio`, then `docker compose exec -T forgeslice python -m app.updates release` to clear the backed-up maintenance lock. Review the update policy and any pending requests before enabling a timer. Check your library and re-slice a sample before using a real printer.

The deployment uses Linux x86-64, Docker Compose v2, one installation per host, and the image tags `forgeslice:local`, `forgeslice:candidate`, `forgeslice:prior` and `forgeslice:previous`. Leave enough Docker storage for two images, build cache, working files and backups.

## Move a plate between your phone and Orca

1. In **Prepare**, choose the printer, nozzle, filament, orientation and copies. Tap **Export editable 3MF → Build 3MF**. The server uses the same preparation settings as a slice. In **Jobs → 3MF projects**, choose **Save 3MF** for a download or **To desktop** to copy it into `/exchange`. A project has no printable toolpaths and cannot be sent as G-code.
2. In Orca desktop, choose **File → Open**. In the file picker use the toolbar folder button and **Type project path** or enter the displayed filename. Review the printer, material, plate and any plug-in changes before saving under a new name.
3. Return through **Manage exchange files** or the phone file picker. A returned plate is one assembly, including any copies already present. Leave copies at one to keep that count. ForgeSlice imports geometry by default. Tap **Compare settings** to preview supported differences, deselect any unwanted values, then **Apply selected settings**. Confirm the material and nozzle separately. Machine commands, temperatures and plug-in code are excluded. Slice and review the resulting layers before sending.

## Workshop health and estimates

**Settings → Workshop health** reports version, disk space, queue, desktop and timer state. **Check printers** reads configured Moonraker statuses. **Save private diagnostics** saves counts and status without model names, addresses or access keys. Review any report before sharing it.

In a ready slice, choose **Plate cost & pricing**. Set the spool price in Prepare before slicing. The calculator uses Orca's total grams and estimated runtime. It rounds each charge to cents, adds labor and other costs once per plate, then divides by one minus your target margin as a fraction. A $15 plate with a 25% target margin suggests $20. Per-copy amounts are rounded averages. Taxes and shipping are excluded. **Remember rates on this phone** saves hourly rates, waste and margin locally. **Save estimate** includes the model name and internal costs.

## Desktop plug-ins

Use a private HTTPS address or VPN. In Nginx Proxy Manager enable **Websockets Support**, preserve Host including the port, pass the original scheme and [trust only your reverse proxy](docker.md#private-https-and-iphone-setup). Use a modern browser. The desktop has no published VNC port. Each connection requires an active ForgeSlice session and a matching web origin. One user can control the desktop at a time.

If WebSockets are blocked or slow to open, leave **Trying again…** on screen. ForgeSlice retries once through the signed-in web app. The fallback can be slower, especially over cellular. It needs no extra ports or manual setup. If a connected screen drops, tap **Reconnect**. An abandoned fallback session frees the screen in about 20–25 seconds.

**One container, including standalone Unraid templates.** Tap **Bambu Lab account** to start Orca. ForgeSlice launches its bundled desktop as the same unprivileged user in the web container. The profile, including saved logins, lives in `/data/desktop`. Keep that volume private. Store anything you need from `/exchange` in your library or mount a persistent folder there. The desktop inherits a limited environment and shares the container’s network and temporary storage. Where Linux Landlock is available, ForgeSlice restricts desktop file access to its profile, the exchange folder, temporary storage and system resources. Otherwise it asks before starting because plug-ins can access workshop data. Use Compose for stronger separation. To disable desktop access in a standalone install, set `FORGESLICE_DESKTOP=off`.

**Two containers.** ForgeSlice uses the existing studio service and preserves its account. If it is stopped, select **studio → Start** in the server’s Docker dashboard. Check that web and studio share the same `/wire` and `/exchange` volumes if they are both running but cannot connect. Keep `FORGESLICE_DESKTOP=external` for a separate desktop. No Docker socket is needed in either setup.

1. Choose **Settings → Orca desktop**. Tap **Start Orca desktop** if prompted. Leave the panel open during startup. When **Open desktop** appears, tap it. Complete Orca's setup wizard if it appears. Tap **Zoom** to enlarge the desktop and **Fit** to see it all. In **Pan**, swipe to move the view and pinch to zoom. Tap **Pan** to switch to **Drag** when you want Orca to receive drag gestures. Tap a field in the desktop before typing in the phone's bottom input.
2. Already subscribed? Choose **Activate subscriptions → Guide me in Orca**. In the desktop, sign in to the same OrcaCloud account as on your phone. Open the top-left menu → **Plugins → Refresh**. Find the **Subscribed** row and tick **Activate** to install and load it. Check the permission prompt and wait for **Activated**. Expand the row to enable individual features. See [Orca's cloud instructions](https://github.com/OrcaSlicer/OrcaSlicer/wiki/plugins_cloud). To find a new plug-in, open **OrcaCloud Plugin Hub** on your phone. A provider requiring an external sign-in callback may need a regular desktop browser.
3. For a trusted local .py or .whl up to 32 MiB, tap **Check a local plug-in**. Review the SHA-256 fingerprint and available platform metadata, then tap **Copy to desktop**. ForgeSlice checks wheel tags against the Linux platform and embedded Python. Plain Python files have no wheel tags. Neither check verifies trust, dependencies or runtime behavior. In Orca select **Install local plugin** and choose the file in `/exchange`. With Orca's file dialog open, tap the folder icon and choose **Type /exchange/ in Orca**. You can also use Ctrl+L or the location field to enter a path. The upload only copies a file. Check the author and permissions in Orca before installing it.
4. Configure, enable, disable, update or remove plug-ins in Orca's own manager. Check its **Diagnostics** tab after changes. Linux wheel support, account requirements, optional libraries, CPU rendering and hardware integrations vary. Test each plug-in on a disposable model before using it for a print. The [official guide](https://www.orcaslicer.com/wiki/plugins_getting_started/) describes the interface.
5. Use **Manage exchange files** to copy a library original to `/exchange`. Open it in Orca and check any embedded project settings. To come back, export an STL or 3MF into that directory, wait three seconds, tap **Refresh files**, then pick the model. Importing geometry into **Prepare** uses ForgeSlice's validated settings. Adjustments to desktop G-code, scripts and post-processing stay in the desktop workflow. Use **Prepare** to regenerate G-code for the mobile queue.

The separate Compose desktop has its own home, network and temporary storage. It gets no ForgeSlice data volume, API keys, Docker socket or Nexprint mount. Both desktop modes have outbound network access including reachable LAN services. Plug-ins can affect other files, credentials and work inside that desktop. Only use trusted code. The desktop persists after disconnecting. Sign out in Orca if another operator will use the server. The [workshop backup](#back-up-the-workshop) includes desktop files when the desktop container exists. Use the trash button in **Manage exchange files** to remove obsolete copies. This leaves the installed plug-in and saved library files intact. Duplicate names are never overwritten.

### Checking an installation

The **?** in the desktop toolbar opens the same setup panel without disconnecting. Use **Next** and **Previous** for manual guides or the named steps in Bambu setup. Tap **×** to hide a guide. **On this desktop → Refresh** reads installed package records for all accounts sharing that desktop, including local packages. In **Plugins**, Orca’s own **Refresh** checks cloud subscriptions. A package can be subscribed but absent from the desktop until you activate it.

The studio service checks Orca 2.5 installation records every five seconds and refreshes the snapshot when a recognized active window changes. The snapshot includes plug-in names, versions, source types, saved auto-load flags and the presence of a Bambu network library. For the Bambu guide, studio reports a fixed setup step from local preferences, a recognized dialog type and the visible window bounds. These hints exclude titles, project names, account details, printer addresses and access codes. Snapshots expire after 30 seconds. Check **Plugins → Diagnostics** for runtime errors and **Device** for a printer connection. Update both images if records stay unavailable.

### MakerWorld

- **Already installed** · Enter search words or paste a MakerWorld model link in Discover, then choose **MakerWorld → Search in Orca**. Tap the empty search box in your MakerWorld browsing tab. Tap **Type search**, check the text, then tap **Enter**. For a model link, ForgeSlice types only the numeric model ID. A settings importer alone does not provide a browsing tab.
- **Subscribed** · Use **MakerWorld → Guide me in Orca** and activate the browsing plug-in. Each publisher determines its sign-in and download requirements.
- **Optional local alternative** · If you lack a browsing tab, choose **Review MakerWorld Tab**. Review [Royrdan’s unofficial plug-in](https://github.com/Royrdan/orca-makerworld-tab) and the linked source before choosing **Download & copy**. ForgeSlice downloads version 0.4.0 from a fixed GitHub commit and checks its SHA-256 fingerprint. This confirms file identity only. The plug-in can access account data, request process access and use the network. In **Plugins → Install local plugin** open the file picker, then use **Type path** in the guide. Check the filename before opening it. Review permissions and activate it in Orca. Skip this download if you already have a compatible subscription.
- **Downloads** · The community tab uses an unofficial web API and may need a separate Bambu sign-in. Its automatic opener targets Flatpak. In this Docker build use **File → Open** on the downloaded 3MF. For a shared destination you can set **Preferences → General → Downloads folder** to `/exchange` before activating that plug-in. Only put files you want to share there. Use the toolbar folder button to import geometry for the mobile queue.
- **Phone only** · Tap **Browse MakerWorld** or **Search MakerWorld**. Save an allowed file to your phone and tap **Import STL or 3MF**. The site handles access, sign-in and licences.

### Bambu Lab

Tap **Settings → Printers → Bambu Lab account** or choose **Bambu Lab account** in the printer picker. This opens the shared Orca desktop. The built-in option needs a Bambu account only. Leave the sheet open during startup. The guide opens automatically once the desktop is ready. If a file access warning appears, review it before tapping **Start built-in Orca**. For local monitoring and controls without cloud sign-in, choose **Find a printer on my network**.

1. **Finish setup.** In Orca’s setup wizard, choose the region for your account and your Bambu printer model. Cloud sign-in requires Stealth Mode to be off. Review the proprietary Bambu network plug-in option. **Zoom center** and **Zoom to Next** only magnify the wizard. Tap the actual controls in Orca to make your choices.
2. **Check the cloud settings.** Tap the house icon in Orca, then **Preferences → Online**. If the shortcut does nothing, tap the Home tab to give Orca focus and try again. Check **Enable Bambu Cloud** and **Enable Bambu network plug-in**. Clear **Hide login side panel** if needed. **Zoom Online** and **Zoom plug-in** bring those controls closer. Review the download in Orca. If it asks to restart, save your work, quit and reconnect after it starts again.
3. **Open the right Login.** On **Home**, expand **Bambu Cloud** below Orca Cloud. Tap **Login** on that row. If Orca offers an install link, review the plug-in first. If it says the cloud agent is unavailable, close the message with **×**, check the plug-in in **Preferences → Online** and follow Orca’s restart instructions.
4. **Sign in.** Verify that you see Bambu Lab. For Google, use the browser steps below. For email, tap a field in the Login window in **Pan** mode. You can also tap the masked **Type or paste** box at the bottom. Characters go directly to the selected Orca field and the box clears as you type. Use **Tab** to move between fields and buttons and **Enter** to select. Complete verification in Orca. Use a private HTTPS connection or VPN.
5. **Choose the printer.** When your name appears under Bambu Cloud, tap **Printer** in the guide. Select the matching profile in **Prepare** and check the printer name and status in **Device**. Bambu printing stays in Orca. The mobile queue uses SimpleAF.

**Browser sign-in (experimental).** Use HTTPS on your phone and update both ForgeSlice and the studio image if you run them separately. This option needs a compatible Orca network plug-in and the English Login dialog.

1. In Orca's Bambu Lab dialog, tap **Google** or **System Browser Login** if offered. If a button is hard to tap, use **Tab** until it has focus and press **Enter**.
2. When Orca requests a supported external sign-in link, tap **Continue in browser**. Keep the original ForgeSlice tab open. Sign in on Bambu Lab or Google. Opening Bambu's website separately won't start an Orca session.
3. The browser may report that it can't reach **localhost** or **127.0.0.1**. This address points to your phone. Copy the full address from the address bar and paste it only into **Return address** in the original ForgeSlice tab. Choose **Finish in Orca**. The request expires after five minutes. Never share that address or include it in a bug report.
4. Check the account name under **Bambu Cloud** before printing. The shared desktop can stay signed in after disconnecting. Sign out inside Orca before handing the desktop to someone else.

The phone sends only the one-time ticket and request identifier. Orca's plug-in performs the exchange on the server. No additional Docker ports or public callback are required. If the link is missing, the session expired, or your plug-in returns an older token link, start again or use email inside Orca. Keep the desktop private and use only trusted plug-ins.

**View controls.** Tap once to click in Orca. In **Pan**, swipe to move the view and pinch to zoom. **−** and **+** also change magnification. Tap **Pan** to switch to **Drag** for dragging inside Orca, then **Drag** to switch back. **Fit** shows the whole desktop. The guide follows the main window and recognized English dialog titles. On older studio images or with other languages, use **Fit** and the manual controls. Closing Login does not confirm sign-in.

**Already using a Hub plug-in?** Use one network integration at a time. From the Bambu guide’s **? → Setup help and Hub subscriptions → Hub subscription**, review the publisher and follow the existing activation guide. An OrcaCloud subscription is separate from Bambu Cloud sign-in.

## Mobile add-ons

**Stronger walls**, **Flat top finish**, **Tall part grip** and **Light prototype** can be installed from the catalog. Review the exact settings, install, then open a model and choose **Prepare → Mobile add-ons**. Confirm the changes to that plate. You can edit them again before slicing. Removing an add-on leaves existing drafts and jobs intact.

To make your own, save a JSON file under 16 KiB and choose **Import JSON add-on**.

```json
{
  "name": "Display case",
  "version": 1,
  "changes": {"walls": 4, "infill": 18, "top": 5, "seam": "back"}
}
```

Version 1 accepts only infill, pattern, walls, top, bottom, seam, supports, brim, brim_width, ironing, skirt and wall_generator. The server validates values at import and before slicing. An unsupported installed add-on is disabled. Mobile add-ons cannot execute code, connect to a network, upload G-code or start a print.

## Connect the host timer

This manual schedule is an alternative to `timer-on`. Use only one schedule. Version checks work without it. The host timer handles phone requests without exposing Docker control to a web process.

1. Use a private project folder writable only by the trusted host administrator. The updater builds from its Dockerfile and uses the project's Compose configuration. Keep library and exchange files outside the checkout.
2. On Unraid, add a User Scripts entry with the following body. Substitute the actual checkout directory. Use a custom schedule of `*/5 * * * *` to run it every five minutes, then run once. A Linux host can use the same command from cron. Bash, flock, Docker Compose and version-aware sort are required.

```bash
#!/bin/bash
cd /mnt/user/appdata/forgeslice-source || exit 1
bash tools/update-orca.sh --poll
```

3. On the phone open **Settings → OrcaSlicer version**. The timer appears online after the first poll. A heartbeat older than 20 minutes counts as offline.
4. Pick a policy. **Manual checks** is the default. **Notify me in ForgeSlice** checks the official GitHub release feed daily and shows an in-app indicator. **Update when idle** authorizes the host to rebuild and switch automatically. It pauses while the desktop is running to protect unsaved projects. Stop the desktop before opting in and allow up to 45 seconds for the status to clear. To keep the desktop running, use notifications and request each upgrade explicitly after saving work and disconnecting.
5. A phone request runs on the next host poll. Check progress in the same panel. The phone can disconnect during a build. Reopen ForgeSlice after the restart. Confirm the installed version and re-slice the sample cube before a real print.

The helper looks for the stable OrcaSlicer Ubuntu 24.04 x86-64 AppImage on the [official release feed](https://github.com/OrcaSlicer/OrcaSlicer/releases/latest). It verifies the asset name, exact URL, release type, SHA-256 digest, reported version, CLI flag and a 100-layer test slice and the K1 family regression suite. A missing asset, changed packaging or incompatible release requires review. The helper builds locally from your current checkout. It never fetches a new ForgeSlice source tree or upgrades Unraid, Docker Engine or printer firmware.

The old container stays available during the build. The helper checks every configured printer, Moonraker queue, slice queue, transfers and desktop connection before switching. A disconnected printer, including a stopped simulator still listed under Settings, defers the request. Remove stale test entries. During the switch the service briefly blocks new slice and send requests. Other printer clients can still start work independently.

The new image must pass Compose health checks. If startup fails, the helper tries the former image. A successful change retains the previous image and records the selected version and SHA-256 in the git-ignored `docker/orca.local`. It overrides `docker/orca.lock` on future builds. Keep that file with your private deployment settings. Removing it makes the next source build use the repository default.

## Recovery

Run these commands individually from the project on an idle host. A rollback changes the image including its app code. It cannot restore files or cloud settings changed by a desktop plug-in. Maintain separate backups of the volumes and your .env.

| Command | Use |
| --- | --- |
| `bash tools/update-orca.sh --update` | Check and install the latest supported stable release once |
| `bash tools/update-orca.sh --rollback` | Restore the retained image after checking that the app and printers are idle |
| `docker compose ps` | Inspect running services and health |
| `docker compose logs --tail 80 studio` | Check the desktop if its window is unavailable |
| `bash tools/update-orca.sh --rescue` | Emergency recovery if the web service cannot start. Check all printers and jobs manually first. This bypasses the offline application's idle checks. |

Rollback disables automatic upgrades. Avoid pruning the previous image or deleting named volumes. If needed, disable the host timer and restore the known working source and storage backups.
