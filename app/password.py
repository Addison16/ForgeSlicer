"""Workshop password storage and interactive recovery in the web container."""

import hashlib
import hmac
import json
import os
import secrets
import sys
import time
from dataclasses import dataclass, field
from getpass import getpass

from . import store


def derive(password, salt):
    return hashlib.scrypt(
        password.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=3, dklen=32, maxmem=64 * 1024**2
    ).hex()


@dataclass(frozen=True)
class Credential:
    mode: str
    key: str = field(repr=False)
    salt: str = field(default="", repr=False)

    def matches(self, value):
        candidate = derive(value, self.salt) if self.mode == "password" else value
        return bool(self.key) and secrets.compare_digest(self.key.encode(), candidate.encode())

    def session_id(self, token):
        # Preserve the original HMAC for browsers signed in before the upgrade.
        return hmac.new(self.key.encode(), token.encode(), hashlib.sha256).hexdigest()


def current():
    configured = os.getenv("FORGESLICE_PASSWORD")
    if configured:
        if len(configured) < 12:
            raise RuntimeError("Set FORGESLICE_PASSWORD to 12 or more characters.")
        return Credential("managed", configured)
    saved = store.get("auth", "password")
    if saved is not None:
        return Credential("password", saved["scrypt"], saved["salt"])
    legacy = store.DATA / "access-key"
    if legacy.exists():
        return Credential("legacy", legacy.read_text().strip())
    path = store.DATA / "setup-code"
    return Credential("setup", path.read_text().strip() if path.exists() else "")


def initialize():
    # Fresh installs must prove access to the server before a phone can claim it.
    path = store.DATA / "setup-code"
    if current().mode == "setup" and not path.exists():
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(f"{secrets.randbelow(10**10):010d}\n")


def replace(expected, password):
    if expected.mode == "managed":
        raise ValueError("Change FORGESLICE_PASSWORD in the web container settings.")
    if not 12 <= len(password) <= 512 or not password.strip():
        raise ValueError("Choose a password with 12 to 512 characters.")
    if expected.mode == "legacy" and expected.matches(password):
        raise ValueError("Choose a new password instead of the old sign-in key.")
    salt = secrets.token_hex(16)
    saved = {"id": "password", "salt": salt, "scrypt": derive(password, salt)}
    with store.database() as conn:
        # Serialize console resets with browser changes, including first setup.
        conn.execute("BEGIN IMMEDIATE")
        if current() != expected:
            raise ValueError("Sign-in settings changed. Refresh and sign in again.")
        conn.execute(
            "INSERT OR REPLACE INTO items VALUES ('auth','password',?,?)",
            (time.time(), json.dumps(saved)),
        )
        conn.execute("DELETE FROM items WHERE kind='sessions'")
    # The verifier takes precedence even if interrupted during cleanup.
    for name in ("access-key", "setup-code"):
        (store.DATA / name).unlink(missing_ok=True)
    return Credential("password", saved["scrypt"], salt)


def main():
    if not sys.stdin.isatty():
        raise SystemExit("Use an interactive terminal in the ForgeSlice web container.")
    if not (store.DATA / "forge.db").is_file():
        raise SystemExit("Run this in the web container after ForgeSlice starts.")
    credential = current()
    if credential.mode == "managed":
        raise SystemExit("Change FORGESLICE_PASSWORD in the web container settings and recreate it.")
    print("This changes the workshop password and signs out all browsers.")
    password = getpass("New password (at least 12 characters): ")
    if password != getpass("Repeat password: "):
        raise SystemExit("Passwords did not match. Nothing changed.")
    try:
        replace(credential, password)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    print("Password saved. Sign in again on your phone.")


if __name__ == "__main__":
    main()
