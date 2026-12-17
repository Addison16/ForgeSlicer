# Model catalogs

Choose **Discover** and enter a term such as `K1 hinge` or paste a supported model page. Pick the tab for a single catalog before searching if the term is private. **All sites** sends your text to the enabled search providers that support remote queries. GitHub filtering happens on your server against a small public index. Thumbnails load on the phone from the catalog's image server. They can reveal your address to that site.

In **All sites**, saved matches show up first. Tap **View all** to open your filtered library. Results from online catalogs appear as each site responds. **Retry unavailable sites** keeps completed results and retries only failed requests. Use **Library** directly for a private search that does not contact external services. ELEGOO opens from the separate Nexprint button.

Open a result to see the original page, reported license and file options. Pick an STL or 3MF. If a source needs a login or verification, tap **Original**, save the file to your phone, then choose **Import from Files**. For other sites such as MakerWorld, save a permitted file in Safari and use the same import button. Check the creator's terms on the original site, especially before selling prints. A missing license does not imply permission.

## Featured models

Swipe through **Discover → Featured models**. Choose **View all** to filter by source, refresh the list or open **Trending on Nexprint** in the catalog browser. Printables and connected Thingiverse accounts provide their own featured listings. The GitHub cards are ForgeSlice selections from the indexed repositories, rotated daily. Choose a card to review the source and files. The app only imports a model when you select a file.

The server caches listing metadata by source for one hour. Refresh can check a site once a minute. If a provider fails, the other feeds still work. Previously saved listings can appear for up to 72 hours with a timestamp. To skip automatic catalog requests on this device, turn off **Settings → Search sources → Featured models**.

