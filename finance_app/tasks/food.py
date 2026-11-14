"""Food orders for conferences: headcounts from the roster and the French message for the vendor.

Port of tasks/food_commands (calculate_and_message.py, queries/ZC.sql, MLC.sql, to_bring_lists/events.md).

Headcounts are counted from the ``missionaries`` table (transfer instance) with the same rules as the
old SQL. Conference locations and dates come from Settings -> Mission (``mission.conferences``); the
zones that go to each location come from Settings -> Zones (``conference_group``), falling back to the
built-in groups below.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

ZONE_CONFERENCES = "Zone conferences"
MLC = "MLC"
OTHER = "Other"
EVENTS = [ZONE_CONFERENCES, MLC, OTHER]

DEFAULT_PICKUP = "11h00"

# location, default date (dd/mm), zones counted (regular expression, matched anywhere in the zone name)
ZC_LOCATIONS = [
    ("Aboisso", "13/01", "ABOISSO|MAFFERE"),
    ("Grand-Bassam", "14/01", "BONOUA|PORT BOUET|GRAND-BASSAM"),
    ("Cocody", "15/01", "BINGERVILLE|COCODY|KOUMASSI"),
    ("Dokui", "16/01", "QUATRE ETAGE|DOKUI|ALEPE"),      # 'QUATRE ETAGE' also matches 'QUATRE ETAGES'
]

# Same counting as queries/ZC.sql: in-field missionaries in the zones + 14 office staff + 1.
ZC_EXTRA = 15
# Same as queries/MLC.sql: zone leaders + sister training leaders (in-field) + 6 + 3 + 5 others.
MLC_POSITION = "Zone|Sister Training"
MLC_EXTRA = 6 + 3 + 5


@dataclass
class Location:
    name: str
    date: str
    pattern: str          # regular expression tested against the zone name (case-insensitive)

CHECKLISTS = {
    ZONE_CONFERENCES: [
        "Speaker", "Projector", "Tech suitcase", "Payment request forms", "500k in cash", "Honesty slips",
        "Water jugs", "Plastic forks", "Water dispenser", "Paper towels", "Garbage bags", "Toilet paper",
        "Pens", "Stapler", "Copy of Sister Crane's command sheet",
    ],
    MLC: [],
    OTHER: [],
}
TRANSFER_CHECKLIST = ["Water jug dispenser", "Water jugs"]


@dataclass
class Order:
    total: int
    tchep: int
    alloco: int
    bessap: int
    ment_au_lait: int


def order_quantities(total: int) -> Order:
    """Plates to order for ``total`` people (always rounded up)."""
    if total < 0:
        raise ValueError("Headcount cannot be negative.")
    return Order(
        total=total,
        tchep=(total + 1) // 2,                 # ceil(total / 2)
        alloco=(total + 1) // 2,                # ceil(total / 2)
        bessap=(3 * total + 3) // 4,            # ceil(total * 0.75)
        ment_au_lait=(total + 3) // 4,          # ceil(total * 0.25)
    )


def vendor_message(total: int, event_date: str, pickup: str = DEFAULT_PICKUP) -> str:
    """The French order message - same wording as the legacy ``message()``."""
    o = order_quantities(total)
    return (f"-- COMMANDE POUR LE {event_date} -- \n Tchep au poulet: {o.tchep} \n "
            f"Alloco au poulet avec des frites: {o.alloco} \n Bessap: {o.bessap} \n "
            f"Ment-au-lait: {o.ment_au_lait} \n Nous pouvons la prendre à {pickup} pile le {event_date}")


def conference_locations(conferences: Iterable[dict] | None = None,
                         zones: Iterable[dict] | None = None) -> list[Location]:
    """Zone-conference locations.

    ``conferences`` = Settings -> Mission list of {name, date} (the built-in four when empty).
    ``zones`` = rows of the zones table: zones whose ``conference_group`` equals a location name go to
    that location; a location with no grouped zones keeps its built-in pattern (or its own name).
    """
    defaults = {n.lower(): (d, pat) for n, d, pat in ZC_LOCATIONS}
    confs = [c for c in (conferences or []) if isinstance(c, dict) and str(c.get("name") or "").strip()]
    if not confs:
        confs = [{"name": n, "date": d} for n, d, _ in ZC_LOCATIONS]
    grouped: dict[str, list[str]] = {}
    for z in zones or []:
        if z.get("active") is False:
            continue
        group = str(z.get("conference_group") or "").strip().lower()
        name = str(z.get("name") or "").strip()
        if group and name:
            grouped.setdefault(group, []).append(name)
    out = []
    for c in confs:
        name = str(c["name"]).strip()
        key = name.lower()
        date = str(c.get("date") or defaults.get(key, ("", ""))[0] or "")
        if grouped.get(key):
            pattern = "^(?:" + "|".join(re.escape(z) for z in grouped[key]) + ")$"
        elif key in defaults:
            pattern = defaults[key][1]
        else:
            pattern = re.escape(name)
        out.append(Location(name, date, pattern))
    return out


def default_rows(event: str, locations: list[Location] | None = None) -> list[dict]:
    """Starting table rows for an event type."""
    if event == ZONE_CONFERENCES:
        return [{"name": loc.name, "date": loc.date, "total": ""} for loc in (locations or conference_locations())]
    if event == MLC:
        return [{"name": MLC, "date": "", "total": ""}]
    return [{"name": "Event", "date": "", "total": ""}]


def parse_headcount(text) -> int:
    s = str(text).strip()
    if not s.isdigit():
        raise ValueError("Headcount must be a whole number.")
    return int(s)


def _in_field(m: dict) -> bool:
    return str(m.get("status") or "").strip().lower() == "in-field"


def zone_conference_total(missionaries: Iterable[dict], pattern: str) -> int:
    """In-field missionaries whose zone matches ``pattern`` + office staff (the ZC.sql TOTAL column)."""
    rx = re.compile(pattern, re.IGNORECASE)
    n = sum(1 for m in missionaries if _in_field(m) and rx.search(str(m.get("zone") or "")))
    return n + ZC_EXTRA


def mlc_total(missionaries: Iterable[dict]) -> int:
    """Zone leaders + sister training leaders in the field + others (the MLC.sql TOTAL)."""
    rx = re.compile(MLC_POSITION, re.IGNORECASE)
    return sum(1 for m in missionaries if _in_field(m) and rx.search(str(m.get("position") or ""))) + MLC_EXTRA


def fetch_zone_conference_totals(missionaries: Iterable[dict], locations: list[Location] | None = None) -> dict[str, int]:
    """Location -> total people (in-field missionaries in those zones + office)."""
    people = list(missionaries)
    return {loc.name: zone_conference_total(people, loc.pattern) for loc in (locations or conference_locations())}


def fetch_headcounts(store, event: str, cfg=None) -> dict[str, int]:
    """Headcounts keyed by the table row name, counted from the missionaries table. 'Other' has no count."""
    if event == OTHER:
        raise ValueError("No automatic count for this event.")
    people = store.list("missionaries")
    if not people:
        raise ValueError("No missionaries. Update the roster first.")
    if event == ZONE_CONFERENCES:
        locations = conference_locations(cfg.get("mission.conferences") if cfg is not None else None,
                                         store.list("zones"))
        return fetch_zone_conference_totals(people, locations)
    if event == MLC:
        return {MLC: mlc_total(people)}
    raise ValueError(f"Unknown event {event!r}")
