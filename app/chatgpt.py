"""Sign in with ChatGPT for a personal ForgeSlice server.

https://developers.openai.com/siwc/token-sharing-open-source/sign-in
Only a one-use authorization code passes through the phone. The API never
returns saved tokens, PKCE verifiers or the contents of a provider error.
"""

import asyncio
import base64
import hashlib
import math
import os
import re
import secrets
import time
import uuid
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken

from . import store

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
_DYNAMIC = "dynamic_agent_client"
_REQUIRED = {"resource.invoke", "chatgpt.tokens.use.direct"}
_SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
_CLIENT = re.compile(r"[A-Za-z0-9_-]{4,200}")
_EXPIRED = "Sign-in expired or came from a different browser. Start again in ForgeSlice."
_RECONNECT = "Reconnect ChatGPT and allow plan access in AI print monitoring."
_UNAVAILABLE = "Could not verify ChatGPT sign-in. Check the server connection and try again."
_pending = {}
# One server process per volume. Never race a rotating refresh token with another
# refresh, a reconnect or a disconnect.
_lock = asyncio.Lock()


class Problem(ValueError):
    """A safe message for Live and the settings sheet."""


def _cipher(create=False):
    path = store.DATA / "monitor.key"
    if create and not path.exists():
        with path.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(Fernet.generate_key())
    return Fernet(path.read_bytes())


def seal(value):
    return _cipher(True).encrypt(value.encode()).decode()


def unseal(value):
    try:
        return _cipher().decrypt(value.encode()).decode()
    except (OSError, InvalidToken, ValueError):
        raise Problem("Saved credentials unavailable. Reconnect this service.") from None


def _registration():
    """Optional, explicitly registered HTTPS callback. Never trust a browser-supplied origin."""
    client = os.getenv("CHATGPT_PLAN_CLIENT_ID", "").strip()
    origin = os.getenv("FORGESLICE_PUBLIC_URL", "").strip().rstrip("/")
    if (
        client != _DYNAMIC
        and _CLIENT.fullmatch(client)
        and re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?", origin)
    ):
        return client, origin
    return "", ""


def _enabled(account):
    return bool(
        account
        and account.get("access")
        and not account.get("blocked")
        and _REQUIRED.issubset(account["scopes"])
        and (account["expires"] > time.time() + 60 or account.get("refresh"))
    )


def accounts():
    return [
        dict(
            id=a["id"],
            label=a["label"],
            connected=_enabled(a),
            saved=bool(a.get("access")),
            web=a["web"],
        )
        for a in store.records("chatgpt")
    ]


def require(key):
    row = store.get("chatgpt", key)
    if not _enabled(row):
        raise Problem(_RECONNECT)
    return row


def begin(session, origin, account=""):
    old = store.get("chatgpt", account) if account else None
    if account and not old:
        raise Problem(_EXPIRED)
    registered, site = _registration()
    web = old["web"] if old else bool(site and site == origin)
    if web and (not site or site != origin or old and old["client"] != registered):
        raise Problem("Open ForgeSlice at its registered HTTPS address to reconnect this account.")
    local = bool(re.fullmatch(r"http://127\.0\.0\.1(?::[0-9]{1,5})?", origin))
    redirect = (site if web else origin if local else "http://127.0.0.1:1455") + "/auth/callback"
    client = old["client"] if old else registered if web else _DYNAMIC
    host = store.get("monitor", "host") or store.put(
        "monitor", {"id": "host", "value": "urn:uuid:" + str(uuid.uuid4())}
    )
    state, nonce, verifier = (secrets.token_urlsafe(n) for n in (32, 32, 48))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    fields = dict(
        client_id=client,
        response_type="code",
        scope=_SCOPE,
        resource=RESOURCE,
        ext_agent_host_id=host["value"],
        redirect_uri=redirect,
        nonce=nonce,
        state=state,
        code_challenge=challenge,
        code_challenge_method="S256",
    )
    if client == _DYNAMIC:
        fields["agent_name_hint"] = "ForgeSlice"
    elif old and old.get("access") and not _REQUIRED.issubset(old["scopes"]):
        fields["prompt"] = "consent"
    for key, item in list(_pending.items()):
        if item["expires"] <= time.monotonic():
            _pending.pop(key)
    _pending[session] = dict(
        state=state,
        nonce=nonce,
        verifier=verifier,
        redirect=redirect,
        client=client,
        account=account,
        web=web,
        expires=time.monotonic() + 600,
    )
    return dict(url=ISSUER + "/api/accounts/authorize?" + urlencode(fields), paste=not (web or local))


async def _request(url, form=None):
    if not isinstance(url, str) or not url.startswith(ISSUER + "/"):
        raise Problem(_UNAVAILABLE)
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=12) as client:
        return await client.request("POST" if form else "GET", url, data=form)


async def _metadata():
    r = await _request(ISSUER + "/.well-known/openid-configuration")
    r.raise_for_status()
    doc = r.json()
    if doc["issuer"] != ISSUER:
        raise Problem(_UNAVAILABLE)
    return doc


async def _identity(token, client, nonce=None):
    keys = await _request((await _metadata())["jwks_uri"])
    keys.raise_for_status()
    kid = jwt.get_unverified_header(token)["kid"]
    key = jwt.PyJWKSet.from_dict(keys.json())[kid]
    if key.key_type != "RSA" or key.public_key_use not in (None, "sig") or key.algorithm_name != "RS256":
        raise Problem(_EXPIRED)
    claims = jwt.decode(
        token,
        key.key,
        algorithms=["RS256"],
        issuer=ISSUER,
        audience=client,
        options={"require": ["exp", "sub", "iss", "aud"]},
    )
    multi = isinstance(claims["aud"], list) and len(claims["aud"]) > 1
    if (
        not claims["sub"]
        or (nonce and claims.get("nonce") != nonce)
        or (multi or "azp" in claims)
        and claims.get("azp") != client
    ):
        raise Problem(_EXPIRED)
    return claims


