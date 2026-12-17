"""Shared Manyfold name index. Only complete scans replace the saved catalog."""

import asyncio
import secrets
import time

from . import connections, sources, store

REFRESH = 6 * 3600
RETRY = 15 * 60


class Library:
    """One scanner for this single-process workshop, independent of browser tabs."""

    def __init__(self):
        self.task = None
        self.scope = None
        self.revision = ""
        self.items = []
        self.fetched = 0
        self.error = ""
        self.retry_at = 0
        self.paused = False
        self._reset_scan()

    def _reset_scan(self):
        self.pending = []
        self.seen = set()
        self.page = 1
        self.total = None

    def stop(self):
        if self.task:
            self.task.cancel()
            self.task = None

    def invalidate(self):
        self.stop()
        self.scope = None
        self.items = []
        self._reset_scan()
        store.remove("catalogs", "manyfold")

    def _connect(self):
        scope = connections.manyfold_scope()
        if self.scope == scope:
            return
        self.stop()
        self._reset_scan()
        self.scope = scope
        self.revision = secrets.token_hex(12)
        self.paused = False
        self.error = ""
        self.retry_at = 0
        saved = store.get("catalogs", "manyfold")
        if saved and saved["identity"] != connections.manyfold_identity():
            store.remove("catalogs", "manyfold")
            saved = None
        self.fetched = saved["fetched"] if saved else 0
        self.items = saved["items"] if saved else []

    def _start(self, action=""):
        if self.task:
            return
        if not action:
            age = time.time() - self.fetched
            if (
                self.paused
                or time.time() < self.retry_at
                or (self.fetched and not self.error and 0 <= age < REFRESH)
            ):
                return
        if action == "rescan" or (self.error and self.page == 1):
            self._reset_scan()
            if not self.fetched:
                self.revision = secrets.token_hex(12)
        self.error = ""
        self.paused = False
        # The task inherits the current connection snapshot for the entire scan.
        self.task = asyncio.create_task(self._scan())

    async def _scan(self):
        try:
            while True:
                result = await sources.manyfold_page(self.page, self.scope)
                if self.task is not asyncio.current_task():
                    return
                self.total = result["total"]
                prior = len(self.pending)
                for item in result["items"]:
                    if item["id"] not in self.seen:
                        self.seen.add(item["id"])
                        self.pending.append({k: item[k] for k in ("id", "title", "creator")})
                if result["more"] and len(self.pending) == prior:
                    self.page = 1
                    raise sources.SourceError("Manyfold repeated a page. Tap Rescan to retry.")
                if not result["more"] or (self.total and len(self.pending) >= self.total):
                    if self.total is not None and len(self.pending) < self.total:
                        self.page = 1
                        raise sources.SourceError(
                            "Manyfold returned an incomplete list. Tap Rescan to retry."
                        )
                    break
                self.page += 1
                await asyncio.sleep(0.12)

            fetched = time.time()
            store.put(
                "catalogs",
                dict(
                    id="manyfold",
                    identity=connections.manyfold_identity(),
                    items=self.pending,
                    fetched=fetched,
                ),
            )
            if self.fetched:
                self.revision = secrets.token_hex(12)
            self.fetched = fetched
            self.items = self.pending
            self._reset_scan()
        except sources.SourceError as exc:
            self.error = str(exc)
        except Exception:
            self.error = "Unable to save the Manyfold list. Check the connection and server storage."
        finally:
            if self.task is asyncio.current_task():
                self.task = None
                if self.error:
                    self.retry_at = time.time() + RETRY

    async def schedule(self):
        # Activate unattended refreshes only after a user has opened this library.
        while True:
            with connections.use():
                self._connect()
                if connections.env("MANYFOLD_URL") and (self.fetched or self.error):
                    self._start()
            await asyncio.sleep(300)

    def view(self, scope, revision, offset, action=""):
        connections.manyfold_scope(scope)
        if not connections.env("MANYFOLD_URL"):
            raise connections.CatalogChanged("Connect Manyfold in Settings first.")
        base = connections.address(connections.env("MANYFOLD_URL"))
        self._connect()
        if action == "pause":
            if self.task:
                self.stop()
                self.paused = True
        else:
            self._start(action)
        # A refresh builds a replacement in isolation. On the first scan the
        # growing list is already searchable. Polls only need the new rows.
        rows = self.items if self.fetched else self.pending
        if revision != self.revision or not 0 <= offset <= len(rows):
            offset = 0
        return dict(
            scope=self.scope,
            base=base,
            revision=self.revision,
            items=rows[offset:],
            fetched=self.fetched,
            scanned=len(self.pending),
            total=self.total,
            scanning=self.task is not None,
            paused=self.paused,
            resume=self.paused or (bool(self.error) and self.page > 1),
            error=self.error,
        )
