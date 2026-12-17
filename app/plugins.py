"""Static inspection only. Plug-ins are opened by the operator inside the desktop."""

import asyncio
import hashlib
import os
import re
import ssl
import stat
import zipfile
import zlib
from functools import lru_cache
from pathlib import PurePosixPath

import httpx
from packaging.tags import compatible_tags, cpython_tags, parse_tag

from . import mesh, orca


@lru_cache
def interpreter():
    # Wheel ABI follows the embedded interpreter, which can differ from FastAPI's.
    path = orca.binary().parent / "lib/python/lib"
    versions = [
        match.groups()
        for child in path.glob("python3.*")
        if (match := re.fullmatch(r"python(3)\.(\d{1,2})", child.name)) and child.is_dir()
    ]
    if len(versions) != 1:
        return None
    return tuple(int(v) for v in versions[0])


@lru_cache
def supported(version):
    cp = "cp%d%d" % version
    return frozenset(cpython_tags(version, abis=[cp])) | frozenset(
        compatible_tags(version, interpreter=cp)
    )


def _wheel(path, version):
    try:
        mesh.check_archive_directory(path)
    except ValueError:
        raise ValueError("Choose an intact wheel with a small archive directory.") from None
    try:
        with zipfile.ZipFile(path) as z:
            seen = set()
            total = 0
            metadata = []
            for info in z.infolist():
                name = info.filename
                key = name.casefold()
                total += info.file_size
                if (
                    name.startswith("/")
                    or ".." in PurePosixPath(name).parts
                    or "\\" in name
                    or ":" in name
                    or key in seen
                    or info.flag_bits & 1
                    or stat.S_ISLNK(info.external_attr >> 16)
                    or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                    or total > 128 * 1024**2
                ):
                    raise ValueError("Unsupported wheel paths, compression or expanded size.")
                seen.add(key)
                if re.fullmatch(r"[^/]+\.dist-info/WHEEL", name):
                    metadata.append(info)
            if len(metadata) != 1 or metadata[0].file_size > 16384:
                raise ValueError("Missing or ambiguous wheel metadata.")
            headers = z.read(metadata[0]).decode("utf-8").splitlines()
            tags = set()
            for line in headers:
                if line.lower().startswith("tag:"):
                    raw = line[4:].strip()
                    if (
                        not re.fullmatch(
                            r"[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+){0,9}(?:-[a-zA-Z0-9_]+(?:\.[a-zA-Z0-9_]+){0,9}){2}",
                            raw,
                        )
                        or len(tags) > 256
                    ):
                        raise ValueError("Unsupported wheel tags.")
                    tags.update(parse_tag(raw))
            if not tags:
                raise ValueError("This wheel does not declare its platform.")
            if not version:
                raise ValueError("Could not identify Orca's embedded Python. Check the desktop build.")
            common = tags & supported(version)
            if not common:
                raise ValueError(
                    f"Wheel does not match Linux x86-64 and Orca Python {version[0]}.{version[1]}."
                )
            return str(sorted(common, key=str)[0])
    except (zipfile.BadZipFile, UnicodeError, OSError, RuntimeError, NotImplementedError, zlib.error):
        raise ValueError("Unable to read the wheel metadata.") from None


def inspect(path, name):
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,155}\.(py|whl)", name):
        raise ValueError("Choose a .py or .whl file with a simple filename.")
    size = path.stat().st_size
    if not 0 < size <= 32 * 1024**2:
        raise ValueError("Choose a nonempty plug-in up to 32 MB.")
    if re.search(
        r"_(?:win(?:_arm64|_x86_64)?|macosx(?:_arm64|_x86_64|_universal)?|linux_arm64)\.(?:py|whl)$",
        name,
        re.I,
    ):
        raise ValueError("This plug-in targets another system. Choose Linux x86-64 or universal.")
    version = interpreter()
    wheel = name.endswith(".whl")
    tag = _wheel(path, version) if wheel else None
    with path.open("rb") as f:
        if not wheel and b"\x00" in f.read(8192):
            raise ValueError("Expected Python source text.")
        f.seek(0)
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    return dict(
        name=name,
        size=size,
        sha256=digest,
        tag=tag,
        python=".".join(map(str, version)) if version else None,
    )


# Pinned upstream file, fetched only after explicit confirmation. Never import it.
MAKER_COMMIT = "5fb0a303aa81ec105d24446d5023e9cc5be56df8"
MAKER_NAME = "makerworld_tab.py"
MAKER_SHA = "2094dd5d05872f47af6e7248e8d87675bc82775226eabda4fc5c2f2a4561535c"


def maker_review():
    return {
        "name": MAKER_NAME,
        "version": "0.4.0",
        "sha256": MAKER_SHA,
        "source": f"https://github.com/Royrdan/orca-makerworld-tab/blob/{MAKER_COMMIT}/{MAKER_NAME}",
    }


async def maker_download(path, expected):
    if expected != MAKER_SHA:
        raise ValueError("Review this version of MakerWorld Tab first.")
    url = f"https://raw.githubusercontent.com/Royrdan/orca-makerworld-tab/{MAKER_COMMIT}/{MAKER_NAME}"
    try:
        async with (
            asyncio.timeout(20),
            httpx.AsyncClient(
                proxy=os.getenv("FORGESLICE_CATALOG_PROXY") or None,
                verify=ssl.create_default_context(),
                trust_env=False,
                follow_redirects=False,
            ) as client,
            client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response,
        ):
            response.raise_for_status()
            data = bytearray()
            async for block in response.aiter_raw(32768):
                data.extend(block)
                if len(data) > 256 * 1024:
                    raise ValueError("Unexpected file size for MakerWorld Tab.")
    except (TimeoutError, httpx.HTTPError):
        raise ValueError("Could not download MakerWorld Tab from GitHub. Try again later.") from None
    if hashlib.sha256(data).hexdigest() != MAKER_SHA:
        raise ValueError("MakerWorld Tab did not match the reviewed file. Nothing was copied.")
    path.write_bytes(data)
