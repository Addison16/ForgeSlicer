"""Single-operator, local SQLite document store. Each change commits immediately."""

import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("FORGESLICE_DATA", ROOT / "data")).resolve()
MODELS, JOBS, PROFILES = [DATA / x for x in ("models", "jobs", "profiles")]


@contextmanager
def database(timeout=10):
    conn = sqlite3.connect(DATA / "forge.db", timeout=timeout)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init():
    for directory in (DATA, MODELS, JOBS, PROFILES):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with database() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE IF NOT EXISTS bug_log (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS items (kind TEXT, id TEXT, created REAL, body TEXT, PRIMARY KEY(kind,id))"
        )


def get(kind, key):
    with database() as conn:
        row = conn.execute("SELECT body FROM items WHERE kind=? AND id=?", (kind, key)).fetchone()
    return json.loads(row[0]) if row else None


def records(kind):
    with database() as conn:
        return [
            json.loads(row[0])
            for row in conn.execute("SELECT body FROM items WHERE kind=? ORDER BY created DESC", (kind,))
        ]


def put(kind, obj):
    obj = dict(obj)
    obj.setdefault("id", secrets.token_hex(10))
    obj.setdefault("created", time.time())
    with database() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO items VALUES (?,?,?,?)",
            (kind, obj["id"], obj["created"], json.dumps(obj, allow_nan=False)),
        )
    return obj


def remove(kind, key):
    with database() as conn:
        conn.execute("DELETE FROM items WHERE kind=? AND id=?", (kind, key))
