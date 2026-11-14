"""Prepaid power estimate.

The legacy ``tasks/prepaid_power_calc/main.py`` was never finished (it printed rows, rewrote the CSV
inside the loop and the menu called the module as if it were a function). This implements what it was
meant to do: list the prepaid apartments, count the missionaries living in each, estimate the weekly
and per-period power cost, and export a CSV.

Apartments come from the ``apartments`` table (prepaid_power ticked, active) and occupants from the
``missionaries`` table (transfer instance) by house id.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

CSV_FIELDS = ["ID", "apartment_name", "estimated_weekly_energy_cost", "total_period_cost", "meter_number"]
# Column names tried (in order) for the meter number (store schema first, then old MySQL names).
_METER_COLUMNS = ("power_meter", "prepaid_meter_id", "prepaid_meter_number", "power_meter_id", "meter_number")


@dataclass
class PrepaidApartment:
    id: str                  # shown as ID: the apartment code (old data: first column)
    code: str                # apartment code (3 digit house code)
    name: str
    meter: str
    occupants: int = 0
    house_id: str = ""       # IMOS house id, when set on the apartment
    weekly: int | None = None        # estimated weekly cost (XOF), None = not estimated
    manual: bool = False             # True when the user typed the weekly cost

    def period_total(self, weeks: int) -> int | None:
        return period_total(self.weekly, weeks)


def period_total(weekly: int | None, weeks: int) -> int | None:
    if weekly is None:
        return None
    return int(weekly) * int(weeks)


def default_weekly(occupants: int, rate: int | None) -> int | None:
    """Occupants x rate per missionary per week; blank when no rate was entered."""
    if rate is None:
        return None
    return int(occupants) * int(rate)


def apartments_from_rows(rows: Iterable[dict]) -> list[PrepaidApartment]:
    """Normalise ``apartments`` rows (or old ``SELECT *`` rows). Missing columns become empty text."""
    out = []
    for row in rows:
        if not row:
            continue
        meter = ""
        for col in _METER_COLUMNS:
            if row.get(col):
                meter = str(row[col]).strip()
                break
        if "code" in row or "name" in row:          # record-store apartment
            code = str(row.get("code") or "").strip()
            out.append(PrepaidApartment(id=code, code=code, name=str(row.get("name") or "").strip(), meter=meter,
                                        house_id=str(row.get("house_id") or "").strip()))
            continue
        first = next(iter(row.values()))
        out.append(PrepaidApartment(
            id=str(first if first is not None else ""),
            code=str(row.get("appt_code") or "").strip(),
            name=str(row.get("appt_name") or "").strip(),
            meter=meter,
        ))
    return out


def apply_counts(apartments: Sequence[PrepaidApartment], counts: dict[str, int]) -> None:
    """Occupants per apartment. ``counts`` is house_id -> missionaries. The transfer instance stores
    the 3 digit house code, so match the apartment's house id first, then its id, then its code."""
    for a in apartments:
        a.occupants = int((a.house_id and counts.get(a.house_id)) or counts.get(a.id) or counts.get(a.code) or 0)


def recalc(apartments: Sequence[PrepaidApartment], rate: int | None) -> None:
    """Refresh the estimated weekly cost of every apartment the user has not typed a number for."""
    for a in apartments:
        if not a.manual:
            a.weekly = default_weekly(a.occupants, rate)


def grand_total(apartments: Iterable[PrepaidApartment], weeks: int) -> int:
    return sum(a.period_total(weeks) or 0 for a in apartments)


def occupant_counts(missionaries: Iterable[dict]) -> dict[str, int]:
    """house_id -> number of missionaries (blank house ids ignored)."""
    counts: dict[str, int] = {}
    for r in missionaries:
        h = str(r.get("house_id") or "").strip()
        if h:
            counts[h] = counts.get(h, 0) + 1
    return counts


def fetch_prepaid(store) -> list[PrepaidApartment]:
    rows = store.list("apartments", filter=lambda r: bool(r.get("prepaid_power")) and r.get("active") is not False)
    apartments = apartments_from_rows(rows)
    apply_counts(apartments, occupant_counts(store.list("missionaries")))
    return apartments


def csv_rows(apartments: Iterable[PrepaidApartment], weeks: int) -> list[dict]:
    out = []
    for a in apartments:
        total = a.period_total(weeks)
        out.append({
            "ID": a.id, "apartment_name": a.name,
            "estimated_weekly_energy_cost": "" if a.weekly is None else a.weekly,
            "total_period_cost": "" if total is None else total,
            "meter_number": a.meter,
        })
    return out


def write_csv(path: str | Path, apartments: Iterable[PrepaidApartment], weeks: int) -> int:
    """Write the CSV once, after all rows are computed (the legacy code rewrote it per apartment)."""
    rows = csv_rows(apartments, weeks)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        w.writerows(rows)
    return len(rows)


def to_tsv(apartments: Iterable[PrepaidApartment], weeks: int) -> str:
    """Tab separated text (header + rows) for pasting into Excel."""
    lines = ["\t".join(CSV_FIELDS)]
    for r in csv_rows(apartments, weeks):
        lines.append("\t".join(str(r[k]) for k in CSV_FIELDS))
    return "\n".join(lines)
