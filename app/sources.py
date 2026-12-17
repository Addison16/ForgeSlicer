"""Read-only catalog integrations. Public API receives IDs, never arbitrary download URLs."""

import asyncio
import hashlib
import html
import json
import re
import ssl
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

import httpx

from . import __version__
from .connections import env as _env

PAGE = 18
MAX_FILE = 80 * 1024 * 1024
MAX_JSON = 4 * 1024 * 1024
UA = f"ForgeSlice/{__version__} (self-hosted 3D printing)"
PRINTABLES = "https://api.printables.com/graphql/"
COMMONS = "https://commons.wikimedia.org/w/api.php"
THING = "https://api.thingiverse.com"
MF_ACCEPT = "application/vnd.manyfold.v0+json"
NUMBER = re.compile(r"[1-9][0-9]{0,15}")
MF_ID = re.compile(r"[a-zA-Z0-9_-]{1,160}")
REPOS = {
    "D3vil-Design/K1-Hardware-Mods": (
        "D3vil Design",
        "CC BY-NC-SA 4.0 unless specified",
        "K1 K1C K1 Max",
    ),
    "nasa/NASA-3D-Resources": ("NASA", "NASA usage guidelines", "space"),
    "VoronDesign/Voron-2": ("Voron Design", "See repository license", "Voron 2.4"),
}
_tree_cache = {}


class SourceError(ValueError):
    """A message suitable for the mobile interface. Never include URLs, bodies or credentials."""


def providers():
    return [
        {
            "id": "printables",
            "featured": "Featured",
            "name": "Printables",
            "enabled": True,
            "hint": "Free models. Some downloads require verification on Printables.",
        },
        {
            "id": "nexprint",
            "name": "Nexprint",
            "enabled": True,
            "browser": True,
            "hint": "Browse ELEGOO’s site and sign in there. Bring downloads back from Files or a connected folder.",
        },
        {
            "id": "commons",
            "name": "Wikimedia Commons",
            "enabled": True,
            "hint": "STL models from Wikimedia Commons.",
        },
        {
            "id": "github",
            "featured": "ForgeSlice picks",
            "name": "GitHub",
            "enabled": True,
            "hint": "K1 mods, NASA 3D prints and Voron parts.",
        },
        {
            "id": "thingiverse",
            "featured": "Featured",
            "name": "Thingiverse",
            "enabled": bool(_env("THINGIVERSE_TOKEN")),
            "hint": "Search and browse featured designs with your Thingiverse app token.",
        },
        {
            "id": "manyfold",
            "name": "Manyfold",
            "enabled": bool(_env("MANYFOLD_URL")),
            "hint": "Search your own model library by name.",
        },
    ]


def _require(source):
    entry = next((p for p in providers() if p["id"] == source), None)
    if not entry:
        raise SourceError("Unknown model source.")
    if entry.get("browser"):
        raise SourceError("Open Nexprint in Discover to browse and choose your download.")
    if not entry["enabled"]:
        raise SourceError(entry["hint"])
    return entry["name"]


def _manyfold():
    base = _env("MANYFOLD_URL").rstrip("/")
    try:
        parsed = httpx.URL(base)
        if (
            parsed.scheme in ("http", "https")
            and parsed.host
            and not parsed.userinfo
            and not parsed.query
            and not parsed.fragment
        ):
            return str(parsed).rstrip("/")
    except httpx.InvalidURL:
        pass
    raise SourceError("Check the Manyfold server address in Settings. Leave credentials out of the URL.")


def _github_id(repo, path):
    return hashlib.sha256(f"{repo}/{path}".encode()).hexdigest()[:24]


