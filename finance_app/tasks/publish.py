"""Publish the app's settings to the phone portal (MongoDB ``system_settings``).

The portal (docs/app.js, branch feature/desktop-app-config) reads ``GET /api/config?mission=``
which returns the ``config_<mission>`` document, and the Wave balance from ``wave_balance_<mission>``
(the same document api/balance.js already reads and writes).
"""
from __future__ import annotations

import datetime as dt

from ..core import accounts
from ..core.runner import TaskContext
from . import wf_close


def mission_key(cfg) -> str:
    key = (cfg.get("mission.cloud_key") or "").strip().lower()
    if key not in ("east", "south", "north"):
        raise ValueError("Set the cloud key first.")
    return key


def build_config(store, cfg) -> dict:
    """{_id, mission, accounts: [{code, name}], zones: [{name, id, santeGid}]} - the portal's lists."""
    m = mission_key(cfg)
    accts = [{"code": a.code, "name": f"{a.dept}-{a.acct} {a.name}"} for a in accounts.all_accounts()]
    zones = []
    for z in store.list("zones"):
        if z.get("active") is False or not z.get("sheet_id"):
            continue
        item = {"name": str(z.get("name") or "").title(), "id": z["sheet_id"]}
        gid = str(z.get("sante_gid") or "").strip()
        if gid.isdigit():
            item["santeGid"] = int(gid)
        zones.append(item)
    zones.sort(key=lambda z: z["name"])
    return {"_id": f"config_{m}", "mission": m, "accounts": accts, "zones": zones}


def wave_figures(store, cfg) -> dict:
    """The Wave balance to publish: the latest cash count's Wave total if there is one, else calculated."""
    from . import working_fund as wf
    period = wf.current_period(cfg)
    balances = [b for b in wf_close.wave_balances(store) if not b["name"].startswith("(")]
    count = wf_close.latest_cash_count(store, period) if period else None
    if count and count.get("wave_total") is not None:
        per = count.get("wave") or {}
        return {"value": int(count["wave_total"]), "source": f"cash count of {str(count.get('counted_at'))[:16]}",
                "accounts": [{"name": k, "balance": int(v)} for k, v in per.items()]}
    return {"value": sum(b["balance"] for b in balances), "source": "calculated from opening balances",
            "accounts": [{"name": b["name"], "balance": b["balance"]} for b in balances]}


def publish(ctx: TaskContext | None, cfg, payload: dict, wave: dict | None, collection=None) -> list[str]:
    """Upsert the documents. ``collection`` = the system_settings collection (tests inject mongomock)."""
    if collection is None:
        from .wf_cloud import MongoSource
        collection = MongoSource(cfg).settings_collection
    now = dt.datetime.now(dt.timezone.utc)
    m = payload["mission"]
    done = []
    doc = {k: v for k, v in payload.items() if k != "_id"}
    collection.update_one({"_id": payload["_id"]}, {"$set": {**doc, "updatedAt": now}}, upsert=True)
    done.append(payload["_id"])
    if wave is not None:
        collection.update_one({"_id": f"wave_balance_{m}"},
                              {"$set": {"value": int(wave["value"]), "mission": m, "updatedAt": now}}, upsert=True)
        collection.update_one({"_id": f"wave_accounts_{m}"},
                              {"$set": {"accounts": wave.get("accounts", []), "mission": m, "updatedAt": now}},
                              upsert=True)
        done += [f"wave_balance_{m}", f"wave_accounts_{m}"]
    if ctx:
        ctx.ok(f"Published to the phone portal: {', '.join(done)}")
    return done


def publish_wave_only(ctx: TaskContext | None, cfg, store, collection=None) -> dict:
    wave = wave_figures(store, cfg)
    m = mission_key(cfg)
    if collection is None:
        from .wf_cloud import MongoSource
        collection = MongoSource(cfg).settings_collection
    now = dt.datetime.now(dt.timezone.utc)
    collection.update_one({"_id": f"wave_balance_{m}"},
                          {"$set": {"value": int(wave["value"]), "mission": m, "updatedAt": now}}, upsert=True)
    collection.update_one({"_id": f"wave_accounts_{m}"},
                          {"$set": {"accounts": wave["accounts"], "mission": m, "updatedAt": now}}, upsert=True)
    if ctx:
        ctx.ok(f"Wave balance {wave['value']:,} XOF published ({wave['source']}).")
    return wave


def summary_text(payload: dict, wave: dict | None) -> str:
    lines = [f"Mission {payload['mission']}",
             f"Accounts {len(payload['accounts'])}",
             f"Zones {len(payload['zones'])}"]
    if wave is not None:
        lines.append(f"Wave {wave['value']:,}")
    return "\n".join(lines)
