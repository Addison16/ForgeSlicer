# Model catalogs

Choose **Discover** and enter a term such as `K1 hinge` or paste a supported model page. Pick the tab for a single catalog before searching if the term is private. **All sites** sends your text to the enabled search providers that support remote queries. GitHub filtering happens on your server against a small public index. Thumbnails load on the phone from the catalog's image server. They can reveal your address to that site.

In **All sites**, saved matches show up first. Tap **View all** to open your filtered library. Results from online catalogs appear as each site responds. **Retry unavailable sites** keeps completed results and retries only failed requests. Use **Library** directly for a private search that does not contact external services. ELEGOO opens from the separate Nexprint button.

Open a result to see the original page, reported license and file options. Pick an STL or 3MF. If a source needs a login or verification, tap **Original**, save the file to your phone, then choose **Import from Files**. For other sites such as MakerWorld, save a permitted file in Safari and use the same import button. Check the creator's terms on the original site, especially before selling prints. A missing license does not imply permission.

| Source | Search and imports | Setup |
| --- | --- | --- |
| [Printables](https://www.printables.com/) | Public model search, thumbnails, free model details and files. A direct download depends on whether Printables grants its normal temporary file link. The site's GraphQL interface is unofficial and can change. | No key. Site verification may require downloading in a browser. |
| [Nexprint](https://www.nexprint.com/en/models) | User-operated browser. Use the Nexprint tab or paste a model link. Sign in on the official site and import your selected download. | [Phone and inbox setup](nexprint.md). No ELEGOO credentials on the server. |
| [Wikimedia Commons](https://commons.wikimedia.org/) | Searches 3D files and selects STL results. Opens individual `File:…stl` and `?curid=…` links. Attribution and license are fetched when opening a model. | No key. Full-text search may report a busy server. Use the file link or retry later. |
| GitHub | A curated inventory of [K1 hardware mods](https://github.com/D3vil-Design/K1-Hardware-Mods), [NASA 3D resources](https://github.com/nasa/NASA-3D-Resources) and [Voron 2](https://github.com/VoronDesign/Voron-2). Try `K1 Max`, `Apollo 11` or `Wago`. | No key. Inventories are cached for one hour. An unavailable repository can be absent from results. |
| [Thingiverse](https://www.thingiverse.com/developers) | Native search, model pages, files and authorized downloads. | Set `THINGIVERSE_TOKEN` to an app token from the developer portal. Access and rate limits depend on your account. |
| [Manyfold](https://manyfold.app/) | Search your library by name, open a model and pick a printable file. The listing endpoint does not include thumbnails. | Set `MANYFOLD_URL` to the service base, e.g. `http://manyfold:3214` on a shared Docker network. Leave off `/api`. |

## Connecting your own library

For public Manyfold models, try the base URL alone. For private files, open `/oauth/applications` on the Manyfold instance and create an application with read scope. Set `MANYFOLD_CLIENT_ID` and `MANYFOLD_CLIENT_SECRET` on ForgeSlice. An existing `MANYFOLD_TOKEN` takes precedence if set. Use a dedicated read-only account. Check the instance's `/api` documentation for the v0 JSON-LD models, file metadata and raw download endpoints.

The server must return raw file links under the configured base and model path. If it advertises a different public origin, use that exact trusted origin for `MANYFOLD_URL`. This keeps credentials from following arbitrary links. The same base is used for opening the original on your phone. Use a private HTTPS address reachable by both devices for that feature.

Pass settings to the container using its environment. For Compose, add these variable names under the service's `environment` list with values supplied via your shell or private environment file, or use `env_file`. Recreate the container after changes. Keep tokens and secret files out of Git. The account is shared by anyone signed into this ForgeSlice installation.

An optional `FORGESLICE_CATALOG_PROXY` supplied to the container accepts a trusted HTTP or HTTPS proxy URL for public catalogs. Leave it unset for direct access. Manyfold always connects directly. Generic proxy environment variables are ignored by the catalog adapters. If a private CA is required, mount your trusted CA bundle read-only and point `SSL_CERT_FILE` to that path inside the container. TLS verification stays on.

## What the server accepts

- A model page is parsed into a provider and an ID. The server never fetches arbitrary pasted URLs. GitHub links match paths in the curated catalog and resolve to its indexed version. Inspect the original commit link if the revision matters.
- Only file IDs listed on that model are accepted. The catalog caps the list at 500 supported files per model. The size limit is 80 MiB. Remote adapters exclude ZIP archives, G-code and unknown data formats. [Nexprint](nexprint.md) separately accepts user-selected model ZIPs.
- Public downloads use HTTPS with explicit per-site host lists. External redirects drop authorization. Manyfold must serve downloads directly. A blocked host, changed API, rate limit, expired grant or interactive challenge can require manual import.
- The GitHub index pins each file to a commit and verifies the downloaded bytes against GitHub's blob ID. Files are staged in a temporary directory before validation by the mesh importer.
- For a repeatable local check, run `python3 -m unittest discover -s tests -p test_sources.py -v`. The suite uses offline HTTP fixtures, including provider errors, failed authentication redirects, file limits and integrity mismatches. Live checks require network access and accounts for the restricted sources.