def parse_link(url: str) -> tuple[str, str]:
    """Extract the catalog's canonical identifier. The supplied URL is never requested."""
    try:
        if len(url) > 2048 or "\\" in url:
            raise ValueError
        u = urlsplit(url.strip())
        host, path = u.hostname, unquote(u.path).rstrip("/")
        if u.scheme not in {"https", "http"} or not host or u.username is not None:
            raise ValueError
        if host in ("printables.com", "www.printables.com"):
            m = re.match(r"^/(?:[a-z-]+/)?model/([1-9][0-9]{0,15})(?:$|[-/])", path)
            if m:
                return "printables", m[1]
        elif host in ("thingiverse.com", "www.thingiverse.com"):
            m = re.fullmatch(r"/thing:([1-9][0-9]{0,15})(?:/.*)?", path)
            if m:
                return "thingiverse", m[1]
        elif host == "commons.wikimedia.org":
            page = parse_qs(u.query).get("curid", [""])[0]
            if NUMBER.fullmatch(page):
                return "commons", page
            if path.startswith("/wiki/File:") and path.lower().endswith(".stl"):
                return "commons", path[6:]
        elif host in {"github.com", "raw.githubusercontent.com"}:
            for repo in REPOS:
                prefix = f"/{repo}/" + ("blob/" if host == "github.com" else "")
                if path.startswith(prefix):
                    return "github", _github_id(repo, path[len(prefix) :].split("/", 1)[-1])
        if _env("MANYFOLD_URL"):
            mf = urlsplit(_manyfold())
            if (u.scheme, u.netloc) == (mf.scheme, mf.netloc):
                prefix = mf.path.rstrip("/") + "/models/"
                if path.startswith(prefix) and MF_ID.fullmatch(path[len(prefix) :]):
                    return "manyfold", path[len(prefix) :]
    except ValueError:
        pass
    raise SourceError("Use a supported model page or upload an STL or 3MF from Files.")


@asynccontextmanager
async def _session(provider, seconds):
    label = _require(provider)
    # A deployment may explicitly opt into an egress proxy for public sites.
    # The private library never uses it or ambient HTTP(S)_PROXY settings.
    proxy = _env("FORGESLICE_CATALOG_PROXY") if provider != "manyfold" else ""
    if proxy and not proxy.startswith(("http://", "https://")):
        raise SourceError("Use an HTTP or HTTPS catalog proxy.")
    try:
        async with (
            asyncio.timeout(seconds),
            httpx.AsyncClient(
                headers={"User-Agent": UA, "Accept-Encoding": "identity"},
                proxy=proxy or None,
                verify=ssl.create_default_context() if _env("SSL_CERT_FILE") else True,
                timeout=httpx.Timeout(12, connect=5),
                follow_redirects=False,
                trust_env=False,
            ) as client,
        ):
            yield client
    except SourceError:
        raise
    except (TimeoutError, httpx.TimeoutException):
        raise SourceError(f"{label} timed out. Please try again.") from None
    except (httpx.HTTPError, httpx.InvalidURL):
        raise SourceError(f"Could not reach {label}. Check the connection and try again.") from None
    except (KeyError, IndexError, AttributeError, ValueError, TypeError, RecursionError, OverflowError):
        raise SourceError(f"{label} returned an unexpected response. Try the original site.") from None


def _check_response(response):
    status = response.status_code
    if status in (401, 403):
        raise SourceError(
            "The site requires access. Check your account or open the original to download."
        )
    if status == 429:
        raise SourceError("This site is rate limiting requests. Try again in a few minutes.")
    if status == 404:
        raise SourceError("The requested model or file was not found.")
    if status != 200:
        raise SourceError(f"The model source returned HTTP {status}. Please try again.")


async def _json(client, url, **kwargs):
    method = "POST" if "data" in kwargs or "json" in kwargs else "GET"
    async with client.stream(method, url, **kwargs) as response:
        _check_response(response)
        payload = bytearray()
        async for block in response.aiter_bytes(65536):
            if len(payload) + len(block) > MAX_JSON:
                raise SourceError("The catalog response was too large. Try a narrower search.")
            payload.extend(block)
        return json.loads(payload)


def _plain(value):
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", str(value or "")[:4096])).split())[:640]


def _model(source, key, title, url, creator="", license_name="", image="", description=""):
    return dict(
        provider=source,
        id=str(key),
        title=str(title or "Untitled")[:256],
        creator=str(creator or "")[:160],
        license=str(license_name or "")[:160],
        image=image,
        url=url,
        description=_plain(description),
    )