async def _grant(row, form, nonce=None):
    r = await _request(
        ISSUER + "/api/accounts/oauth/token", dict(form, client_id=row["client"], resource=RESOURCE)
    )
    if r.status_code in (400, 401):
        if not nonce:
            store.put("chatgpt", dict(row, blocked=True))
        raise Problem(_RECONNECT if not nonce else _EXPIRED)
    r.raise_for_status()
    data = r.json()
    expires = data["expires_in"]
    if (
        data["token_type"].lower() != "bearer"
        or not data["access_token"]
        or not math.isfinite(expires)
        or expires <= 0
    ):
        raise Problem(_UNAVAILABLE)
    updated = dict(row, access=seal(data["access_token"]), expires=time.time() + expires, blocked=False)
    if nonce or data.get("id_token"):
        claims = await _identity(data["id_token"], row["client"], nonce)
        if row.get("subject") and claims["sub"] != row["subject"]:
            raise Problem("A different ChatGPT account answered. Connect it separately.")
        label = claims.get("email") or "ChatGPT"
        updated.update(
            subject=claims["sub"], identity=seal(data["id_token"]), label=f"{label} · {row['id'][-5:]}"
        )
    if data.get("refresh_token") or nonce:
        updated["refresh"] = seal(data["refresh_token"]) if data.get("refresh_token") else ""
    if nonce or "scope" in data:
        updated["scopes"] = data.get("scope", "").split()
    return updated


async def finish(session, address, session_valid):
    attempt = _pending.get(session)
    if not attempt or attempt["expires"] <= time.monotonic():
        raise Problem(_EXPIRED)
    try:
        if address.startswith("127.0.0.1:"):
            address = "http://" + address
        url = urlsplit(address)
        fields = parse_qs(url.query, keep_blank_values=True, max_num_fields=20)
        if (
            url.fragment
            or address.split("?")[0] != attempt["redirect"]
            or fields.get("state") != [attempt["state"]]
        ):
            raise Problem("Paste the complete return address from this sign-in.")
        _pending.pop(session)
        if "error" in fields:
            raise Problem("ChatGPT sign-in cancelled. Your settings are unchanged.")
        client = attempt["client"]
        returned = fields.get("client_id", [client])
        if (
            len(returned) != 1
            or not _CLIENT.fullmatch(returned[0])
            or returned[0] == _DYNAMIC
            or client != _DYNAMIC
            and client != returned[0]
            or len(fields.get("code", [])) != 1
            or not fields["code"][0]
        ):
            raise Problem(_EXPIRED)
        async with _lock, asyncio.timeout(30):
            row = store.get("chatgpt", attempt["account"]) if attempt["account"] else None
            if attempt["account"] and not row:
                raise Problem(_EXPIRED)
            row = row or dict(id=secrets.token_hex(10), client=returned[0], web=attempt["web"])
            updated = await _grant(
                row,
                dict(
                    grant_type="authorization_code",
                    code=fields["code"][0],
                    code_verifier=attempt["verifier"],
                    redirect_uri=attempt["redirect"],
                ),
                attempt["nonce"],
            )
            if not session_valid():
                raise Problem(_EXPIRED)
            if (
                not attempt["web"]
                and not attempt["account"]
                and any(a["client"] == updated["client"] for a in store.records("chatgpt"))
            ):
                raise Problem("Choose the saved account and reconnect it.")
            welcome = _enabled(updated) and not row.get("welcomed")
            store.put("chatgpt", dict(updated, welcomed=bool(row.get("welcomed") or welcome)))
            return dict(account=updated["id"], welcome=welcome, accounts=accounts())
    except Problem:
        raise
    except Exception:
        raise Problem(_UNAVAILABLE) from None


async def access(key):
    try:
        async with _lock, asyncio.timeout(30):
            row = require(key)
            if row["expires"] <= time.time() + 60:
                row = await _grant(
                    row, dict(grant_type="refresh_token", refresh_token=unseal(row["refresh"]))
                )
                store.put("chatgpt", row)
                require(key)
            return unseal(row["access"])
    except Problem:
        raise
    except Exception:
        raise Problem(_UNAVAILABLE) from None


async def disconnect(key):
    async with _lock:
        row = store.get("chatgpt", key)
        if not row:
            raise Problem(_EXPIRED)
        for session, attempt in list(_pending.items()):
            if attempt["account"] == key:
                _pending.pop(session)
        # Stop new requests immediately. Retain only the registration for future sign-ins.
        store.put(
            "chatgpt",
            {k: row[k] for k in ("id", "created", "client", "subject", "label", "web", "welcomed")},
        )
        if not row.get("refresh"):
            return True
        for delay in (0, 0.5):
            await asyncio.sleep(delay)
            try:
                async with asyncio.timeout(8):
                    endpoint = (await _metadata())["revocation_endpoint"]
                    r = await _request(
                        endpoint,
                        dict(
                            token=unseal(row["refresh"]),
                            token_type_hint="refresh_token",
                            client_id=row["client"],
                        ),
                    )
                    if r.status_code < 500:
                        return r.status_code == 200
            except Exception:
                pass
        return False
