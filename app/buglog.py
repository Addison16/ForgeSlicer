"""Bounded local diagnostics. No exception text, request data or device identifiers."""

import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from ipaddress import ip_address
from urllib.parse import urlsplit

from . import __version__, store

LIMIT = 200
_STAGES = {
    "Preflight",
    "Upload",
    "Verification",
    "File check",
    "Readiness",
    "Start",
    "Slicing",
    "Model import",
    "Slice request",
    "Printer control",
    "Server",
    "Phone",
}
_REASONS = {
    "ConnectError",
    "ConnectTimeout",
    "ReadTimeout",
    "WriteTimeout",
    "PoolTimeout",
    "RemoteProtocolError",
    "ReadError",
    "WriteError",
    "TimeoutError",
    "OSError",
    "PrinterError",
    "StartBlocked",
    "ValueError",
    "HTTP",
    "Short read",
    "Invalid range",
    "File changed",
    "Checksum mismatch",
    "Invalid length",
    "Not ready",
    "Lost reply",
    "Script error",
    "Lost transfer reply",
    "Rejected",
    "Worker stopped",
}
_METRICS = {"status", "bytes", "total", "offset", "block", "attempt", "ms", "exit", "line"}


def route(url):
    """Describe only the configured destination type and port."""
    target = urlsplit(url)
    try:
        address = ip_address(target.hostname)
        kind = "LAN IP" if address.is_private and not address.is_loopback else "IP"
    except ValueError:
        kind = "Hostname"
    return {"route": kind, "port": target.port or (443 if target.scheme == "https" else 80)}


def record(stage, outcome="Failed", *, error=None, reason="", transfer=None, **metrics):
    if stage not in _STAGES or outcome not in {"Failed", "Retry", "OK", "Checking"}:
        return
    event = {"at": time.time(), "version": __version__, "stage": stage, "result": outcome}
    if error is not None:
        reason = getattr(error, "reason", "") or type(error).__name__
        if status := getattr(error, "http_status", None):
            metrics["status"] = status
    if reason:
        event["reason"] = (
            reason if isinstance(reason, str) and reason in _REASONS else "Unexpected error"
        )
    if transfer:
        event.update(transfer.destination, ref=transfer.ref)
    event.update({k: v for k, v in metrics.items() if k in _METRICS and type(v) is int})
    # Keep disk contention brief and logging failures independent of printer actions.
    try:
        with store.database(timeout=0.05) as db:
            db.execute("INSERT INTO bug_log(body) VALUES (?)", (json.dumps(event),))
            db.execute("DELETE FROM bug_log WHERE id <= (SELECT max(id) FROM bug_log) - ?", (LIMIT,))
    except sqlite3.Error:
        pass


def recent():
    with store.database() as db:
        return [
            json.loads(row[0])
            for row in db.execute("SELECT body FROM bug_log ORDER BY id DESC LIMIT ?", (LIMIT,))
        ]


def clear():
    with store.database() as db:
        db.execute("DELETE FROM bug_log")


class Transfer:
    def __init__(self, url, *, enabled=True):
        self.destination = route(url)
        self.ref = secrets.token_hex(4)
        self.enabled = enabled
        self.stage = "Preflight"
        self.metrics = {}
        self.since = time.monotonic()
        self.notice = ""

    def log(self, outcome, **details):
        self.notice = outcome if outcome in ("Retry", "Checking") else ""
        if self.enabled:
            record(
                self.stage,
                outcome,
                transfer=self,
                ms=int(1000 * (time.monotonic() - self.since)),
                **(self.metrics | details),
            )

    @contextmanager
    def step(self, stage):
        self.since = time.monotonic()
        self.stage = stage
        self.notice = ""
        self.metrics = {}
        try:
            yield
        except Exception as exc:
            self.log("Failed", error=exc)
            raise
        else:
            self.log("OK")
