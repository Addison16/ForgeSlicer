# ForgeSlice on GitHub Container Registry

**Image** · `ghcr.io/addison16/forgeslicer:latest` for Linux x86-64. The mobile web service listens on container port 8486. The same image supports an on-demand desktop in one container or a separate desktop with Compose. Only the web service needs a published port.

After upgrading, choose **Settings → Set password** on an already signed-in device to replace your generated key. See [workshop password setup and recovery](docker.md#workshop-password) for a new install or a lost key.

## Check access before changing the installation

From the Docker host, pull the image while the existing installation is still running.

```bash
docker pull ghcr.io/addison16/forgeslicer:latest
```

If access is denied, the owner can check [package visibility](https://github.com/users/Addison16/packages/container/forgeslicer/settings). Public images allow anonymous pulls. For a private image, authenticate the Docker account used by the updater with a [read-only package credential](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry#authenticating-to-the-container-registry). Keep credentials out of the application, the Git checkout and shared logs. Confirm the scheduled updater can pull too.

## Existing Unraid Docker template

1. Back up the entire mounted `/data` directory with ForgeSlice stopped. Preserve the template and any additional mounts. The database, models, jobs, printer settings and local sign-in data live in `/data`. If `/data` is only in the container layer, copy it to persistent storage before replacing the container. If the installation uses `FORGESLICE_PASSWORD`, keep that value.
2. Save open projects, disconnect from the desktop and wait for the printers, transfers and slice queue to be idle. Edit the existing template. Change only its **Repository** to `ghcr.io/addison16/forgeslicer:latest`. Preserve the existing name, network, host port, appdata path, environment variables and any proxy configuration. The host port and proxy destination are what keep the existing domain working.
3. Apply, then verify sign-in, printer list, library, camera and existing HTTPS address. On a standalone install, **Settings → Printers → Bambu Lab account** starts Orca in the existing container. Its profile lives in `/data/desktop`. Review [desktop access](updates.md#desktop-plug-ins) before installing plug-ins. If you also run a separate desktop, use the same image for it and keep its command and volumes.
4. Select ForgeSlice in the existing container updater. See [daily updates](#daily-updates). Keep the old image until you have verified the migration.

## Existing Compose project

Keep the original project directory, project name, private `.env`, custom files and storage. Use the same host account and Docker context. Never run two app instances against one data directory.

1. Save desktop projects, disconnect and wait until jobs and printers are idle. Make a [private snapshot](updates.md#back-up-the-workshop) first. Check that `docker compose ps` lists the existing service. Update a Git checkout with `git pull --ff-only`. If the local Orca source-build timer was enabled, disable it with `bash tools/unraid.sh timer-off` and remove any separate source-build schedule.
2. Add `compose.ghcr.yaml` **last** in your existing Compose file list. In a standard Linux project, add the following line to the existing `.env`. If `COMPOSE_FILE` is already set, append `:compose.ghcr.yaml` to that value. If you have an automatic `compose.override.yaml`, include it explicitly before the GHCR file. Preserve other files such as `compose.nexprint.yaml`. Use a current Docker Compose release with support for `!reset`.

```dotenv
COMPOSE_FILE=compose.yaml:compose.ghcr.yaml
```

3. Check that `docker compose ps` still lists the same web container and that `docker compose config --images` lists the GHCR image for both services. Confirm the data mount, proxy target and published port match the previous deployment. Avoid posting resolved configuration as it can include credentials. Then run the following in the same directory.

```bash
docker compose pull forgeslice &&
docker compose exec -T forgeslice python -m app.updates idle &&
docker compose up -d --no-build --pull never --wait --wait-timeout 240 forgeslice studio
```

For a deliberate web-only deployment, omit `studio` after saving and stopping any running desktop. **Do not remove volumes**. If the original library is missing or an existing installation unexpectedly asks for a setup code, stop the new services and verify the original project name and mount before using the app. For a new install, use the same file selection after [preparing your settings and storage](docker.md). Omit the idle check on a fresh project.

4. Reopen the existing address, check your printer list and library, and open **Settings → Orca desktop**. Use the same Compose configuration for future updates. For rollback, select a previously verified `FORGESLICE_TAG=sha-<full-commit>` in `.env`, pull the image and repeat the idle switch. To return to local builds, restore the original Compose file list and use the [local installer](updates.md#unraid-commands).

## Daily updates

Publishing new images and scheduling host updates are separate operations. In the existing host updater select `latest` for the ForgeSlice web and desktop containers. To use a daily **4:17 AM** check, use the server's local time and cron `17 4 * * *` if the updater uses five fields. Check the server timezone. Avoid a second schedule if one already exists.

Use a Compose-aware updater for Compose deployments. Refresh both services together with the same image, preserving the project and mounts. Check for an idle workshop before restarting. A generic container updater may restart a busy slicer or discard unsaved desktop work. Use notification-only mode if your updater cannot defer a restart and your workshop can be active overnight. The local Orca build timer and its image rollback controls are for source builds only.

## What gets published

[GitHub Actions](../.github/workflows/verify.yml) runs the application, desktop, backup, migration, slicing and browser tests before publishing. The production image serves both the web app and desktop. Each successful build has a `sha-<full-commit>` tag. Only the current `main` commit can advance `latest`. Pull requests cannot publish.

To cut a release, set [app/VERSION](../app/VERSION) to a new version such as `X.Y.Z` and add `docs/releases/vX.Y.Z.md` in the same commit on `main`. Start the document with a Markdown title, a blank line and the release notes. Update the README for the new release. After verification the workflow publishes the numbered image, checks that it matches `latest`, then creates the GitHub release and its `vX.Y.Z` tag on that exact commit. Existing numbered images are never overwritten. An explicit tag build must match the application version and cannot move `latest`.

See [v0.6.1](releases/v0.6.1.md) for the first release using this process. The earlier [v0.6.0 packaging release](releases/v0.6.0.md) retains its original application version.

The image includes notices and source links under `/usr/share/doc/forgeslice`. It contains the pinned OrcaSlicer from the repository. An operator's local Orca pin, credentials, settings, models and jobs are outside the GitHub build.