def _files(items):
    out = []
    for key, name, size in items:
        name = str(name or "").replace("\\", "/").split("/")[-1].strip()
        name = re.sub(r"[\x00-\x1f\x7f]", "", name)[-200:]
        if key and name.lower().endswith((".stl", ".3mf")) and not name.startswith("."):
            out.append(dict(id=str(key), name=name, size=max(0, int(size or 0))))
    return out[:500]


def _public_url(url, hosts):
    try:
        u = httpx.URL(url)
        if (
            u.scheme == "https"
            and u.host in hosts
            and u.port is None
            and not u.userinfo
            and not u.fragment
            and "\\" not in url
        ):
            return str(u)
    except (httpx.InvalidURL, ValueError, TypeError):
        pass
    raise SourceError("The file server is not supported. Open the original to download.")


# Printables has no guaranteed public API. Only request public data and a
# normal, short-lived download link. Never replay cookies or solve challenges.
_FIELDS = "id name slug premium user {publicUsername} license {name} image {filePath}"
_SEARCH = """query Search($q: String!, $limit: Int, $offset: Int) {
    searchPrints2(query: $q, limit: $limit, offset: $offset) {items {FIELDS}}
}""".replace("FIELDS", _FIELDS)
_PRINT = """query Detail($id: ID!) {
    print(id: $id) {FIELDS summary stls {id name fileSize}}
}""".replace("FIELDS", _FIELDS)
_LINK = """mutation Link($id: ID!, $model: ID!) {
    getDownloadLink(id: $id, printId: $model, fileType: stl, source: model_detail) {
        ok output {link}
    }
}"""


async def _printables(client, query, **variables):
    result = await _json(client, PRINTABLES, json={"query": query, "variables": variables})
    if not result.get("data") or result.get("errors"):
        raise SourceError("Printables could not serve this request. Use the original site or Files.")
    return result["data"]


def _print_card(item):
    image = ""
    path = (item.get("image") or {}).get("filePath") or ""
    if path.startswith("media/prints/"):
        folder, _, name = path.rpartition("/")
        stem, _, ext = name.rpartition(".")
        if ext.lower() in {"jpeg", "png", "jpg", "webp"}:
            path = f"{folder}/thumbs/inside/640x480/{ext.lower()}/{stem}.webp"
        image = "https://media.printables.com/" + quote(path, safe="/%")
    key = item["id"]
    return _model(
        "printables",
        key,
        item["name"],
        f"https://www.printables.com/model/{key}",
        (item.get("user") or {}).get("publicUsername"),
        (item.get("license") or {}).get("name"),
        image,
        item.get("summary"),
    )


async def _commons(client, params):
    # Keep searches cheap. Only request formatted attribution for the selected file.
    meta_params = (
        {"iiprop": "url|size|user"}
        if "generator" in params
        else {
            "iiprop": "url|size|extmetadata",
            "iiextmetadatafilter": "Artist|LicenseShortName|ImageDescription",
        }
    )
    data = await _json(
        client,
        COMMONS,
        params={
            "action": "query",
            "format": "json",
            "formatversion": 2,
            "prop": "imageinfo",
            "iiurlwidth": 420,
            **meta_params,
            **params,
        },
    )
    if data.get("error"):
        raise SourceError("Wikimedia Commons is busy. Try again or narrow your search.")
    cards = []
    for row in sorted(data.get("query", {}).get("pages", []), key=lambda p: p.get("index", 0)):
        if not row.get("imageinfo") or row.get("ns") != 6 or not row["title"].lower().endswith(".stl"):
            continue
        info = row["imageinfo"][0]
        meta = info.get("extmetadata", {})
        author = _plain(meta.get("Artist", {}).get("value"))
        thumb = info.get("thumburl", "")
        if thumb:
            thumb = _public_url(thumb, {"thumb.wikimedia.org", "upload.wikimedia.org"}).split("?")[0]
        key, name = row["pageid"], row["title"].removeprefix("File:")
        card = _model(
            "commons",
            key,
            name[:-4],
            f"https://commons.wikimedia.org/?curid={key}",
            author,
            meta.get("LicenseShortName", {}).get("value"),
            thumb,
            meta.get("ImageDescription", {}).get("value"),
        )
        cards.append((card, info["url"], name, info["size"]))
    return cards


def _thing_headers():
    return {"Authorization": "Bearer " + _env("THINGIVERSE_TOKEN")}


