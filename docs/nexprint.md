# ELEGOO Nexprint on your phone

ForgeSlice 0.2.0 includes the Nexprint browser by default. It loads the [official catalog](https://www.nexprint.com/en/models) when you open it. Sign in with ELEGOO on its own site. ForgeSlice does not handle your ELEGOO password, session cookies or account tokens.

## First model

1. In **Discover**, type a term such as `K1 Max` and tap **Nexprint**. You can also paste a public Nexprint model link into Discover. **All sites** includes a separate Nexprint search button so a normal search never sends a request to ELEGOO.
2. Browse the catalog. Use **Open site** for sign-in or if your browser blocks the embedded page, popups, cookies or file downloads. This opens the search or model link from the ForgeSlice toolbar. To reopen a specific design you found deeper in the catalog, paste its link into the toolbar.
3. Check the creator's license and use Nexprint's download control. Choose an STL or 3MF and save it to Downloads. On an iPhone, return to the ForgeSlice tab or Home Screen app.
4. Tap **Import file → Choose from Files**. If you want an **Original** link in your library, paste the public model URL in the optional field before picking the file. Check that any prefilled link matches the file. Only the model ID and numeric print profile ID are retained.
5. Select your downloaded model. If a ZIP contains several supported files, tap the part you want. ForgeSlice renders a thumbnail and opens **Prepare**. The **Nexprint** collection under **Library** keeps your imported models.
6. Choose your SimpleAF printer, nozzle and filament. Review plate selection and supports before slicing with OrcaSlicer. Review the resulting layers before sending to your printer.

The browser and ForgeSlice have separate access to files. The app cannot read your phone's downloads or follow your account activity. Your browser decides how long sign-in lasts. The embedded catalog is subject to ELEGOO's availability, [terms](https://www.nexprint.com/en/terms?pathName=user) and framing policy. ForgeSlice never crawls the site or calls a private download API.

## Optional Unraid inbox

Use this if you save downloads to your server. No folder is required to use the phone's file picker.

1. Choose a dedicated private folder outside the app, for example `/mnt/user/Prints/Nexprint`. Create it first. Allow the container user (UID 10001) to list and read this directory and its files. Anyone signed in to your ForgeSlice server can see the eligible downloads, so keep unrelated files out.
2. Set the two lines below in the project's private `.env` on Unraid. Change the path to match your folder. If you already use additional Compose files, append `:compose.nexprint.yaml` to the existing list instead of replacing it.

```dotenv
NEXPRINT_INBOX=/mnt/user/Prints/Nexprint
COMPOSE_FILE=compose.yaml:compose.nexprint.yaml
```

3. From the project directory, with no slice running, validate and start the app. These commands preserve the existing data volume.

```bash
docker compose config --quiet
docker compose up -d --build --wait forgeslice
```

4. Save or copy the finished file to that folder, for example through an existing private SMB share in the iPhone Files app. Under **Discover → Nexprint**, tap the latest filename or **Inbox** and choose a file. The app copies that selection into its library. It never writes to, deletes from or recursively browses the share.

The browser checks the inbox every five seconds while the Nexprint view is visible. It lists the latest 60 regular, non-hidden files at least three seconds old. Symlinks and hard links are excluded. Wait for the download to finish. A file changed since listing must be selected again. When copying large files, use a temporary extension until the transfer finishes.

If you use Docker directly, mount the dedicated directory read-only at `/nexprint-inbox` and set `NEXPRINT_INBOX=/nexprint-inbox` in the container. To disable the inbox, remove the override and environment setting, then recreate the service. For a raw Python install, set `NEXPRINT_INBOX` to the actual absolute folder.

## File limits

The Nexprint import accepts STL, 3MF and model ZIP files up to 80 MiB. ZIPs may contain up to 100 supported models. Only a selected model is unpacked into temporary storage. G-code, scripts, nested ZIPs, encrypted entries, oversized expansions and unsafe paths are excluded. Selecting a part from a multi-model ZIP on the phone uploads the same archive again to extract that part. The inbox avoids this transfer.

Use the [geometry-only importer](geometry.md) for a single material and one selected plate. Embedded machine instructions are excluded from slicing. No import starts a print.