| Source | Search and imports | Setup |
| --- | --- | --- |
| [Printables](https://www.printables.com/) | Public model search, thumbnails, free model details and files. A direct download depends on whether Printables grants its normal temporary file link. The site's GraphQL interface is unofficial and can change. | No key. Site verification may require downloading in a browser. |
| [Nexprint](https://www.nexprint.com/en/models) | User-operated browser. Use the Nexprint tab or paste a model link. Sign in on the official site and import your selected download. | [Phone and inbox setup](nexprint.md). No ELEGOO credentials on the server. |
| [Wikimedia Commons](https://commons.wikimedia.org/) | Searches 3D files and selects STL results. Opens individual `File:…stl` and `?curid=…` links. Attribution and license are fetched when opening a model. | No key. Full-text search may report a busy server. Use the file link or retry later. |
| GitHub | A curated inventory of [K1 hardware mods](https://github.com/D3vil-Design/K1-Hardware-Mods), [NASA 3D resources](https://github.com/nasa/NASA-3D-Resources) and [Voron 2](https://github.com/VoronDesign/Voron-2). Try `K1 Max`, `Apollo 11` or `Wago`. | No key. Inventories are cached for one hour. An unavailable repository can be absent from results. |
| [Thingiverse](https://www.thingiverse.com/developers) | Native search, model pages, files and authorized downloads. | Choose **Connect Thingiverse** and enter an app token from the developer portal or set `THINGIVERSE_TOKEN` in Docker. Access and rate limits depend on your account. |
| [Manyfold](https://manyfold.app/) | Browse in **Library → Manyfold**, search by name in Discover or open a model to choose a printable file. | Choose **Connect Manyfold** or set `MANYFOLD_URL` in Docker. |

## Connecting your own library

1. Open **Library → Manyfold → Connect Manyfold**. You can also connect under **Settings → Search sources** or tap **Manyfold** in Discover.
2. Enter the server address including the port. Use the Unraid LAN address and Manyfold's published port or a private HTTPS hostname. For example, `http://manyfold:3214` works if the web container shares a Docker network with a service named `manyfold` listening on that port. Leave off `/api` and `/models`. Inside Docker, `localhost` points to the ForgeSlice container.
3. Select **Public library** for anonymous access. For private files, select **Access token** or **OAuth client ID and secret**. You can create a read-only client under `/oauth/applications` on Manyfold. Use a dedicated account with read access. Protect both connections with HTTPS when using credentials.
4. Tap **Test connection** to request a model listing without saving. Tap **Save** to use these settings immediately. Open **Library → Manyfold** to browse the catalog.
5. Use **Edit Manyfold** to update the address. If you change servers, choose public access or supply new credentials. **Disconnect** keeps previously imported files. If Docker supplied a default, **Restore Docker settings** brings it back.

Saved app settings replace all Docker defaults for that catalog. The token or client secret is stored in the server's SQLite database without additional encryption. It is never returned to the phone. Treat the data directory and backups as private. All signed-in users of this installation share the connection.

For deployment defaults use `.env` with `MANYFOLD_URL` and, if required, `MANYFOLD_TOKEN` or both `MANYFOLD_CLIENT_ID` and `MANYFOLD_CLIENT_SECRET`. The token takes precedence over the client pair. Recreate the web container after editing the environment. Keep secrets out of Git.

If listing works but downloads fail, check your instance's `/api` documentation for v0 JSON-LD models, file metadata and raw downloads. Manyfold must return raw links under the configured origin and model path. Use that exact trusted origin in the address field so the app keeps credentials on the right host. To open **Original** on your phone, use an address that both the phone and ForgeSlice can reach.

An optional `FORGESLICE_CATALOG_PROXY` supplied to the container accepts a trusted HTTP or HTTPS proxy URL for public catalogs. Leave it unset for direct access. Manyfold always connects directly. Generic proxy environment variables are ignored by the catalog adapters. If a private CA is required, mount your trusted CA bundle read-only and point `SSL_CERT_FILE` to that path inside the container. TLS verification stays on.

## Browsing Manyfold

Open **Library → Manyfold** or tap **Manyfold** in Discover with an empty search box. With a search term, Discover still asks Manyfold for matches directly.

- **First visit.** ForgeSlice reads model names in the background. You can search the results so far, sort by name, or close the tab. Tap **Show more** for the next 40 matches. **Pause** and **Resume** control the shared scan for all signed-in devices.
- **Later visits.** A completed list opens from the ForgeSlice server. Check the **Updated** time or tap **Rescan** after adding or removing models. The server checks for changes every six hours, even with the app closed. Search keeps working on the last complete list throughout a refresh. Failed scans retry after about 15 minutes. If a page fails, tap **Resume** to retry it sooner.
- **What is saved.** The workshop database stores model IDs, names, creators, a timestamp and a private connection fingerprint. Saving or resetting the connection clears the index. Changing Docker credentials or the address also invalidates the previous list. Protect the data volume and backups. Disconnect in Settings to clear stored names if the account loses access.
- **Photos and files.** Cover photos load near the screen. Tap a model to get its current file list, then choose an STL or 3MF to save it under **Saved** and open **Prepare**. **Saved here** means a file from that model has already been imported. Choosing the same file again opens the saved copy.
- **Rescan** reads the catalog that Manyfold already knows about. If a file is missing there, have Manyfold index it first. Scans never trigger filesystem indexing, bulk imports or printing.

## What the server accepts

- A model page is parsed into a provider and an ID. The server never fetches arbitrary pasted URLs. GitHub links match paths in the curated catalog and resolve to its indexed version. Inspect the original commit link if the revision matters.
- Only file IDs listed on that model are accepted. The catalog caps the list at 500 supported files per model. The size limit is 80 MiB. Remote adapters exclude ZIP archives, G-code and unknown data formats. [Nexprint](nexprint.md) separately accepts user-selected model ZIPs.
- Public downloads use HTTPS with explicit per-site host lists. External redirects drop authorization. Manyfold must serve downloads directly. A blocked host, changed API, rate limit, expired grant or interactive challenge can require manual import.
- The GitHub index pins each file to a commit and verifies the downloaded bytes against GitHub's blob ID. Files are staged in a temporary directory before validation by the mesh importer.
- For a repeatable local check, run `python3 -m unittest discover -s tests -p test_sources.py -v`. The suite uses offline HTTP fixtures, including provider errors, failed authentication redirects, file limits and integrity mismatches. Live checks require network access and accounts for the restricted sources.