def _thing_card(item):
    key, user = item["id"], item.get("creator") or {}
    image = item.get("thumbnail", "")
    if image:
        try:
            image = _public_url(
                image, {"cdn.thingiverse.com", "cdn2.thingiverse.com", "images.thingiverse.com"}
            )
        except SourceError:
            image = ""
    return _model(
        "thingiverse",
        key,
        item["name"],
        f"https://www.thingiverse.com/thing:{key}",
        user.get("public_name") or user.get("name"),
        item.get("license"),
        image,
        item.get("description"),
    )


# Manyfold's list contains model references, not the underlying print files.
# A browser may request several pages and thumbnails for one library view.
_mf_token = None
_mf_token_lock = asyncio.Lock()
_MF_IMAGES = {"image/jpeg", "image/png", "image/webp"}


async def _mf_headers(client, scope=""):
    global _mf_token
    token = _env("MANYFOLD_TOKEN")
    if not token and _env("MANYFOLD_CLIENT_ID") and _env("MANYFOLD_CLIENT_SECRET"):
        async with _mf_token_lock:
            now = time.monotonic()
            if scope and _mf_token and _mf_token[0] == scope and now < _mf_token[1]:
                token = _mf_token[2]
            else:
                data = await _json(
                    client,
                    _manyfold() + "/oauth/token",
                    data={
                        "grant_type": "client_credentials",
                        "client_id": _env("MANYFOLD_CLIENT_ID"),
                        "client_secret": _env("MANYFOLD_CLIENT_SECRET"),
                        "scope": "read",
                    },
                )
                token = data["access_token"]
                # Only the browser's short-lived listing and preview requests reuse
                # tokens. Connection tests and imports always get a fresh grant.
                ttl = data.get("expires_in")
                if scope and isinstance(ttl, int) and ttl > 10:
                    _mf_token = (scope, now + min(ttl - 10, 120), token)
    headers = {"Accept": MF_ACCEPT}
    if token:
        headers["Authorization"] = "Bearer " + token
    return headers


async def manyfold_page(page, scope):
    if not 1 <= page <= 10000:
        raise SourceError("Invalid Manyfold page.")
    async with _session("manyfold", 25) as client:
        data = await _json(
            client,
            _manyfold() + "/models",
            headers=await _mf_headers(client, scope),
            params={"page": page},
        )
        members = data.get("member")
        if not isinstance(members, list):
            raise SourceError("Manyfold did not return a list of models. Check read access.")
        total = data.get("totalItems")
        if not isinstance(total, int) or isinstance(total, bool) or total < 0:
            total = None
        # Never request a URL supplied by a page. Manyfold's Hydra view tells us
        # only whether another page exists. Construct its path locally.
        view = data.get("view")
        more = (
            bool(view.get("next"))
            if isinstance(view, dict)
            else (total is not None and page * len(members) < total)
        )
        items = []
        for row in members:
            try:
                if isinstance(row, dict):
                    items.append(_mf_card(row))
            except (SourceError, ValueError, KeyError, TypeError, AttributeError):
                continue
        if members and not items:
            raise SourceError("Manyfold returned unreadable model entries.")
        return dict(items=items, total=total, more=bool(members) and more, scope=scope)


async def manyfold_cover(key, scope):
    """Fetch only an explicitly listed raster cover on the configured model origin."""
    if not MF_ID.fullmatch(key):
        raise SourceError("Invalid Manyfold ID.")
    async with _session("manyfold", 12) as client:
        headers = await _mf_headers(client, scope)
        base = _manyfold() + "/models/" + key
        model = await _json(client, base, headers=headers)
        if _mf_id(model) != key or model.get("sensitive"):
            return None
        choice = (model.get("preview_file") or {}).get("@id")
        images = [
            p
            for p in model.get("hasPart", [])
            if isinstance(p, dict) and p.get("encodingFormat") in _MF_IMAGES
        ]
        if not images:
            return None
        selected = next((p for p in images if p.get("@id") == choice), images[0])
        part = await _json(client, base + "/model_files/" + _mf_id(selected), headers=headers)
        if part.get("encodingFormat", selected["encodingFormat"]) not in _MF_IMAGES:
            return None
        limit = 4 * 1024 * 1024
        if int(part.get("contentSize") or 0) > limit:
            return None
        url = _mf_download(base, part["contentUrl"])
        async with client.stream(
            "GET", url, headers={**headers, "Accept": "image/jpeg, image/png, image/webp"}
        ) as response:
            _check_response(response)
            if response.headers.get("content-type", "").split(";")[0].strip().lower() not in _MF_IMAGES:
                return None
            raw = bytearray()
            async for block in response.aiter_bytes(65536):
                raw.extend(block)
                if len(raw) > limit:
                    return None
        return bytes(raw)


