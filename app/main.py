"""ForgeSlice API and self-hosted web client. Run one uvicorn process per data volume."""

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import secrets
import shutil
import signal
import stat
import sys
import tempfile
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, HTTPException, Request, UploadFile, WebSocket
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from . import (
    __version__,
    bambu,
    buglog,
    chatgpt,
    connections,
    desktop_login,
    desktop_plugins,
    desktop_runtime,
    extensions,
    manyfold,
    mesh,
    monitor,
    nexprint,
    orca,
    password,
    plugins,
    print_code,
    sources,
    spools,
    studio,
    thumbnails,
    updates,
    vision,
)
from .printer import Printer, PrinterError, StartBlocked, validate_config
from .store import DATA, JOBS, MODELS, PROFILES, ROOT, get, init, put, records, remove

os.umask(0o077)
LOG = logging.getLogger("uvicorn.error")
MAX = 80 * 1024 * 1024
SESSION = 30 * 86400
attempts = defaultdict(deque)
locks = defaultdict(asyncio.Lock)
model_slots = asyncio.Semaphore(2)
queue_event = asyncio.Event()
running = {}
transfers = set()
live_transfers = {}
samples = []
COOKIE = "forge_session"


def item(kind, key):
    obj = get(kind, key)
    if not obj:
        raise HTTPException(404, "That item is no longer available.")
    return obj


def public_printer(p):
    return {
        **{k: v for k, v in p.items() if k not in ("api_key", "fingerprint", "camera_fingerprint", "vision_secret")},
        "has_key": bool(p.get("api_key")),
        "has_model_key": bool(p.get("vision_secret")),
    }


def direct_peer(printer, printers):
    """Only a saved plain-HTTP connection to the exact same private IP can qualify."""
    if bambu.is_bambu(printer) or printer.get("print_code") or printer.get("api_key"):
        return None
    url = printer["url"]
    if buglog.route(url)["route"] != "LAN IP" or url != "http://" + urlsplit(url).netloc:
        return None
    if urlsplit(url).port is not None:
        return None
    matches = [
        p
        for p in printers
        if p["machine"] == printer["machine"]
        and p["url"] == url + ":7125"
        and not p.get("print_code")
        and not p.get("api_key")
    ]
    return matches[0]["id"] if len(matches) == 1 else None


def printer_choices():
    printers = records("printers")
    return [
        public_printer(p)
        if bambu.is_bambu(p)
        else {
            **public_printer(p),
            **buglog.route(p["url"]),
            "direct": direct_peer(p, printers),
        }
        for p in printers
    ]


def stop_process(proc):
    if proc and proc.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)


async def slice_job(job):
    key = job["id"]
    proc = None
    put("jobs", dict(job, state="slicing", progress=1))
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "app.worker",
            key,
            cwd=ROOT,
            start_new_session=True,
            stdout=asyncio.subprocess.PIPE,
            env={
                k: v
                for k, v in os.environ.items()
                if k
                in {
                    "PATH",
                    "HOME",
                    "LD_LIBRARY_PATH",
                    "ORCA_BIN",
                    "FORGESLICE_DATA",
                    "LANG",
                    "LC_ALL",
                    "DISPLAY",
                    "XDG_RUNTIME_DIR",
                    "TMPDIR",
                    "VIRTUAL_ENV",
                    "PYTHONPATH",
                    "ORCA_TIMEOUT",
                }
            }
            | {"FORGESLICE_DATA": str(DATA)},
        )
        running[key] = proc
        if item("jobs", key)["state"] == "cancelled":
            return
        result = {}
        async with asyncio.timeout(1800):
            async for line in proc.stdout:
                data = json.loads(line)
                result.update(data)
                current = item("jobs", key)
                if current["state"] == "cancelled":
                    return
                if "progress" in data:
                    put("jobs", dict(current, progress=data["progress"]))
            await proc.wait()
        if item("jobs", key)["state"] == "cancelled":
            return
        if proc.returncode or "metrics" not in result:
            raise ValueError(
                result.get("error", "Slice stopped unexpectedly. Check available server memory.")
            )
        put("jobs", dict(job, state="ready", progress=100, metrics=result["metrics"]))
    except Exception as error:
        if (current := get("jobs", key)) and current["state"] != "cancelled":
            message = (
                str(error)
                if isinstance(error, ValueError)
                else "Slicing failed or exceeded 30 minutes. See server logs."
            )
            buglog.record("Slicing", error=error, exit=proc.returncode if proc else None)
            LOG.exception("Job %s failed", key)
            put("jobs", dict(current, state="failed", error=message[:600]))
    finally:
        stop_process(proc)
        if proc:
            await proc.wait()
        running.pop(key, None)
        (JOBS / key / "prepared.stl").unlink(missing_ok=True)
        for partial in (JOBS / key).glob(".slice-*"):
            shutil.rmtree(partial, ignore_errors=True)


async def worker_loop():
    while True:
        queue_event.clear()
        queued = [j for j in records("jobs") if j["state"] == "queued"]
        if queued:
            await slice_job(queued[-1])
        else:
            await queue_event.wait()


@contextlib.asynccontextmanager
async def lifespan(app):
    global samples, queue_event, model_slots
    init()
    password.initialize()
    samples = json.loads((ROOT / "samples/index.json").read_text())
    queue_event = asyncio.Event()
    model_slots = asyncio.Semaphore(2)
    locks.clear()
    live_transfers.clear()
    for job in records("jobs"):
        if job["state"] == "slicing":
            buglog.record("Slicing", reason="Worker stopped")
            put(
                "jobs",
                dict(job, state="failed", error="Server restarted during slicing. Please re-slice."),
            )
    for session in records("sessions"):
        if session["expires"] < time.time():
            remove("sessions", session["id"])
    task = asyncio.create_task(worker_loop())
    app.state.monitor_changes = asyncio.Event()
    alerts = asyncio.create_task(monitor.run(app.state.monitor_changes))
    update_task = asyncio.create_task(updates.daily())
    app.state.library = manyfold.Library()
    refresh_library = asyncio.create_task(app.state.library.schedule())
    try:
        yield
    finally:
        refresh_library.cancel()
        scan = app.state.library.task
        app.state.library.stop()
        if scan:
            await asyncio.gather(scan, return_exceptions=True)
        update_task.cancel()
        alerts.cancel()
        task.cancel()
        await asyncio.gather(task, alerts, update_task, refresh_library, return_exceptions=True)
        await bambu.disconnect_all()
        studio.close_relay()
        await desktop_runtime.shutdown()


app = FastAPI(
    title="ForgeSlice",
    version=__version__,
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)


