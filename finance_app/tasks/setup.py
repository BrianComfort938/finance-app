"""First-time setup without the window: is it needed, are the answers right, does the server connect."""
from __future__ import annotations

import re

from ..store import codec
from ..store.backends import make_backend
from ..store.schema import TABLES

SEEDED = ("accounts", "zones", "vendors")          # filled with built-in lists the first time the app opens


def has_records(store) -> bool:
    """Anything beyond the built-in lists."""
    return any(store.count(n) for n in TABLES if n not in SEEDED + ("audit_log",))


def needed(cfg, store) -> bool:
    """True on a new computer, and until a setup that was started is finished."""
    if cfg.get("setup.done"):
        return False
    if cfg.get("setup.started"):
        return True
    named = any(cfg.get(f"mission.{k}") for k in ("name", "president", "finance_secretary"))
    return not named and not has_records(store)


# ------------------------------------------------------------------ answers: each returns the value to save or raises
def text(v: str) -> str:
    v = " ".join(v.split())
    if not v:
        raise ValueError("This one can't be left empty.")
    return v


def digits(v: str) -> str:
    v = re.sub(r"\s", "", v)
    if not v.isdigit():
        raise ValueError("Numbers only.")
    return v


def period(v: str) -> str:
    v = digits(re.sub(r"(?i)^\s*wf", "", v))
    if not 1 <= int(v) <= 999:
        raise ValueError("The period is a number from 1 to 999.")
    return f"{int(v):03d}"


def amount(v: str) -> int:
    v = re.sub(r"(?i)\s|xof|f?cfa", "", v)
    if not re.fullmatch(r"\d+|\d{1,3}([.,]\d{3})+", v):
        raise ValueError("Enter a whole amount, for example 7,500,000.")
    return int(re.sub(r"[.,]", "", v))


def phone(v: str) -> str:
    v = re.sub(r"[\s.\-()]", "", v)
    v = re.sub(r"^(\+|00)225", "", v)
    if len(v) == 13 and v.startswith("225"):
        v = v[3:]
    if not re.fullmatch(r"\d{10}", v):
        raise ValueError("A phone number has 10 digits, for example 07 00 00 00 00.")
    return v


def uri(v: str) -> str:
    v = v.strip().strip("\"'").strip()
    if not v.startswith(("mongodb+srv://", "mongodb://")):
        raise ValueError("That isn't the portal address. It starts with mongodb+srv://")
    if "USER:PASSWORD" in v or "<" in v or ">" in v:
        raise ValueError("The address is missing the real user name and password.")
    return v


# ------------------------------------------------------------------ connections
def check_portal(address: str, database: str) -> None:
    """Read one record from the phone portal's database. Raises RuntimeError saying what is wrong."""
    from pymongo import MongoClient
    from pymongo.errors import ConfigurationError, InvalidURI, OperationFailure, ServerSelectionTimeoutError
    client = None
    try:
        client = MongoClient(address, serverSelectionTimeoutMS=15000)
        client[database]["transactions"].find_one({}, {"_id": 1})
    except InvalidURI:
        raise RuntimeError("Part of the address is missing or wrong. Copy the whole line again.") from None
    except OperationFailure as e:
        raise RuntimeError("The address works, but it isn't allowed to open the portal's records." if e.code == 13 else
                           "The portal refused the user name or password in the address.") from None
    except ServerSelectionTimeoutError:
        raise RuntimeError("The portal didn't answer. Check the internet connection. If that's fine, whoever runs the "
                           "portal has to allow this computer in MongoDB Atlas, under Network Access.") from None
    except ConfigurationError:
        raise RuntimeError("Couldn't find the portal. Check the internet connection and the address.") from None
    finally:
        if client is not None:
            client.close()


class ServerHasRecords(RuntimeError):
    """The server is not empty; copying this computer onto it would erase what it holds."""


def connect_server(ctx, store, cfg, spec: dict, use_existing: bool = False) -> int:
    """Test a server and add it as a second copy of the records. Returns the number of records on it.

    An empty server gets a copy of this computer. One with records is never overwritten: ``ServerHasRecords``
    is raised, and with ``use_existing`` a computer that has none of its own takes the server's instead."""
    b = make_backend(spec, cfg)
    try:
        b.test()
        held = {}
        for i, (name, t) in enumerate(TABLES.items()):
            ctx.progress(i, len(TABLES), t.label)
            b.ensure_table(t)
            held[name] = b.count(t)
        if any(n for name, n in held.items() if name != "audit_log"):
            if has_records(store):
                raise RuntimeError("Both this computer and the server have records. Add the server under "
                                   "Settings > Storage, then choose Sync > Pull to join them.")
            if not use_existing:
                raise ServerHasRecords()
            for name in SEEDED:                 # the server's lists, not a second set of the built-in ones
                if held[name]:
                    t = TABLES[name]
                    store.replace_all(name, [codec.decode_row(t, r) for r in b.all_rows(t)], note="setup")
    finally:
        b.close()
    before = cfg.get("storage") or {}
    conf = store.storage_config()
    conf["backends"] = [x for x in conf["backends"] if x["id"] != spec["id"]] + [{**spec, "enabled": True}]
    cfg.set("storage", conf)
    store.reload()
    try:
        if spec["id"] not in store.backends:
            raise RuntimeError(store.backend_errors.get(spec["id"], "The server isn't available."))
        progress = lambda i, n, label: ctx.progress(i, n, label)      # noqa: E731
        if any(held.values()):
            store.pull_all(spec["id"], progress=progress)
        store.push_all(spec["id"], tables=[n for n in TABLES if n != "audit_log"], progress=progress)
    except Exception:
        cfg.set("storage", before)
        store.reload()
        raise
    cfg.save()
    return sum(store.count(n) for n in TABLES if n != "audit_log")


def change_glbu(store, old: str, new: str) -> None:
    """The built-in accounts were filled in with the default GLBU; follow a change to it."""
    changes = {a["id"]: {"glbu": new} for a in store.list("accounts") if str(a.get("glbu") or "") == old != new}
    if changes:
        store.bulk_update("accounts", changes, note="setup")
