# OrcaSlicer, plug-ins and updates on Unraid

ForgeSlice 0.3.0 has two ways to use Orca. **Prepare** uses the mobile controls and a fresh command-line process for every plate. **Orca desktop** runs the Linux desktop application in another container. They share a version and an exchange folder. Each has its own settings.

| I want to | Where to go |
| --- | --- |
| Check the installed version or a new stable release | Settings → OrcaSlicer version → Check for updates |
| Add a mobile slicing tool | Settings → Mobile add-ons → Explore |
| Use a full Orca preset, OrcaCloud subscription, page or script plug-in | Settings → Orca desktop → Open desktop |
| Copy a local Python plug-in or wheel | Settings → Orca desktop → Copy local plug-in |
| Move a model between the two workflows | Settings → Orca desktop → Exchange models |
| Switch the Docker image from my phone | Connect the [host timer](#connect-the-host-timer) once |

## Upgrade an existing checkout

Run in the private ForgeSlicer project folder. Back up your data and save open work first. Wait for any active jobs to finish. Keep the existing project name, .env, Compose overrides and volume settings. If you installed from a ZIP, update the source files and omit the Git command.

```bash
git pull --ff-only
docker compose --profile studio up -d --build --wait --wait-timeout 240 forgeslice studio
```

This starts the optional desktop alongside the phone app. For only the phone app, use `docker compose up -d --build --wait forgeslice`. To stop the desktop and keep its data, run `docker compose --profile studio stop studio`. When upgrading source files later, rebuild and restart both services together if using the desktop. The mobile version appears in Settings.

The deployment uses Linux x86-64, Docker Compose v2, one installation per host, and the image tags `forgeslice:local`, `forgeslice:candidate`, `forgeslice:prior` and `forgeslice:previous`. Leave enough Docker storage for two images, build cache, working files and backups.

## Desktop plug-ins

Use a private HTTPS address or VPN. In Nginx Proxy Manager enable **Websockets Support**, preserve Host including the port, pass the original scheme and [trust only your reverse proxy](docker.md#private-https-and-iphone-setup). Use a modern browser. The desktop has no published VNC port. Each connection requires an active ForgeSlice session and a matching web origin. One user can control the desktop at a time.

1. Choose **Settings → Orca desktop → Open desktop**. Complete Orca's setup wizard if it appears. Rotate to landscape, tap **Zoom** to pan at native size and **Fit** to return. Tap a field in the desktop before typing in the phone's bottom input.
2. Open **Plugins** in the Orca menu, then **Browse plugins**. Use Orca's own account UI if prompted. Cloud login, subscriptions and availability depend on OrcaCloud and the Linux build. A provider requiring a separate browser or device callback may need a normal desktop sign-in. ForgeSlice has no independent OrcaCloud login or subscription service.
3. For a trusted local .py or .whl up to 32 MiB, tap **Copy local plug-in**. In Orca select **Install local plugin** and choose the file in `/exchange`. With Orca's file dialog open, tap the folder icon and choose **Type /exchange/ in Orca**. You can also use Ctrl+L or the location field to enter a path. The upload only copies a file. Check the author and permissions in Orca before installing it.
4. Configure, enable, disable, update or remove plug-ins in Orca's own manager. Check its **Diagnostics** tab after changes. Linux wheel support, account requirements, optional libraries, CPU rendering and hardware integrations vary. Test each plug-in on a disposable model before using it for a print. The [official guide](https://www.orcaslicer.com/wiki/plugins_getting_started/) describes the interface.
5. Use **Exchange models** to copy a library original to `/exchange`. Open it in Orca and check any embedded project settings. To come back, export an STL or 3MF into that directory, wait three seconds, tap **Refresh files**, then pick the model. Importing geometry into **Prepare** uses ForgeSlice's validated settings. Adjustments to desktop G-code, scripts and post-processing stay in the desktop workflow. Use **Prepare** to regenerate G-code for the mobile queue.

The desktop runs as an unprivileged user with its own home, network and temporary storage. It has outbound network access including reachable LAN services. It gets no ForgeSlice data volume, API keys, Docker socket or Nexprint mount. Plug-ins can affect other files, credentials and work inside that desktop. Only use trusted code. The desktop persists after disconnecting. Sign out in Orca if another operator will use the server. Back up the `studio-home` and `studio-files` volumes separately. Remove obsolete copies from `/exchange` in the desktop. Duplicate names are never overwritten.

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

This is optional. Version checks work without it. The host timer handles phone requests without exposing Docker control to a web process.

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
| `docker compose --profile studio ps` | Inspect running services and health |
| `docker compose --profile studio logs --tail 80 studio` | Check the desktop if its window is unavailable |
| `bash tools/update-orca.sh --rescue` | Emergency recovery if the web service cannot start. Check all printers and jobs manually first. This bypasses the offline application's idle checks. |

Rollback disables automatic upgrades. Avoid pruning the previous image or deleting named volumes. If needed, disable the host timer and restore the known working source and storage backups.