app.include_router(monitor.router)


def session_id(req):
    return password.current().session_id(req.cookies.get(COOKIE, ""))


def require_session(request):
    session = get("sessions", session_id(request))
    return session and session["expires"] > time.time()


def fail(status, detail):
    return JSONResponse({"detail": detail}, status_code=status)


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/"):
        if request.method not in {"GET", "HEAD"}:
            origin = request.headers.get("origin")
            if request.headers.get("x-forgeslice") != "1" or (
                origin and urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower()
            ):
                return fail(
                    403, "Use ForgeSlice from its own address. Check the reverse proxy Host header."
                )
            limit = (
                MAX + 1024**2
                if path
                in ("/api/upload", "/api/nexprint/upload", "/api/studio/plugin", "/api/studio/inspect")
                else 12 * 1024**2
                if path == "/api/profiles"
                else 65536
            )
            if (
                request.headers.get("transfer-encoding")
                or int(request.headers.get("content-length", 0)) > limit
            ):
                return fail(
                    413, "File is too large. Upload a model up to 80 MB or a profile up to 10 MB."
                )
        if path != "/api/login" and not require_session(request):
            return fail(401, "Sign in to your server.")
    transfer = (
        path.startswith("/api/jobs/")
        and path.endswith(("/send", "/verify"))
        and request.method == "POST"
    )
    job_write = transfer or path == "/api/jobs" and request.method == "POST"
    if job_write:
        transfers.add(id(request))
        updates.save("transfer", until=time.time() + 1800)
    try:
        if job_write and updates.locked():
            return fail(409, "An image change is in progress. Reconnect shortly.")
        if path in ("/api/state", "/api/search", "/api/import", "/api/detail"):
            with connections.use():
                response = await call_next(request)
        else:
            response = await call_next(request)
    except Exception as exc:
        if path.startswith("/api/") and path not in ("/api/login", "/api/password"):
            buglog.record("Server", error=exc, status=500)
        raise
    finally:
        if job_write:
            transfers.discard(id(request))
            if not transfers:
                updates.save("transfer", until=0)
    if response.status_code >= 400:
        stage = {
            "upload": "Model import",
            "import_model": "Model import",
            "nexprint_upload": "Model import",
            "create_job": "Slice request",
            "control": "Printer control",
        }.get(getattr(request.scope.get("route"), "name", None))
        if stage:
            buglog.record(stage, status=response.status_code, reason="Rejected")
    response.headers["Cache-Control"] = (
        "no-store" if path.startswith(("/api/", "/_monitor/", "/auth/callback")) else "no-cache"
    )
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' https: blob: data:; "
        "frame-src https://www.nexprint.com https://nexprint.com; "
        "style-src 'self' 'unsafe-inline'; worker-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
    )
    return response


@app.exception_handler(connections.CatalogChanged)
async def catalog_changed(req, exc):
    return fail(409, str(exc))


@app.exception_handler(ValueError)
async def value_error(req, exc):
    return fail(400, str(exc)[:600] or "Unable to process your request.")


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class SignIn(BaseModel):
    password: str
    setup_code: str | None = None


class PasswordChange(BaseModel):
    current_password: str = ""
    new_password: str


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc):
    # FastAPI normally echoes rejected input, including malformed credentials.
    if request.url.path in ("/api/login", "/api/password"):
        return fail(422, "Check the password fields and try again.")
    if request.url.path.startswith("/api/monitor/"):
        return fail(422, "Check your monitor settings and try again.")
    if request.url.path.startswith("/api/printers/bambu"):
        return fail(422, "Check the printer name, address and access code.")
    return await request_validation_exception_handler(request, exc)


def check_limit(request):
    history = attempts[request.client.host if request.client else "local"]
    now = time.time()
    while history and history[0] < now - 60:
        history.popleft()
    if len(history) >= 10:
        raise HTTPException(429, "Too many attempts. Wait one minute, then try again.")
    return history


def signed_in(request, credential):
    if credential != password.current():
        raise HTTPException(409, "Password changed. Sign in again.")
    token = secrets.token_urlsafe(32)
    put("sessions", {"id": credential.session_id(token), "expires": time.time() + SESSION})
    res = JSONResponse({"ok": True})
    res.set_cookie(
        COOKIE,
        token,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
        max_age=SESSION,
    )
    return res


@app.get("/api/login")
def sign_in_mode():
    return {"mode": password.current().mode}


@app.post("/api/login")
async def login(body: SignIn, request: Request):
    async with locks["auth"]:
        history = check_limit(request)
        credential = password.current()
        if credential.mode == "setup":
            if not credential.matches((body.setup_code or "").strip()):
                history.append(time.time())
                raise HTTPException(403, "Check the setup code from your server.")
            credential = await asyncio.to_thread(password.replace, credential, body.password)
        elif body.setup_code is not None:
            raise HTTPException(409, "Setup is complete. Refresh to sign in.")
        elif not await asyncio.to_thread(credential.matches, body.password):
            history.append(time.time())
            raise HTTPException(403, "Incorrect password. Please try again.")
        history.clear()
        return signed_in(request, credential)


@app.post("/api/password")
async def change_password(body: PasswordChange, request: Request):
    async with locks["auth"]:
        # A different password change or sign-out can happen while waiting.
        if not require_session(request):
            raise HTTPException(401, "Sign in again.")
        credential = password.current()
        if credential.mode not in ("password", "legacy"):
            raise HTTPException(403, "The server manages this password.")
        history = check_limit(request)
        # An active pre-upgrade owner session can retire its generated key once.
        if credential.mode == "password" and not await asyncio.to_thread(
            credential.matches, body.current_password
        ):
            history.append(time.time())
            raise HTTPException(403, "Incorrect current password.")
        if credential.mode == "password" and body.current_password == body.new_password:
            raise HTTPException(400, "Choose a different password.")
        updated = await asyncio.to_thread(password.replace, credential, body.new_password)
        history.clear()
        return signed_in(request, updated)


@app.post("/api/logout")
async def logout(request: Request):
    remove("sessions", session_id(request))
    res = JSONResponse({"ok": True})
    res.delete_cookie(COOKIE)
    return res


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/state")
def state():
    return {
        "password_mode": password.current().mode,
        "version": __version__,
        "machines": orca.machines(),
        "default_print_code": print_code.DEFAULT,
        "options": orca.options_schema(),
        "profiles": orca.list_profiles(PROFILES),
        "samples": samples,
        "providers": sources.providers(),
        "connections": {key: connections.public(key) for key in ("manyfold", "thingiverse")},
        "nexprint_inbox": nexprint.configured(),
        "presets": records("presets"),
        "printers": printer_choices(),
        "models": records("models"),
        "jobs": records("jobs"),
        "slicer": orca.available(),
        "updates": updates.status(),
        "addons": extensions.available(),
        "catalog": extensions.CATALOG,
        "spoolman": spools.enabled(),
        "monitor": dict(monitor.settings(), accounts=chatgpt.accounts(),
                        saved_hook=bool(get("monitor", "discord"))),
    }