def _mf_id(item):
    key = urlsplit(item["@id"]).path.rstrip("/").split("/")[-1]
    if not MF_ID.fullmatch(key):
        raise SourceError("Manyfold returned an unsupported identifier.")
    return key


def _mf_card(item):
    key = _mf_id(item)
    lic = item.get("spdx:license") or {}
    return _model(
        "manyfold",
        key,
        item["name"],
        _manyfold() + "/models/" + key,
        (item.get("creator") or {}).get("name"),
        lic.get("licenseId"),
        description=item.get("caption"),
    )


def _mf_files(item):
    suffix = {
        "model/stl": ".stl",
        "application/sla": ".stl",
        "model/3mf": ".3mf",
        "application/vnd.ms-package.3dmanufacturing-3dmodel+xml": ".3mf",
    }
    for row in item["hasPart"]:
        name = row["name"]
        if not name.lower().endswith((".stl", ".3mf")):
            name += suffix.get(row.get("encodingFormat"), "")
        yield _mf_id(row), name, row.get("contentSize")


def _mf_download(base, url):
    # Treat the configured site as trusted, not links in its JSON. Disallow
    # origin changes and constrain requests to data paths on this model.
    dest = httpx.URL(urljoin(base + "/", url))
    raw = unquote(dest.path)
    if (
        not str(dest).startswith((base + "/raw/", base + "/model_files/"))
        or dest.userinfo
        or dest.query
        or dest.fragment
        or "\\" in raw
        or ".." in raw.split("/")
        or "%" in raw
    ):
        raise SourceError("Manyfold must serve files from the server address in Settings.")
    return str(dest)


async def _tree(client, repo):
    """Cache a small public inventory. Raw file links are pinned to the indexed commit."""
    existing = _tree_cache.get(repo)
    if existing and existing[0] > time.monotonic():
        return existing[1]
    tree = await _json(
        client, f"https://api.github.com/repos/{repo}/git/trees/HEAD", params={"recursive": 1}
    )
    sha = tree["sha"]
    if tree.get("truncated") or not re.fullmatch("[0-9a-f]{40}", sha):
        raise SourceError("The GitHub inventory is incomplete. Try again later.")
    images, results = {}, {}
    creator, license_name, tags = REPOS[repo]
    raw = f"https://raw.githubusercontent.com/{repo}/{sha}/"
    blobs = [i for i in tree["tree"] if i.get("mode", "").startswith("100")]
    for blob in blobs:
        path = blob["path"]
        if path.lower().endswith((".jpg", ".png", ".webp")) and blob["size"] < 2_500_000:
            folder = re.sub(r"/[^/]*[Ii]mages$", "", path.rpartition("/")[0])
            images.setdefault(folder, raw + quote(path))
    for blob in blobs:
        path = blob["path"]
        if not path.lower().endswith((".stl", ".3mf")) or not 0 < blob["size"] <= MAX_FILE:
            continue
        name = path.split("/")[-1]
        key = _github_id(repo, path)
        url = f"https://github.com/{repo}/blob/{sha}/" + quote(path)
        card = _model(
            "github",
            key,
            Path(name).stem.replace("_", " "),
            url,
            creator,
            license_name,
            images.get(path.rpartition("/")[0], ""),
            path,
        )
        card["files"] = _files([(blob["sha"], name, blob["size"])])
        terms = re.sub(r"[_/-]", " ", f"{tags} {creator} {path}".casefold())
        results[key] = card, raw + quote(path), terms
    _tree_cache[repo] = time.monotonic() + 3600, results
    return results


