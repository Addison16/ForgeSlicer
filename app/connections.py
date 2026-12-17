"""Per-request catalog settings. Stored overrides replace a complete credential set."""

import hashlib
import hmac
import json
import os
import re
import secrets
from contextlib import contextmanager
from contextvars import ContextVar
from ipaddress import ip_address

import httpx

from . import store

_KEYS = {
    "manyfold": ("MANYFOLD_URL", "MANYFOLD_TOKEN", "MANYFOLD_CLIENT_ID", "MANYFOLD_CLIENT_SECRET"),
    "thingiverse": ("THINGIVERSE_TOKEN",),
}
_active = ContextVar("catalog_settings", default=None)


def _docker(provider):
    return {k: os.getenv(k, "").strip() for k in _KEYS[provider]}


@contextmanager
def use(provider=None, candidate=None):
    # One snapshot for an entire search, detail or download. An edit in another
    # tab must not switch hosts between getting a token and downloading a file.
    values = {}
    for item in store.records("connections"):
        key = item["id"]
        if key in _KEYS:
            values.update({k: item["values"].get(k, "") for k in _KEYS[key]})
    if provider is not None:
        values.update({k: candidate.get(k, "") for k in _KEYS[provider]})
    token = _active.set(values)
    try:
        yield
    finally:
        _active.reset(token)


def env(key):
    active = _active.get()
    if active is not None and key in active:
        return active[key]
    return os.getenv(key, "").strip()


_scope_key = secrets.token_bytes(32)


class CatalogChanged(ValueError):
    pass


def manyfold_identity():
    """Private cache binding across restarts. Never send this digest to a client."""
    return hashlib.sha256(json.dumps([env(k) for k in _KEYS["manyfold"]]).encode()).hexdigest()


def manyfold_scope(expected=""):
    """Opaque identity for this process, server and access grant."""
    current = hmac.digest(_scope_key, manyfold_identity().encode(), "sha256").hex()[:32]
    if expected and expected != current:
        raise CatalogChanged("The Manyfold connection changed. Rescan the library.")
    return current


def address(value):
    error = "Enter a Manyfold server URL without a password, query or fragment."
    if not value or len(value) > 2048 or re.search(r"[\s\\?#@\x00-\x1f\x7f]", value):
        raise ValueError(error)
    if "://" not in value:
        value = "http://" + value
    try:
        url = httpx.URL(value)
    except (ValueError, httpx.InvalidURL):
        raise ValueError(error) from None
    if (
        url.scheme not in ("http", "https")
        or not url.host
        or url.userinfo
        or url.port == 0
        or (url.port and url.port > 65535)
        or not re.fullmatch(r"[a-zA-Z0-9/_.~-]*", url.path)
    ):
        raise ValueError(error)
    try:
        addr = ip_address(url.host)
    except ValueError:
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", url.host):
            raise ValueError(error) from None
    else:
        if addr.is_link_local or addr.is_multicast or addr.is_unspecified:
            raise ValueError(error)
    base = str(url).rstrip("/")
    for suffix in ("/api", "/models"):
        if base.endswith(suffix):
            return base.removesuffix(suffix)
    return base


def _mode(values):
    if values.get("MANYFOLD_TOKEN") or values.get("THINGIVERSE_TOKEN"):
        return "token"
    if values.get("MANYFOLD_CLIENT_ID") and values.get("MANYFOLD_CLIENT_SECRET"):
        return "oauth"
    return "public"


def public(provider):
    stored = store.get("connections", provider)
    values = stored["values"] if stored else _docker(provider)
    base = values.get("MANYFOLD_URL", "")
    if base:
        try:
            base = address(base)
        except ValueError:
            base = ""  # Never echo an invalid environment URL containing credentials.
    return dict(
        url=base,
        auth=_mode(values),
        saved=bool(stored),
        docker=bool(_docker(provider)[_KEYS[provider][0]]),
    )


def candidate(provider, payload):
    if not isinstance(payload, dict) or payload.keys() - {
        "url",
        "auth",
        "token",
        "client_id",
        "client_secret",
    }:
        raise ValueError("Check connection settings.")
    if any(
        not isinstance(v, str) or len(v) > 8192 or re.search(r"[\x00-\x1f\x7f]", v)
        for v in payload.values()
    ):
        raise ValueError("Check the address and credentials.")
    fields = {k: v.strip() for k, v in payload.items()}
    mode = fields.get("auth", "public")
    base = address(fields.get("url", "")) if provider == "manyfold" else ""
    values = {"MANYFOLD_URL": base} if provider == "manyfold" else {}
    if mode == "keep":
        row = store.get("connections", provider)
        old = row["values"] if row else _docker(provider)
        if provider == "manyfold" and old.get("MANYFOLD_URL", "").rstrip("/") != base:
            raise ValueError(
                "The server changed. Choose public access or re-enter credentials for this address."
            )
        if _mode(old) == "public":
            raise ValueError("Enter your credentials first.")
        return old
    if mode == "token":
        key = fields.get("token", "")
        if not re.fullmatch(r"[!-~]+", key):
            raise ValueError("Enter a valid access token.")
        values[provider.upper() + "_TOKEN"] = key
    elif mode == "oauth" and provider == "manyfold":
        if not fields.get("client_id") or not fields.get("client_secret"):
            raise ValueError("Enter the OAuth client ID and secret.")
        values.update(
            MANYFOLD_CLIENT_ID=fields["client_id"], MANYFOLD_CLIENT_SECRET=fields["client_secret"]
        )
    elif mode != "public" or provider != "manyfold":
        raise ValueError("Choose a supported connection method.")
    return values