@app.get("/api/system/logs")
def bug_logs():
    return {"version": __version__, "limit": buglog.LIMIT, "events": buglog.recent()}


@app.delete("/api/system/logs")
def clear_bug_logs():
    buglog.clear()
    return {"ok": True}


class PhoneError(Input):
    reason: Literal["Script error", "Lost transfer reply"]
    line: int | None = Field(None, ge=0, le=1000000)
    status: int | None = Field(None, ge=400, le=599)


@app.post("/api/system/logs")
def log_phone_error(b: PhoneError):
    buglog.record("Phone", reason=b.reason, line=b.line, status=b.status)
    return {"ok": True}


@app.get("/api/system")
def system_info():
    info = updates.status()
    disk = shutil.disk_usage(DATA)
    jobs = records("jobs")
    runtime = plugins.interpreter()
    return {
        "version": __version__,
        "orca": info["installed"],
        "desktop": info["studio"],
        "connected": bool(studio.sessions),
        "timer": info["helper"],
        "heartbeat": updates.get("helper").get("at"),
        "python": ".".join(map(str, runtime)) if runtime else None,
        "policy": "auto" if info["auto"] else "daily" if info["daily"] else "manual",
        "storage": {"total": disk.total, "free": disk.free, "used": disk.used},
        "models": len(records("models")),
        "queue": sum(j["state"] in ("queued", "slicing") for j in jobs),
        "failed": sum(j["state"] == "failed" for j in jobs),
        "projects": sum(j.get("kind") == "project" and j["state"] == "ready" for j in jobs),
        "slices": sum(j.get("kind") != "project" and j["state"] == "ready" for j in jobs),
        "addons": len(extensions.available()),
        "printers": len(records("printers")),
        "locked": info["locked"],
    }


@app.post("/api/system/printers")
async def check_printers():
    # Only previously configured printers. Never disclose credentials, addresses or filenames.
    slots = asyncio.Semaphore(4)

    async def read(config):
        async with slots:
            try:
                async with asyncio.timeout(12):
                    result = await bambu.client(config, Printer).status()
                state = result.get("state")
                if state not in {
                    "standby",
                    "complete",
                    "cancelled",
                    "printing",
                    "paused",
                    "busy",
                    "startup",
                    "error",
                    "shutdown",
                }:
                    state = "offline"
                return dict(
                    id=config["id"],
                    state=state,
                    ready=bool(result.get("ready")),
                    queue=result.get("queue", 0),
                )
            except Exception:
                return dict(id=config["id"], state="offline", ready=False, queue=0)

    async with locks["check-printers"]:
        return await asyncio.gather(*(read(c) for c in records("printers")))


@app.get("/api/updates")
def update_status():
    return updates.status()


@app.post("/api/updates/{action}")
async def update_action(action: str):
    async with locks["updates"]:
        if action == "check":
            return await asyncio.to_thread(updates.check)
        return updates.request(action)


@app.post("/api/addons/preview")
def preview_addon(entry: dict):
    return extensions.validate(entry)


@app.post("/api/addons")
def install_addon(entry: dict):
    return extensions.install(entry)


@app.delete("/api/addons/{key}")
def remove_addon(key: str):
    remove("addons", key)
    return {"ok": True}


@app.post("/api/studio/start")
async def start_desktop(allow_shared: bool = False):
    async with locks["studio-start"]:
        if updates.locked():
            return fail(409, "ForgeSlice is updating. Try again once it reconnects.")
        if not studio.sessions:
            await desktop_runtime.start(studio.ready, allow_shared=allow_shared)
        return studio.status()


@app.websocket("/api/studio/screen")
async def studio_screen(ws: WebSocket):
    await studio.connect(ws, session_id(ws), updates.locked)


@app.post("/api/studio/relay/{action}")
async def studio_relay(request: Request, action: Literal["open", "read", "write", "close"]):
    return await studio.relay(request, action, session_id(request), updates.locked)


@app.post("/api/studio/bambu-login")
async def studio_bambu_login(request: Request):
    return await studio.browser_login(request, session_id(request), updates.locked)


@app.get("/api/studio/plugins")
async def installed_plugins(request: Request):
    if not studio.ready():
        return {"available": False}
    wire = desktop_runtime.wire()
    result = await asyncio.to_thread(desktop_plugins.inventory, wire)
    if result.get("dialog") == "login" and studio.controls(session_id(request)):
        with contextlib.suppress(OSError):
            info = (wire / desktop_login.SOCKET).lstat()
            if stat.S_ISSOCK(info.st_mode) and -5 <= time.time() - info.st_mtime < desktop_login.TTL:
                result["browser_login"] = True
    return result


@app.get("/api/studio/makerworld")
def makerworld_review():
    return plugins.maker_review()


@app.post("/api/studio/makerworld")
async def stage_makerworld(sha256: str = Form(...)):
    studio.require_ready()
    with tempfile.TemporaryDirectory(dir=DATA) as d:
        path = Path(d) / "plugin"
        await plugins.maker_download(path, sha256)
        return await asyncio.to_thread(studio.export_file, path, plugins.MAKER_NAME, True, sha256)


@app.post("/api/studio/inspect")
async def plugin_info(file: UploadFile):
    with tempfile.TemporaryDirectory(dir=DATA) as d:
        path = Path(d) / "plugin"
        name = await stage_upload(file, path)
        return await asyncio.to_thread(plugins.inspect, path, name)


@app.get("/api/studio/exchange")
def exchange_files():
    return studio.inventory()


@app.delete("/api/studio/exchange/{key}")
def discard_exchange(key: str):
    return studio.discard(key)


@app.post("/api/studio/plugin")
async def stage_plugin(file: UploadFile, sha256: str = Form("")):
    studio.require_ready()
    with tempfile.TemporaryDirectory(dir=DATA) as d:
        path = Path(d) / "plugin"
        name = await stage_upload(file, path)
        return await asyncio.to_thread(studio.export_file, path, name, True, sha256)


@app.post("/api/studio/export/{key}")
async def desktop_export(key: str):
    model = item("models", key)
    return await asyncio.to_thread(
        studio.export_file, MODELS / model["id"] / model["file"], model["original"]
    )