async def _github_catalog(client):
    inventories = await asyncio.gather(*(_tree(client, repo) for repo in REPOS), return_exceptions=True)
    catalog = {}
    for inventory in inventories:
        if isinstance(inventory, dict):
            catalog.update(inventory)
    if not catalog:
        raise SourceError("GitHub parts are temporarily unavailable. Check GitHub's public API limits.")
    return catalog


# Editorial selections only. Never substitute keyword matches for a site's picks.
_FEATURED = """query Featured($limit: Int) {
    searchPrints2(query: "", featured: true, ordering: latest, limit: $limit, offset: 0) {
        items {FIELDS}
    }
}""".replace("FIELDS", _FIELDS)

# ForgeSlice picks from the existing read-only indexes. Keep titles tied to the repo,
# with the current commit and file hash still resolved by the normal detail endpoint.
_GITHUB_PICKS = {
    "D3vil Design": ("K1 D3vil Burner Toolhead Cover V3 (D3D)", "FatBoy XY joint L"),
    "Voron Design": ("bottom panel template",),
    "NASA": (
        "Apollo 11 - Landing Site",
        "Mars 2020 5 inch wheel",
        "Hubble 25th medallion",
        "Asteroid 101955 Bennu",
        "Curiosity Landing Site",
        "Moon - Copernicus Crater",
        "Mars 2020 sample tube",
        "Gale Crater",
        "Hurricane Katrina",
        "Landsat 9",
        "Moon - Tycho",
        "Asteroid 433 Eros",
        "Chandra top",
        "Apollo 17 - Landing Site",
        "Mars - Spirit Landing Site",
    ),
}


