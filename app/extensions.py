"""Declarative mobile add-ons. No scripts, arbitrary keys, network or G-code."""

import hashlib
import json
import re

from . import orca, store

KEYS = frozenset(
    "infill pattern walls top bottom seam supports brim brim_width ironing skirt wall_generator".split()
)
CATALOG = [
    dict(
        name="Stronger walls",
        version=1,
        changes=dict(walls=5, top=5, bottom=5, pattern="gyroid", infill=25),
    ),
    dict(name="Flat top finish", version=1, changes=dict(ironing="topmost", top=6, seam="back")),
    dict(name="Tall part grip", version=1, changes=dict(brim="outer", brim_width=8, skirt=2)),
    dict(
        name="Light prototype",
        version=1,
        changes=dict(walls=2, top=3, bottom=3, infill=10, pattern="adaptivecubic"),
    ),
]


def validate(entry):
    if (
        not isinstance(entry, dict)
        or set(entry) != {"version", "name", "changes"}
        or type(entry["version"]) is not int
        or entry["version"] != 1
        or not isinstance(entry["name"], str)
        or not re.fullmatch(r"[\w][\w .()+-]{0,49}", entry["name"])
    ):
        raise ValueError("Choose a ForgeSlice version 1 add-on with a short name and changes.")
    changes = entry["changes"]
    if not isinstance(changes, dict) or not changes or changes.keys() - KEYS:
        raise ValueError("This add-on requests unsupported settings or permissions.")
    options = orca.validate_options(changes)
    return {**entry, "changes": {k: options[k] for k in changes}}


def install(entry):
    entry = validate(entry)
    digest = hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()[:20]
    if not store.get("addons", digest) and len(store.records("addons")) >= 50:
        raise ValueError("Remove an add-on before installing another.")
    return store.put("addons", dict(entry, id=digest))


def available():
    rows = []
    for item in store.records("addons"):
        try:
            validate({k: item.get(k) for k in ("version", "name", "changes")})
        except ValueError:
            rows.append({"name": item["name"], "id": item["id"], "changes": {}, "disabled": True})
        else:
            rows.append(item)
    return rows