@app.get("/api/studio/files")
def desktop_files():
    return studio.files()


@app.post("/api/studio/import/{key}")
async def desktop_import(key: str):
    with tempfile.TemporaryDirectory(dir=DATA) as d:
        path = Path(d) / "model"
        name = await asyncio.to_thread(studio.files, key, path)
        return await save_model(
            path,
            name,
            {
                "title": Path(name).stem[:128],
                "provider": "local",
                "image": "",
                "category": "Orca desktop",
            },
        )


@app.post("/api/connections/{provider}/{action}")
async def configure_catalog(
    provider: Literal["manyfold", "thingiverse"],
    action: Literal["test", "save", "reset"],
    request: Request,
):
    # Avoid validation responses that repeat submitted secrets.
    try:
        payload = await request.json()
    except (ValueError, RecursionError):
        raise ValueError("Check the connection fields.") from None
    async with locks["featured:" + provider]:
        if action == "reset":
            remove("connections", provider)
        else:
            values = connections.candidate(provider, payload)
            if action == "test":
                with connections.use(provider, values):
                    await sources.test_connection(provider)
                return {"ok": True}
            put("connections", {"id": provider, "values": values})
        remove("featured", provider)
        if provider == "manyfold":
            app.state.library.invalidate()
        with connections.use():
            return {"providers": sources.providers(), "connection": connections.public(provider)}


@app.get("/api/featured/{provider}")
async def featured(provider: Literal["printables", "thingiverse", "github"], refresh: bool = False):
    # Each site has its own lock, freshness and retry timer, including across restarts.
    # Never return a previous account's feed after an integration is disabled.
    async with locks["featured:" + provider]:
        # Read credentials after any pending account change has invalidated the cache.
        with connections.use():
            if not any(p["id"] == provider and p["enabled"] for p in sources.providers()):
                raise ValueError("Connect this catalog in Settings first.")
            return await featured_listing(provider, refresh)


async def featured_listing(provider, refresh):
    cached = get("featured", provider) or {}
    now = time.time()
    age = now - cached.get("fetched", 0)
    attempted = now - cached.get("attempted", 0)
    if not 0 <= attempted < (60 if refresh else 300 if cached.get("failed") else 3600):
        try:
            items = await sources.featured(provider)
        except sources.SourceError:
            cached = put("featured", dict(cached, id=provider, attempted=now, failed=True))
        else:
            cached = put(
                "featured",
                dict(id=provider, attempted=now, fetched=now, items=items, failed=False),
            )
            age = 0
    if not cached.get("items") or not 0 <= age < 72 * 3600:
        return fail(503, "No featured models available right now. Try again in a few minutes.")
    return {
        "items": cached["items"],
        "fetched": cached["fetched"],
        "stale": bool(cached.get("failed")),
    }


@app.get("/api/manyfold/library")
async def library_status(scope: str = "", revision: str = "", offset: int = 0):
    with connections.use():
        return app.state.library.view(scope, revision, offset)


@app.post("/api/manyfold/library/{action}")
async def library_action(
    action: Literal["pause", "resume", "rescan"], scope: str, revision: str = "", offset: int = 0
):
    with connections.use():
        return app.state.library.view(scope, revision, offset, action)


@app.get("/api/manyfold/models")
async def manyfold_models(page: int = 1, scope: str = ""):
    with connections.use():
        return await sources.manyfold_page(page, connections.manyfold_scope(scope))


cover_slots = asyncio.Semaphore(3)


@app.get("/api/manyfold/cover/{key}")
async def manyfold_cover(key: str, scope: str):
    # A missing photo must never prevent browsing or disclose raw catalog errors.
    try:
        async with asyncio.timeout(18), cover_slots:
            with connections.use():
                data = await sources.manyfold_cover(key, connections.manyfold_scope(scope))
            if data:
                image = await asyncio.to_thread(thumbnails.cover, data)
                if image:
                    return Response(image, media_type="image/webp")
    except (TimeoutError, ValueError):
        pass
    return Response(status_code=204)


@app.get("/api/search")
async def search(provider: str, q: str, page: int = 1):
    if not q.strip() or len(q) > 128 or page < 1 or page > 100:
        raise ValueError("Enter a search up to 128 characters.")
    async with asyncio.timeout(35):
        return await sources.search(provider, q.strip(), page)


@app.exception_handler(TimeoutError)
async def timeout_error(req, exc):
    return fail(504, "The service took too long. Retry in a moment.")


@app.get("/api/detail")
async def detail(provider: str = "", model_id: str = "", url: str = "", scope: str = ""):
    if url:
        provider, model_id = sources.parse_link(url)
    if provider == "manyfold" and scope:
        connections.manyfold_scope(scope)
    async with asyncio.timeout(40):
        return await sources.detail(provider, model_id)


async def save_model(path, name, info):
    suffix = Path(name).suffix.lower()
    if suffix not in (".stl", ".3mf") or not 0 < path.stat().st_size <= MAX:
        raise ValueError("Choose a nonempty STL or 3MF file up to 80 MB.")
    async with model_slots:
        preview_file = path.with_name("render.webp")
        if info.get("provider") == "sample":
            meta = await asyncio.to_thread(mesh.inspect_model, path)
        else:
            meta = await asyncio.to_thread(thumbnails.render, path, preview_file)
        key = secrets.token_hex(10)
        folder = MODELS / key
        folder.mkdir()
        filename = "model" + suffix
        path.replace(folder / filename)
        if preview_file.exists():
            preview_file.replace(folder / "thumbnail.webp")
            info["image"] = f"/api/models/{key}/thumbnail"
        return put(
            "models",
            {
                **info,
                "id": key,
                "file": filename,
                "format": suffix[1:].upper(),
                "original": Path(name).name[:260],
                "size": (folder / filename).stat().st_size,
                "favorite": False,
                "meta": meta,
            },
        )


async def stage_upload(file: UploadFile, path: Path):
    name = file.filename or "unknown"
    if not file.size or file.size > MAX:
        raise ValueError("Choose a nonempty file up to 80 MB.")
    with path.open("wb") as out:
        while chunk := await file.read(1024 * 1024):
            out.write(chunk)
    return name


@app.post("/api/upload")
async def upload(file: UploadFile):
    with tempfile.TemporaryDirectory(dir=DATA) as d:
        path = Path(d) / "upload"
        name = await stage_upload(file, path)
        return await save_model(
            path, name, {"title": Path(name).stem[:128], "provider": "local", "image": ""}
        )


@app.get("/api/nexprint/inbox")
def nexprint_inbox():
    return nexprint.inbox()


