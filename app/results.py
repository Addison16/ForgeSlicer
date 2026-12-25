"""Print outcomes for sent jobs, read from each printer's Moonraker history.

Only reads. Every transfer has its own filename, so a history entry can match one
transfer at most. A file started again from Fluidd adds another print to it.
"""

import asyncio
import logging
import time

from . import bambu, store, updates
from .printer import PrinterError

LOG = logging.getLogger(__name__)
ACTIVE, IDLE = 10, 60  # Seconds between checks with and without an expected result.
PAGE, PAGES = 100, 5
KEEP = 20  # Prints saved for one transfer.
EXPECT = 24 * 3600


def merge(event: dict, rows: list[dict]) -> bool:
    """Record matching prints, newest first. Returns True if anything changed."""
    before = event.get("prints", [])
    saved = {(p["id"], p["started"]): p for p in before}
    for row in rows:
        if row["filename"] == event.get("filename"):
            saved[row["id"], row["started"]] = {k: v for k, v in row.items() if k != "filename"}
    prints = sorted(saved.values(), key=lambda p: p["started"], reverse=True)[:KEEP]
    if prints == before:
        return False
    event["prints"] = prints
    if event["state"] in ("unconfirmed", "start unconfirmed"):
        event["state"] = "started"  # The printer has a record of this exact file.
    return True


def _events(jobs, printer_id):
    for job in jobs:
        for event in job.get("history", []):
            if event.get("printer") == printer_id and event.get("filename"):
                yield job, event


def expecting(jobs: list[dict], printer_id: str) -> bool:
    """A print is running, or one that was started recently has no result yet."""
    for _, event in _events(jobs, printer_id):
        prints = event.get("prints")
        if prints and prints[0]["status"] == "printing":
            return True
        if (
            not prints
            and event["state"] in ("started", "start unconfirmed")
            and time.time() - event.get("at", 0) < EXPECT
        ):
            return True
    return False


async def sync(printer_id: str, client, locks, *, deep=False):
    """Save new results for one printer. A deep read also recovers older prints."""
    jobs = await asyncio.to_thread(store.records, "jobs")
    wanted = {event["filename"]: job["id"] for job, event in _events(jobs, printer_id)}
    if not wanted:
        return
    rows = []
    for page in range(PAGES if deep else 1):
        batch = await client.history(PAGE, page * PAGE)
        rows += [row for row in batch if row["filename"] in wanted]
        if len(batch) < PAGE:
            break
    for key in {wanted[row["filename"]] for row in rows}:
        # A transfer holds this lock and saves its own copy of the job.
        async with locks["j" + key]:
            job = store.get("jobs", key)
            if job and any([merge(event, rows) for event in job["history"]]):
                store.put("jobs", job)


class Recorder:
    def __init__(self, locks, connect):
        self.locks, self.connect = locks, connect
        self.wake = asyncio.Event()
        self.current = set()  # Printers read since they last connected.

    async def _printer(self, config):
        key = (config["id"], config.get("revision"))
        try:
            async with asyncio.timeout(60):
                await sync(config["id"], self.connect(config), self.locks, deep=key not in self.current)
            self.current.add(key)
        except (PrinterError, TimeoutError):
            self.current.discard(key)  # Offline, or Moonraker has no history component.
        except Exception:
            self.current.discard(key)
            LOG.exception("Could not record print results")

    async def run(self):
        while True:
            self.wake.clear()
            delay = IDLE
            try:
                if not updates.locked():
                    printers = [
                        p
                        for p in await asyncio.to_thread(store.records, "printers")
                        if not bambu.is_bambu(p)
                    ]
                    await asyncio.gather(*(self._printer(p) for p in printers))
                    jobs = await asyncio.to_thread(store.records, "jobs")
                    if any(expecting(jobs, p["id"]) for p in printers):
                        delay = ACTIVE
            except Exception:
                LOG.exception("Could not check print results")
            try:
                async with asyncio.timeout(delay):
                    await self.wake.wait()
            except TimeoutError:
                pass