def _github_picks(catalog):
    available = {
        (card["creator"], card["title"]): card for card, _, _ in catalog.values() if card.get("image")
    }
    groups = []
    for creator, titles in _GITHUB_PICKS.items():
        cards = [available[creator, title] for title in titles if (creator, title) in available]
        if cards:
            first = int(time.time() // 86400) % len(cards)
            groups.append(cards[first:] + cards[:first])
    picks = []
    while any(groups):
        for group in groups:
            if group:
                picks.append(group.pop(0))
    return picks


async def featured(provider: str) -> list[dict]:
    """Only listing metadata. File lookups and transfers always require a separate request."""
    if provider not in ("printables", "thingiverse", "github"):
        raise SourceError("This site has no featured feed.")
    async with _session(provider, 15) as client:
        if provider == "github":
            cards = _github_picks(await _github_catalog(client))
        else:
            if provider == "printables":
                data = await _printables(client, _FEATURED, limit=PAGE)
                rows = data["searchPrints2"]["items"]
            else:
                data = await _json(
                    client,
                    THING + "/featured/",
                    headers=_thing_headers(),
                    params={"return": "complete", "page": 1, "per_page": PAGE},
                )
                rows = data if isinstance(data, list) else data["hits"]
            cards = []
            for row in rows[:PAGE]:
                if not isinstance(row, dict):
                    continue
                if provider == "thingiverse":
                    row = row.get("thing") or row.get("item") or row
                if (
                    not isinstance(row, dict)
                    or not NUMBER.fullmatch(str(row.get("id", "")))
                    or not isinstance(row.get("name"), str)
                    or not row["name"].strip()
                    or any(row.get(f) for f in ("premium", "is_premium", "is_nsfw", "is_private"))
                ):
                    continue
                try:
                    cards.append(_print_card(row) if provider == "printables" else _thing_card(row))
                except (TypeError, AttributeError, ValueError):
                    continue
        fields = ("provider", "id", "title", "url", "creator", "license", "image")
        seen = set()
        result = []
        for card in cards:
            if card["id"] in seen or len(card["image"]) > 2048:
                continue
            seen.add(card["id"])
            result.append({field: card[field] for field in fields})
        if not result:
            raise SourceError("No featured models available from this catalog right now.")
        return result[:PAGE]


async def test_connection(provider):
    async with _session(provider, 15) as client:
        if provider == "manyfold":
            data = await _json(
                client,
                _manyfold() + "/models",
                headers=await _mf_headers(client),
                params={"page": 1, "per_page": 1},
            )
            if not isinstance(data, dict) or not isinstance(data.get("member"), list):
                raise SourceError(
                    "Manyfold did not return a model list. Check the server address and read access."
                )
        else:
            data = await _json(
                client,
                THING + "/search/cube/",
                headers=_thing_headers(),
                params={"type": "things", "page": 1, "per_page": 1},
            )
            if not isinstance(data, list) and not (
                isinstance(data, dict) and isinstance(data.get("hits"), list)
            ):
                raise SourceError("Check the Thingiverse app token.")


async def search(provider: str, q: str, page: int = 1) -> list[dict]:
    q = q.strip()
    if not 1 <= len(q) <= 128 or not 1 <= page <= 100:
        raise SourceError("Enter a search up to 128 characters.")
    offset = (page - 1) * PAGE
    async with _session(provider, 25) as client:
        if provider == "printables":
            data = await _printables(client, _SEARCH, q=q, limit=PAGE, offset=offset)
            return [_print_card(i) for i in data["searchPrints2"]["items"] if not i.get("premium")]
        if provider == "commons":
            pages = await _commons(
                client,
                dict(
                    generator="search",
                    gsrsearch=q + " filetype:3d",
                    gsrnamespace=6,
                    gsrlimit=PAGE,
                    gsroffset=offset,
                ),
            )
            return [p[0] for p in pages]
        if provider == "github":
            catalog = await _github_catalog(client)
            words = re.sub(r"[_/-]", " ", q.casefold()).split()
            found = [card for card, _, terms in catalog.values() if all(w in terms for w in words)]
            return found[offset : offset + PAGE]
        if provider == "thingiverse":
            if q in {".", ".."}:
                return []
            data = await _json(
                client,
                f"{THING}/search/{quote(q, safe='')}/",
                params={"type": "things", "page": page, "per_page": PAGE},
                headers=_thing_headers(),
            )
            return [_thing_card(i) for i in (data if isinstance(data, list) else data["hits"])[:PAGE]]
        headers = await _mf_headers(client)
        data = await _json(
            client, _manyfold() + "/models", headers=headers, params={"q": q, "page": page}
        )
        return [_mf_card(i) for i in data["member"]]


async def _lookup(client, provider, key):
    """Return the UI record plus private download metadata kept server side."""
    if len(key) > 360 or not key:
        raise SourceError("Invalid model ID.")
    if provider == "github":
        catalog = await _github_catalog(client)
        if key not in catalog:
            raise SourceError("Choose a file in the GitHub catalog. This file was not found.")
        card, raw, _ = catalog[key]
        return card, raw
    if provider == "manyfold":
        if not MF_ID.fullmatch(key):
            raise SourceError("Invalid Manyfold ID.")
        headers = await _mf_headers(client)
        item = await _json(client, f"{_manyfold()}/models/{key}", headers=headers)
        card = _mf_card(item)
        card["files"] = _files(_mf_files(item))
        return card, headers
    if provider == "commons":
        if NUMBER.fullmatch(key):
            params = {"pageids": key}
        elif key.startswith("File:") and key.lower().endswith(".stl") and "|" not in key:
            params = {"titles": key}
        else:
            raise SourceError("Invalid Wikimedia model ID.")
        results = await _commons(client, params)
        if not results:
            raise SourceError("No public STL was found on this Commons page.")
        card, url, name, size = results[0]
        card["files"] = _files([(card["id"], name, size)])
        return card, url
    if not NUMBER.fullmatch(key):
        raise SourceError("Invalid model ID.")
    if provider == "printables":
        item = (await _printables(client, _PRINT, id=key)).get("print")
        if not item or item.get("premium"):
            raise SourceError("This model is unavailable for direct import. Try the original site.")
        card = _print_card(item)
        card["files"] = _files((f["id"], f["name"], f.get("fileSize")) for f in item["stls"])
        return card, None
    headers = _thing_headers()
    url = f"{THING}/things/{key}"
    item, files = await asyncio.gather(
        _json(client, url, headers=headers), _json(client, url + "/files", headers=headers)
    )
    card = _thing_card(item)
    card["files"] = _files((f["id"], f["name"], f.get("size")) for f in files)
    return card, {str(f["id"]): f.get("download_url") for f in files}


async def detail(provider: str, model_id: str) -> dict:
    async with _session(provider, 30) as client:
        card, _ = await _lookup(client, provider, str(model_id))
        return card


_CDN = {
    "commons": {"upload.wikimedia.org"},
    "printables": {"files.printables.com", "media.printables.com"},
    "github": {"raw.githubusercontent.com"},
    "thingiverse": {
        "api.thingiverse.com",
        "cdn.thingiverse.com",
        "cdn2.thingiverse.com",
        "thingiverse-production-new.s3.amazonaws.com",
        "thingiverse-production-new.s3.us-east-1.amazonaws.com",
    },
}


async def _resolve(client, card, file_id, private):
    source, key = card["provider"], card["id"]
    if source == "manyfold":
        base = _manyfold() + "/models/" + key
        if not MF_ID.fullmatch(file_id):
            raise SourceError("Invalid file ID.")
        item = await _json(client, f"{base}/model_files/{file_id}", headers=private)
        return _mf_download(base, item["contentUrl"]), {
            k: v for k, v in private.items() if k != "Accept"
        }
    if source == "printables":
        result = (await _printables(client, _LINK, id=file_id, model=key))["getDownloadLink"]
        if not result or not result.get("ok") or not (result.get("output") or {}).get("link"):
            raise SourceError(
                "Printables needs verification. Open the original, download the file and upload it here."
            )
        return result["output"]["link"], {}
    if source == "thingiverse":
        if not NUMBER.fullmatch(file_id):
            raise SourceError("Invalid file ID.")
        url = private[file_id] or f"{THING}/files/{file_id}/download"
        url = _public_url(url, _CDN[source])
        return url, _thing_headers() if httpx.URL(url).host == "api.thingiverse.com" else {}
    return private, {}


async def _transfer(client, source, url, headers, file, target):
    for _ in range(4):
        if source != "manyfold":
            url = _public_url(url, _CDN[source])
        async with client.stream("GET", url, headers=headers) as response:
            if response.is_redirect and source != "manyfold" and response.headers.get("location"):
                url = urljoin(url, response.headers["location"])
                headers = {}  # Never forward API credentials to the CDN.
                continue
            _check_response(response)
            if int(response.headers.get("content-length", 0)) > MAX_FILE:
                raise SourceError("Select a file up to 80 MB.")
            if (
                response.headers.get("content-type", "")
                .lower()
                .startswith(("text/html", "application/json"))
            ):
                raise SourceError(
                    "The site returned a page instead of a model. Open the original to download."
                )
            # Preserve an existing destination and clean up partial downloads even on cancellation.
            with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                staging = Path(tmp) / "payload"
                size = 0
                digest = hashlib.sha1(f"blob {file['size']}\0".encode(), usedforsecurity=False)
                with staging.open("wb") as out:
                    async for chunk in response.aiter_bytes(65536):
                        size += len(chunk)
                        if size > MAX_FILE:
                            raise SourceError("Select a file up to 80 MB.")
                        if source == "github":
                            digest.update(chunk)
                        out.write(chunk)
                if not size:
                    raise SourceError("The download was empty.")
                if source == "github" and digest.hexdigest() != file["id"]:
                    raise SourceError("The file did not match GitHub's published copy.")
                staging.replace(target)
                return
    raise SourceError("The site redirected the download. Please open the original.")


async def download_with_detail(
    provider: str, model_id: str, file_id: str, target: Path
) -> tuple[dict, str]:
    async with _session(provider, 125) as client:
        card, private = await _lookup(client, provider, str(model_id))
        files = card["files"]
        selected = next((i for i in files if i["id"] == str(file_id)), None)
        if not file_id and len(files) == 1:
            selected = files[0]
        if not selected:
            raise SourceError("Choose a listed STL or 3MF file.")
        if selected["size"] > MAX_FILE:
            raise SourceError("Select a file up to 80 MB.")
        url, headers = await _resolve(client, card, selected["id"], private)
        await _transfer(client, provider, url, headers, selected, Path(target))
        return card, selected["name"]


async def download(provider: str, model_id: str, file_id: str, target: Path) -> str:
    return (await download_with_detail(provider, model_id, file_id, target))[1]