@app.post("/api/nexprint/upload")
async def nexprint_upload(
    file: UploadFile | None = None,
    inbox_id: str = Form("", max_length=64),
    source_url: str = Form("", max_length=2048),
    part: str = Form("", max_length=4),
):
    url = nexprint.model_link(source_url)
    if bool(file) == bool(inbox_id):
        raise ValueError("Select one file from your phone or the inbox.")
    with tempfile.TemporaryDirectory(dir=DATA) as d:
        path = Path(d) / "download"
        if file is not None:
            name = await stage_upload(file, path)
        else:
            name = await asyncio.to_thread(nexprint.inbox, inbox_id, path)
        async with model_slots:
            model, choice = await asyncio.to_thread(nexprint.select, path, name, part)
        if model is None:
            return {"parts": choice}
        return await save_model(
            model,
            choice,
            {
                "title": Path(choice).stem[:128],
                "provider": "nexprint",
                "category": "Nexprint",
                "url": url,
                "image": "",
            },
        )


class ImportModel(Input):
    provider: str
    model_id: str
    file_id: str = ""
    scope: str = ""


@app.post("/api/import")
async def import_model(b: ImportModel):
    if b.provider == "manyfold" and b.scope:
        connections.manyfold_scope(b.scope)
    with tempfile.TemporaryDirectory(dir=DATA) as d:
        path = Path(d) / "download"
        if b.provider == "sample":
            source = next((m for m in samples if m["id"] == b.model_id), None)
            if not source:
                raise ValueError("Sample not found.")
            name = source["filename"]
            shutil.copyfile(ROOT / "samples" / name, path)
            source = dict(source, creator="ForgeSlice", license="CC0")
        else:
            async with asyncio.timeout(150):
                source, name = await sources.download_with_detail(
                    b.provider, b.model_id, b.file_id, path
                )
        info = {
            k: source.get(k, "")
            for k in ("title", "image", "creator", "url", "license", "color", "category", "description")
        }
        return await save_model(
            path,
            name,
            {**info, "provider": b.provider, "source_id": b.model_id, "source_file": b.file_id},
        )


@app.get("/api/models/{key}/preview")
async def preview(key: str, plate: str = ""):
    m = item("models", key)
    directory = MODELS / key
    target = directory / (hashlib.sha256(plate.encode()).hexdigest()[:24] + ".stl")
    async with locks["m" + key], model_slots:
        if not target.exists():
            with tempfile.TemporaryDirectory(dir=directory) as d:
                temp = Path(d) / "view.stl"
                await asyncio.to_thread(mesh.export_stl, directory / m["file"], temp, plate=plate)
                temp.replace(target)
    return FileResponse(target, media_type="model/stl")


@app.get("/api/models/{key}/thumbnail")
def thumbnail(key: str):
    item("models", key)
    path = MODELS / key / "thumbnail.webp"
    if not path.is_file():
        raise HTTPException(404, "No thumbnail available.")
    return FileResponse(path, media_type="image/webp")


@app.get("/api/models/{key}/download")
def model_download(key: str):
    m = item("models", key)
    return FileResponse(
        MODELS / key / m["file"], filename=m["original"], media_type="application/octet-stream"
    )


class ModelUpdate(Input):
    title: str | None = Field(None, min_length=1, max_length=128)
    favorite: bool | None = None
    category: str | None = Field(None, max_length=50)
    notes: str | None = Field(None, max_length=1500)


@app.patch("/api/models/{key}")
async def edit_model(key: str, b: ModelUpdate):
    return put("models", dict(item("models", key), **b.model_dump(exclude_none=True)))


@app.delete("/api/models/{key}")
async def delete_model(key: str):
    async with locks["m" + key]:
        item("models", key)
        if any(j["model"] == key and j["state"] in ("queued", "slicing") for j in records("jobs")):
            raise ValueError("Wait for slicing to finish before deleting this model.")
        remove("models", key)
        shutil.rmtree(MODELS / key, ignore_errors=True)
    return {"ok": True}


@app.post("/api/profiles")
async def add_profiles(file: UploadFile):
    if not file.size or file.size > 10 * 1024**2:
        raise ValueError("Choose a preset bundle up to 10 MB.")
    return orca.save_profile(PROFILES, await file.read())


@app.delete("/api/profiles/{profile_id}")
async def delete_profile(profile_id: str):
    if any(
        profile_id in j["options"].values() and j["state"] in ("queued", "slicing")
        for j in records("jobs")
    ):
        raise ValueError("This profile is in use by the slice queue.")
    orca.delete_profile(PROFILES, profile_id)
    return {"ok": True}


class Preset(Input):
    name: str = Field(min_length=1, max_length=60)
    options: dict


@app.post("/api/presets")
async def add_preset(b: Preset):
    orca.validate_options(b.options)
    return put("presets", b.model_dump())


@app.delete("/api/presets/{key}")
async def delete_preset(key: str):
    remove("presets", key)
    return {"ok": True}


def machine_id(mid):
    if mid not in {m["id"] for m in orca.machines()}:
        raise ValueError("Choose a supported SimpleAF printer.")


class Slice(Input):
    kind: Literal["slice", "project"] = "slice"
    model: str
    machine: str
    printer: str = ""
    printer_revision: str = ""
    options: dict = {}
    spool: int | None = Field(None, gt=0)
    plate: str = Field("", max_length=80)
    scale: float = Field(1, gt=0, le=100)
    rotate: tuple[float, float, float] = (0, 0, 0)


@app.post("/api/jobs")
async def create_job(b: Slice):
    m = item("models", b.model)
    machine_id(b.machine)
    printer = item("printers", b.printer) if b.printer else {}
    if printer and (
        printer["machine"] != b.machine
        or (b.printer_revision and printer["revision"] != b.printer_revision)
    ):
        raise ValueError("Printer profile changed. Select the printer again.")
    if any(abs(v) > 360 for v in b.rotate):
        raise ValueError("Rotation must be between -360 and 360 degrees.")
    orca.validate_options(b.options)
    if sum(j["state"] in ("queued", "slicing") for j in records("jobs")) >= 24:
        raise ValueError("Slice queue full. Wait for a job to finish.")
    if shutil.disk_usage(DATA).free < 300 * 1024**2:
        raise ValueError("Free at least 300 MB on the server before slicing.")
    key = secrets.token_hex(10)
    (JOBS / key).mkdir()
    job = put(
        "jobs",
        dict(
            b.model_dump(exclude={"printer_revision"}),
            id=key,
            print_code=printer.get("print_code"),
            title=m["title"],
            image=m["image"],
            state="queued",
            orca_version=updates.installed(),
            progress=0,
            history=[],
        ),
    )
    queue_event.set()
    return job


