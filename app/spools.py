"""Optional Spoolman v1 adapter. Listing spools never changes inventory."""

import asyncio
import json
import math
import os
import re
import ssl

import httpx


def enabled() -> bool:
    return bool(os.getenv("SPOOLMAN_URL", "").strip())


def _endpoint() -> str:
    raw = os.getenv("SPOOLMAN_URL", "").strip().rstrip("/")
    if not raw:
        raise ValueError("Set SPOOLMAN_URL to connect a filament library.")
    try:
        url = httpx.URL(raw)
    except httpx.InvalidURL:
        raise ValueError("Check SPOOLMAN_URL.") from None
    if (
        url.scheme not in {"http", "https"}
        or not url.host
        or url.userinfo
        or url.fragment
        or url.query
        or "\\" in raw
    ):
        raise ValueError("Use a Spoolman server URL without credentials, a query or a fragment.")
    return str(url).rstrip("/").removesuffix("/api/v1") + "/api/v1/spool"


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if 0 <= value <= 1e12 and math.isfinite(value) else None


def _normalize(row: dict) -> dict:
    key = row["id"]
    if type(key) is not int or key <= 0:
        raise ValueError("Invalid spool ID.")
    filament = row["filament"]
    vendor = (filament.get("vendor") or {}).get("name") or ""
    material = (filament.get("material") or "").strip().upper()
    label = filament.get("name") or material or f"Spool {key}"
    name = f"{vendor} {label}".strip()
    colors = filament.get("multi_color_hexes") or filament.get("color_hex") or ""
    color = colors.split(",")[0].strip().removeprefix("#")
    if not re.fullmatch("[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", color):
        color = "8a94a3"

    initial = _number(row.get("initial_weight"))
    nominal = _number(filament.get("weight"))
    remaining = _number(row.get("remaining_weight"))
    used = _number(row.get("used_weight"))
    if remaining is None and used is not None:
        capacity = initial if initial is not None else nominal
        if capacity is not None:
            remaining = max(0.0, capacity - used)

    # Both prices are totals. Match a spool's actual cost with its actual net fill
    # and a catalog price with the nominal fill, independent of remaining stock.
    total = _number(row.get("price"))
    weight = initial or nominal
    if total is None:
        total = _number(filament.get("price"))
        weight = nominal or initial
    price = total * 1000 / weight if total is not None and weight else None
    if price is not None:
        price = round(price, 2) if math.isfinite(price) else None
    return {
        "id": key,
        "name": name[:160],
        "material": material[:64],
        "color": "#" + color[:6].lower(),
        "remaining": remaining,
        "price": price,
    }


async def _request(spool_id=None, grams=None):
    url = _endpoint()
    changing = spool_id is not None
    if changing:
        url += f"/{spool_id}/use"
    kwargs = {"json": {"use_weight": grams}} if changing else {"params": {"allow_archived": "false"}}
    try:
        async with (
            asyncio.timeout(12),
            httpx.AsyncClient(
                timeout=httpx.Timeout(8, connect=4),
                trust_env=False,
                follow_redirects=False,
                verify=ssl.create_default_context() if os.getenv("SSL_CERT_FILE") else True,
                headers={"Accept": "application/json", "Accept-Encoding": "identity"},
            ) as client,
        ):
            async with client.stream("PUT" if changing else "GET", url, **kwargs) as response:
                if response.status_code != 200:
                    raise ValueError
                payload = bytearray()
                async for block in response.aiter_bytes(65536):
                    if len(payload) + len(block) > 8 * 1024 * 1024:
                        raise ValueError
                    payload.extend(block)
        data = json.loads(payload)
        if changing:
            updated = _normalize(data)
            if updated["id"] != spool_id:
                raise ValueError
            return updated
        if not isinstance(data, list):
            raise ValueError
        return [_normalize(row) for row in data if not row.get("archived")]
    except (
        TimeoutError,
        OSError,
        httpx.HTTPError,
        httpx.InvalidURL,
        ValueError,
        TypeError,
        AttributeError,
        KeyError,
        RecursionError,
        OverflowError,
    ):
        # Spoolman's PUT increments a counter. Never retry it automatically after
        # an unconfirmed response, as the first request may have committed.
        if changing:
            raise ValueError(
                "Usage could not be confirmed. Check Spoolman before recording again."
            ) from None
        raise ValueError("Could not load spools. Check SPOOLMAN_URL and the Spoolman service.") from None


async def list_spools() -> list[dict]:
    """Return active spools, with unknown price or remaining mass represented by None."""
    return await _request()


async def use(spool_id: int, grams: float) -> dict:
    """Record one confirmed usage in grams. Call only after explicit user action."""
    amount = _number(grams)
    if type(spool_id) is not int or spool_id <= 0:
        raise ValueError("Choose a valid spool.")
    if amount is None or not 0 < amount <= 100_000:
        raise ValueError("Enter a positive weight of at most 100,000 grams.")
    return await _request(spool_id, amount)
