"""User-selected Nexprint downloads. No ELEGOO credentials or server-side web requests."""

import hashlib
import os
import re
import stat
import struct
import time
import zipfile
import zlib
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import mesh

LIMIT = 80 * 1024 * 1024
MODELS = (".stl", ".3mf")
STALE = "Download changed or is still being written. Refresh the inbox and try again."


def model_link(value):
    """Keep a public model reference only. Drop sharing codes and tracking data."""
    if not value:
        return ""
    error = "Paste a Nexprint model link or leave the source blank."
    if len(value) > 2048 or "\\" in value or any(ord(c) <= 32 for c in value):
        raise ValueError(error)
    try:
        url = urlsplit(value)
    except ValueError:
        raise ValueError(error) from None
    match = re.fullmatch(r"/(?:[A-Za-z]{2}(?:-[A-Za-z]{2})?/)?models/([A-Za-z0-9_-]{1,64})/?", url.path)
    if (
        url.scheme != "https"
        or url.netloc.lower() not in ("nexprint.com", "www.nexprint.com")
        or not match
    ):
        raise ValueError(error)
    profile = parse_qs(url.query).get("printConfigId", [""])[0]
    suffix = "?printConfigId=" + profile if re.fullmatch("[0-9]{1,32}", profile) else ""
    return "https://www.nexprint.com/en/models/" + match[1] + suffix


def configured():
    return bool(os.getenv("NEXPRINT_INBOX", "").strip())


def _folder():
    root = Path(os.getenv("NEXPRINT_INBOX", "").strip())
    if not root.is_absolute() or root.resolve() == Path("/"):
        raise ValueError("Set up a dedicated Nexprint inbox on the server first.")
    return root


def _key(name, st):
    identity = (name, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    return hashlib.sha256(repr(identity).encode()).hexdigest()


def _listed(fd, extensions):
    files = []
    with os.scandir(fd) as scan:
        for entry in scan:
            name = entry.name
            if name.startswith(".") or not name.lower().endswith(extensions):
                continue
            try:
                st = entry.stat(follow_symlinks=False)
                name.encode("utf-8")
            except (OSError, UnicodeError):
                continue
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_nlink != 1
                or not 0 < st.st_size <= LIMIT
                or time.time() - st.st_mtime < 3
            ):
                continue
            files.append(dict(id=_key(name, st), name=name, size=st.st_size, modified=st.st_mtime))
    return sorted(files, key=lambda f: f["modified"], reverse=True)[:60]


def inbox(key="", target=None, *, folder=None, extensions=(*MODELS, ".zip")):
    """Only read completed regular files in the root. Never trust a client path."""
    try:
        fd = os.open(folder or _folder(), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            files = _listed(fd, extensions)
            if target is None:
                return files
            match = next((row for row in files if row["id"] == key), None)
            if not match:
                raise ValueError(STALE)
            name = match["name"]
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as src:

                def verify():
                    st = os.fstat(src.fileno())
                    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or _key(name, st) != key:
                        raise ValueError(STALE)

                verify()
                _copy(src, target, match["size"])
                verify()
            return name
        finally:
            os.close(fd)
    except OSError:
        raise ValueError("Cannot read the shared folder. Check folder access or use Files.") from None


def _copy(src, target, size):
    written = 0
    with target.open("xb") as out:
        while block := src.read(1024 * 1024):
            written += len(block)
            if written > size or written > LIMIT:
                raise ValueError("Model exceeded the expected file size.")
            out.write(block)
    if written != size:
        raise ValueError(STALE)


def select(path, name, choice=""):
    """List bundled designs or stream one STL/3MF to a fixed staging path."""
    if name.lower().endswith(MODELS):
        if choice:
            raise ValueError("This download is a single model.")
        return path, name
    if not name.lower().endswith(".zip"):
        raise ValueError("Choose an STL, 3MF or model ZIP.")
    try:
        mesh.check_archive_directory(path)
        archive = zipfile.ZipFile(path)
    except (OSError, ValueError, zipfile.BadZipFile, struct.error, NotImplementedError):
        raise ValueError("Choose an intact model ZIP with a small directory.") from None
    with archive:
        parts = []
        for ix, entry in enumerate(archive.infolist()):
            filename = entry.filename
            kind = stat.S_IFMT(entry.external_attr >> 16)
            if (
                not filename.lower().endswith(MODELS)
                or kind not in (0, stat.S_IFREG)
                or filename.startswith("/")
                or "\\" in filename
                or any(p.startswith(".") or p in ("", "__MACOSX") for p in filename.split("/"))
                or len(filename) > 320
                or entry.flag_bits & 1
                or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                or not 0 < entry.file_size <= min(LIMIT, entry.compress_size * 300)
            ):
                continue
            parts.append((ix, entry))
        if not 1 <= len(parts) <= 100:
            raise ValueError("Use a ZIP with 1–100 supported models or pick a single STL or 3MF.")
        if not choice and len(parts) > 1:
            return None, [
                {"id": str(ix), "name": entry.filename, "size": entry.file_size} for ix, entry in parts
            ]
        selected = next((e for ix, e in parts if str(ix) == choice), None) if choice else parts[0][1]
        if selected is None:
            raise ValueError("Choose a listed model in the ZIP.")
        dest = path.with_name("part")
        try:
            with archive.open(selected) as src:
                _copy(src, dest, selected.file_size)
        except (RuntimeError, zipfile.BadZipFile, EOFError, zlib.error, NotImplementedError):
            raise ValueError("That model is damaged or encrypted. Choose a different file.") from None
        return dest, Path(selected.filename).name