@app.get("/api/jobs")
def list_jobs():
    return records("jobs")


@app.post("/api/jobs/{key}/cancel")
async def cancel(key: str):
    job = item("jobs", key)
    if job["state"] not in ("queued", "slicing"):
        raise ValueError("This slice has already finished.")
    stop_process(running.get(key))
    return put("jobs", dict(job, state="cancelled"))


@app.delete("/api/jobs/{key}")
async def delete_job(key: str):
    async with locks["j" + key]:
        job = item("jobs", key)
        if job["state"] in ("queued", "slicing") or key in running:
            raise ValueError("Cancel the slice or wait for it to finish first.")
        remove("jobs", key)
        shutil.rmtree(JOBS / key, ignore_errors=True)
        return {"ok": True}


def ready_job(key, kind="slice"):
    job = item("jobs", key)
    if job["state"] != "ready":
        raise ValueError("Finish preparing this job first.")
    if job.get("kind", "slice") != kind:
        raise ValueError("Choose a sliced plate for printing or a project for 3MF export.")
    return job


@app.get("/api/jobs/{key}/project")
def project_download(key: str):
    ready_job(key, "project")
    return FileResponse(
        JOBS / key / "project.3mf", filename=f"ForgeSlice-{key[:10]}.3mf", media_type="model/3mf"
    )


@app.post("/api/jobs/{key}/desktop")
async def project_desktop(key: str):
    async with locks["j" + key]:
        job = ready_job(key, "project")
        return await asyncio.to_thread(
            studio.export_file,
            JOBS / key / "project.3mf",
            f"ForgeSlice-{key[:10]}.3mf",
            expected=job["metrics"]["sha256"],
        )


@app.get("/api/models/{key}/controls")
async def model_controls(key: str):
    async with locks["m" + key]:
        model = item("models", key)
        if model["format"] != "3MF":
            raise ValueError("Choose a 3MF project first.")
        return await asyncio.to_thread(orca.project_controls, MODELS / key / model["file"])


@app.get("/api/jobs/{key}/layer")
def layer(key: str, n: int):
    job = ready_job(key)
    if n < 0 or n >= job["metrics"]["layers"]:
        raise ValueError("Choose a layer in range.")
    return mesh.read_layer(JOBS / key / "print.gcode", JOBS / key / "index", n)


@app.get("/api/jobs/{key}/toolpaths")
async def toolpaths(key: str):
    async with model_slots:
        ready_job(key)
        body = await asyncio.to_thread(mesh.read_stack, JOBS / key / "print.gcode", JOBS / key / "index")
        return Response(body, media_type="application/octet-stream")


@app.get("/api/jobs/{key}/download")
def gcode(key: str):
    ready_job(key)
    return FileResponse(
        JOBS / key / "print.gcode",
        filename=f"ForgeSlice-{key}.gcode",
        media_type="application/octet-stream",
    )


class Config(Input):
    name: str = Field(min_length=1, max_length=60)
    machine: str
    url: str = Field(max_length=512)
    camera_url: str = Field("", max_length=1024)
    snapshot_url: str = Field("", max_length=1024)
    api_key: str | None = Field(None, max_length=512)
    id: str = ""


@app.post("/api/printers")
async def add_printer(b: Config):
    machine_id(b.machine)
    p = b.model_dump()
    p["id"] = b.id or secrets.token_hex(10)
    async with locks["p" + p["id"]]:
        old = item("printers", b.id) if b.id else {}
        if bambu.is_bambu(old):
            raise ValueError("Edit this printer from its Bambu settings.")
        if b.api_key is None:
            p["api_key"] = old.get("api_key", "") if old.get("url") == b.url else ""
        p = validate_config(p)
        if old.get("print_code") and old["machine"] == p["machine"] and old["url"] == p["url"]:
            p["print_code"] = old["print_code"]
        monitor.keep_settings(old, p)
        p["revision"] = secrets.token_hex(8)
        result = public_printer(put("printers", p))
        app.state.monitor_changes.set()
        return result


class BambuSearch(Input):
    host: str = Field("", max_length=253)


@app.post("/api/printers/bambu/find")
async def find_bambu(b: BambuSearch, request: Request):
    async with locks["find-bambu"]:
        if b.host:
            host = bambu.address(b.host)
            serial, _ = await bambu.identify(host)
            found = [dict(host=host, serial=serial, model=bambu.model_name(serial))]
            searched = []
        else:
            # Only the private networks this workshop already uses, never an arbitrary range.
            nets = bambu.networks(
                request.url.hostname or "",
                *(urlsplit(p["url"]).hostname or p["url"] for p in records("printers")),
                request.client.host if request.client else "",
            )
            searched = [str(net) for net in nets]
            found = await bambu.discover([host for net in nets for host in net.hosts()])
        saved = {p.get("serial"): p["id"] for p in records("printers") if bambu.is_bambu(p)}
        return {
            "networks": searched,
            "printers": [dict(row, saved=saved.get(row["serial"], "")) for row in found],
        }


class BambuConfig(Input):
    name: str = Field(min_length=1, max_length=60)
    host: str = Field(max_length=253)
    code: str = Field("", max_length=32)
    serial: str = Field("", max_length=20)
    camera_url: str = Field("", max_length=1024)
    snapshot_url: str = Field("", max_length=1024)
    id: str = ""


@app.post("/api/printers/bambu")
async def save_bambu(b: BambuConfig):
    async with locks["save-bambu"], locks["p" + b.id]:
        old = item("printers", b.id) if b.id else {}
        if old and not bambu.is_bambu(old):
            raise ValueError("Choose a Bambu printer to edit.")
        host = bambu.address(b.host)
        found, fingerprint = await bambu.identify(host)
        wanted = b.serial.upper() or old.get("serial", "")
        serial = found or wanted
        if not serial:
            raise ValueError("Enter the serial number shown on the printer, then connect again.")
        if wanted and serial != wanted:
            raise ValueError("A different printer answered at that address. Search again.")
        if any(p.get("serial") == serial and p["id"] != b.id for p in records("printers")):
            raise ValueError("This printer is already added.")
        code = b.code
        if not code:
            # A saved code goes only to the same certificate, even at a new address.
            if fingerprint != old.get("fingerprint"):
                raise ValueError("Enter the access code from the printer's screen.")
            code = old["api_key"]
            camera_pin = old.get("camera_fingerprint", "")
        else:
            camera_pin = await bambu.camera_identity(host, serial)
        p = bambu.validate_config(
            dict(
                id=b.id or secrets.token_hex(10),
                name=b.name,
                model=bambu.model_name(serial),
                url=host,
                serial=serial,
                api_key=code,
                fingerprint=fingerprint,
                camera_fingerprint=camera_pin,
                camera_url=b.camera_url,
                snapshot_url=b.snapshot_url,
            )
        )
        if old:
            p["created"] = old["created"]
            await bambu.disconnect(old)
        try:
            await bambu.BambuPrinter(p).verify()
        except ValueError:
            await bambu.disconnect(p)
            raise
        monitor.keep_settings(old, p)
        p["revision"] = secrets.token_hex(8)
        result = public_printer(put("printers", p))
        app.state.monitor_changes.set()
        return result


class PrintCode(Input):
    revision: str
    before: str = Field(max_length=print_code.LIMIT)
    after: str = Field(max_length=print_code.LIMIT)


@app.put("/api/printers/{key}/gcode")
async def save_print_code(key: str, b: PrintCode):
    async with locks["p" + key]:
        printer = item("printers", key)
        if bambu.is_bambu(printer):
            raise ValueError("Start and end G-code apply to SimpleAF printers.")
        if b.revision != printer["revision"]:
            raise ValueError("Printer changed. Refresh and reopen its G-code editor.")
        printer["print_code"] = print_code.normalize(b.before, b.after)
        printer["revision"] = secrets.token_hex(8)
        return public_printer(put("printers", printer))


@app.delete("/api/printers/{key}")
async def delete_printer(key: str):
    async with locks["p" + key]:
        old = get("printers", key) or {}
        remove("printers", key)
        app.state.monitor_changes.set()
        if bambu.is_bambu(old):
            await bambu.disconnect(old)
    return {"ok": True}


class MonitorChange(Input):
    revision: str
    version: str = ""
    options: vision.Options


def monitor_printer(key, b):
    row = item("printers", key)
    if b.revision != row["revision"] or b.version != row.get("vision_version", ""):
        raise HTTPException(409, "Printer or monitor settings changed. Refresh and reopen the monitor.")
    return row


def update_monitor(row, options):
    row.update(vision=options.model_dump(), vision_version=secrets.token_hex(8))
    put("printers", row)
    app.state.monitor_changes.set()


@app.put("/api/monitor/printers/{key}")
async def save_monitor(key: str, b: MonitorChange):
    async with locks["p" + key]:
        row = monitor_printer(key, b)
        if b.options.mode == "off":
            settings = vision.Options.model_validate(row.get("vision", {})).model_copy(update={"mode": "off"})
        else:
            settings = vision.with_key(vision.validate(b.options, monitor.settings()["obico"]), row)
            if settings.key:
                row["vision_secret"] = chatgpt.seal(settings.key)
            else:
                row.pop("vision_secret", None)
        if settings.mode == "pause" and not bambu.is_bambu(row):
            for other in records("printers"):
                if (other["id"] != key and other.get("vision", {}).get("mode") == "pause"
                        and row["url"].removesuffix(":7125") == other["url"].removesuffix(":7125")):
                    raise ValueError("Automatic pause is already enabled for another connection to this printer.")
        update_monitor(row, settings)
        return public_printer(row)


@app.post("/api/monitor/printers/{key}/test")
async def test_monitor(key: str, b: MonitorChange):
    row = monitor_printer(key, b)
    if locks["test-camera"].locked():
        raise HTTPException(409, "Another camera test is running.")
    async with locks["test-camera"]:
        return await monitor.test_frame(row, b.options)


class ModelSearch(vision.Server):
    printer: str = ""


@app.post("/api/monitor/models")
async def vision_models(b: ModelSearch):
    if b.source in ("obico", "builtin"):
        return []
    return await vision.models(vision.with_key(b, item("printers", b.printer)) if b.printer else b)


@app.get("/api/monitor/alerts")
async def print_alerts():
    return monitor.alerts()


class PlanAccount(Input):
    account: str = Field("", max_length=64)


class PlanReturn(Input):
    address: str = Field(min_length=1, max_length=8192)


@app.post("/api/monitor/chatgpt/start")
async def plan_start(request: Request, b: PlanAccount):
    origin = request.headers.get("origin") or str(request.base_url).rstrip("/")
    return chatgpt.begin(session_id(request), origin, b.account)


@app.post("/api/monitor/chatgpt/finish")
async def plan_finish(request: Request, b: PlanReturn):
    return await chatgpt.finish(session_id(request), b.address, lambda: require_session(request))


@app.post("/api/monitor/chatgpt/disconnect")
async def plan_disconnect(b: PlanAccount):
    if not b.account:
        raise ValueError("Choose a connected account.")
    revoked = await chatgpt.disconnect(b.account)
    for p in records("printers"):
        if p.get("vision", {}).get("account") == b.account:
            async with locks["p" + p["id"]]:
                row = get("printers", p["id"])
                if row and row.get("vision", {}).get("account") == b.account:
                    old = vision.Options.model_validate(row["vision"])
                    update_monitor(row, old.model_copy(update={"mode": "off"}))
    return {"revoked": revoked, "accounts": chatgpt.accounts()}


class AlertChannel(Input):
    action: Literal["save", "test", "clear"]
    webhook: str = Field("", max_length=512)


@app.post("/api/monitor/discord")
async def discord_channel(b: AlertChannel):
    return await monitor.discord_channel(b.action, b.webhook)


@app.get("/api/printers/{key}/status")
async def printer_status(key: str):
    return {
        **await bambu.client(item("printers", key), Printer).status(),
        "monitor": monitor.latest(key),
    }


@app.get("/api/printers/{key}/console")
async def printer_console(key: str, revision: str, since: str = ""):
    config = item("printers", key)
    if config["revision"] != revision:
        raise HTTPException(409, "Printer settings changed. Reload Live to reconnect.")
    entries = await bambu.client(config, Printer).console()
    if item("printers", key)["revision"] != revision:
        raise HTTPException(409, "Printer settings changed. Reload Live to reconnect.")
    version = hashlib.sha256(json.dumps(entries).encode()).hexdigest()[:24]
    # On a quiet printer, send only the version instead of the entire history.
    return {"version": version, "entries": None if since == version else entries}


@app.get("/api/printers/{key}/camera")
async def camera(key: str, snapshot: bool = False):
    return await bambu.client(item("printers", key), Printer).camera(snapshot=snapshot)


class Command(Input):
    action: Literal["pause", "resume", "cancel", "emergency_stop", "light", "speed"]
    params: dict = {}
    confirmed: bool = False
    revision: str


@app.post("/api/printers/{key}/control")
async def control(key: str, b: Command):
    if b.action in ("cancel", "emergency_stop", "resume") and not b.confirmed:
        raise ValueError("Confirm this action before continuing.")
    config = item("printers", key)
    if b.revision != config["revision"]:
        raise ValueError("Printer configuration changed. Refresh and check the printer.")
    return await bambu.client(config, Printer).control(b.action, b.params)


class FileCheck(Input):
    printer: str
    revision: str
    request_id: str = Field(pattern=r"^[0-9a-f]{16,64}$")


@contextlib.asynccontextmanager
async def track_transfer(key, b, mode):
    # One process owns this data volume. Keep live counters in memory, out of
    # SQLite and job history. Polls must never wait on a job or printer lock.
    if key in live_transfers:
        raise HTTPException(409, "This job already has a transfer in progress. Check Live.")
    async with locks["j" + key], locks["p" + b.printer]:
        job = ready_job(key)
        config = item("printers", b.printer)
        trace = buglog.Transfer(config["url"])
        live_transfers[key] = (b.request_id, mode, trace)
        try:
            yield job, config, trace
        finally:
            live_transfers.pop(key, None)


@app.get("/api/jobs/{key}/transfer-progress")
async def transfer_progress(key: str):
    current = live_transfers.get(key)
    if not current:
        return {"active": False}
    token, mode, trace = current
    # Explicit fields only. Never serialize a printer config or diagnostic object.
    return {
        "active": True,
        "request_id": token,
        "mode": mode,
        "stage": trace.stage,
        "bytes": trace.metrics.get("bytes"),
        "total": trace.metrics.get("total"),
        "notice": trace.notice,
    }


@app.post("/api/jobs/{key}/verify")
async def verify_upload(key: str, b: FileCheck):
    # Use only a previously acknowledged filename from this job. No commands,
    # job state changes, alternate addresses or new uploads on a file check.
    async with track_transfer(key, b, "check") as (job, config, trace):
        past = next((h for h in job["history"] if h["request_id"] == b.request_id), None)
        if not past or past["state"] not in ("start blocked", "uploaded"):
            raise ValueError("Choose an acknowledged upload that has not started.")
        original = item("printers", past["printer"])
        if (
            bambu.is_bambu(config)
            or config["machine"] != job["machine"]
            or config["revision"] != b.revision
            or past.get("revision", original["revision"]) != original["revision"]
            or b.printer not in (original["id"], direct_peer(original, records("printers")))
        ):
            raise ValueError("Printer configuration changed. Reopen this job and check the printer.")
        await Printer(config, trace=trace).verify_file(JOBS / key / "print.gcode", past["filename"])
        return {"verified": True, "ref": trace.ref}


class Send(FileCheck):
    start: bool = False
    bed_clear: bool = False
    profile_checked: bool = False


@app.post("/api/jobs/{key}/send")
async def send(key: str, b: Send):
    async with track_transfer(key, b, "print" if b.start else "upload") as (job, config, trace):
        if config["machine"] != job["machine"] or config["revision"] != b.revision:
            raise ValueError("Printer configuration changed. Reopen this job and check the printer.")
        if job.get("print_code") != config.get("print_code") or (
            job.get("print_code") and job.get("printer") != b.printer
        ):
            raise ValueError("Start or end G-code differs. Select this printer in Prepare and re-slice.")
        if b.start and not (b.bed_clear and b.profile_checked):
            raise ValueError("Confirm the empty bed, nozzle and filament before printing.")
        for past in job["history"]:
            if past["request_id"] == b.request_id:
                raise ValueError("Already submitted. Check printer status before trying again.")
        client = Printer(config, trace=trace)
        if b.start:
            with trace.step("Preflight"):
                status = await client.status(for_print=True)
                if not status["ready"]:
                    reason = status.get("message") or "Printer is not idle. Check Live."
                    raise PrinterError(f"Printer check failed before upload. {reason}", reason="Not ready")
        filename = f"ForgeSlice-{key[:10]}-{secrets.token_hex(4)}.gcode"
        event = {
            "request_id": b.request_id,
            "printer": b.printer,
            "revision": b.revision,
            "ref": trace.ref,
            "name": config["name"],
            "filename": filename,
            "at": time.time(),
            "state": "unconfirmed",
        }
        job["history"].insert(0, event)
        put("jobs", job)
        try:
            with trace.step("Upload"):
                result = await client.upload(JOBS / key / "print.gcode", filename)
        except PrinterError as exc:
            event["state"] = "upload unconfirmed"
            event["detail"] = f"G-code upload not confirmed. {exc} ForgeSlice sent no start command."
            put("jobs", job)
            raise ValueError(event["detail"]) from None
        event["state"] = "uploaded"
        put("jobs", job)
        if b.start:
            event["state"] = "start unconfirmed"
            put("jobs", job)
            try:
                await client.start(filename, result["checksum"])
            except PrinterError as exc:
                if isinstance(exc, StartBlocked):
                    event["state"] = "start blocked"
                    event["detail"] = f"{exc} ForgeSlice sent no start command."
                else:
                    event["detail"] = f"Print start unconfirmed. {exc}"
                put("jobs", job)
                raise ValueError(event["detail"]) from None
            event["state"] = "started"
            put("jobs", job)
        return event


@app.get("/api/spools")
async def spools_list():
    return await spools.list_spools()


class Usage(Input):
    transfer: str
    spool: int = Field(gt=0)
    grams: float = Field(gt=0, le=100000)
    confirmed: bool


@app.post("/api/jobs/{key}/usage")
async def record_usage(key: str, b: Usage):
    async with locks["j" + key]:
        job = ready_job(key)
        if not spools.enabled() or not b.confirmed:
            raise ValueError("Connect Spoolman and confirm the weight.")
        event = next((e for e in job["history"] if e["request_id"] == b.transfer), None)
        if not event or event["state"] not in ("uploaded", "started") or event.get("usage"):
            raise ValueError(
                "This transfer is unavailable or already logged. Check inventory in Spoolman."
            )
        event["usage"] = {"spool": b.spool, "grams": b.grams, "status": "unconfirmed"}
        put("jobs", job)
        updated = await spools.use(b.spool, b.grams)
        event["usage"]["status"] = "recorded"
        put("jobs", job)
        return updated


@app.get("/auth/callback")
@app.get("/")
def home():
    return FileResponse(ROOT / "static/index.html")


@app.get("/sw.js")
def sw():
    return FileResponse(ROOT / "static/sw.js", media_type="text/javascript")


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
