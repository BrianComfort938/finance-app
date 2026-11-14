"""One-time import of the old data into the new record store.

Sources
  * the old MySQL databases (Settings -> Old MySQL database): transactions_YYYY, checks, checks_2025,
    transfer_instance_table, apartment_utility_information, utilities.`utility-bills`
  * the working-fund Review Page's local folder: workingfund.db, transaction-backup.csv, app_settings.json
  * the working-fund CLI's analyse_history.csv

Everything is mapped by pure functions (``map_*``), checked for duplicates against what is already in
the store, previewed, and only then written.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable

from ..store import codec

DEFAULT_WF_FOLDER = Path.home() / "Documents" / "finance" / "working-fund" / "local"
DEFAULT_ANALYSE_CSV = (Path.home() / "Documents" / "finance_cli" / "tasks" / "working_fund_cli"
                       / "analyse_history.csv")

METHOD_CODES = {"0": "cash", "1": "wave", "2": "orange"}
CHECK_STATUS = {0: "drafted", 1: "receipted", 2: "journaled"}
UTILITY_VENDORS = ("COMPAGNIE IVOIRIENNE", "CIE", "SODECI")
# working-fund prf_export.CASH_ROWS: spreadsheet row -> note/coin value
CASH_ROWS = {3: 10000, 4: 5000, 5: 2000, 6: 1000, 7: 500, 8: 500, 9: 200, 10: 100, 11: 50, 12: 25, 13: 10, 14: 5}


# ============================================================================ small helpers
def _s(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _int(v: Any) -> int | None:
    if v is None or v == "":
        return None
    try:
        return codec.encode_value("money", v)
    except (ValueError, TypeError):
        return None


def _date(v: Any) -> str | None:
    if v in (None, ""):
        return None
    if isinstance(v, (dt.datetime, dt.date)):
        return codec.encode_value("date", v)
    s = str(v).strip()
    for fmt in ("%d-%m-%Y", "%d %b %Y"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    try:
        return codec.encode_value("date", s)
    except ValueError:
        try:
            return codec.encode_value("date", s[:10])
        except ValueError:
            return None


def _datetime(v: Any) -> str | None:
    if v in (None, ""):
        return None
    try:
        return codec.encode_value("datetime", v)
    except ValueError:
        return None


def norm_period(v: Any) -> str:
    """'7' / '07' / 7 -> '007'. Non-numeric periods are kept as typed."""
    s = _s(v)
    return s.zfill(3) if s.isdigit() else s


def norm_method(v: Any) -> str | None:
    s = _s(v).lower()
    if not s:
        return None
    if s in METHOD_CODES:
        return METHOD_CODES[s]
    if s in ("cash", "especes", "espèces", "wave", "orange", "check", "transfer", "other"):
        return {"especes": "cash", "espèces": "cash"}.get(s, s)
    return "other"


def norm_account(v: Any) -> str:
    s = _s(v)
    return s.zfill(2) if s.isdigit() and len(s) <= 2 else s


def tx_fingerprint(row: dict) -> tuple:
    """Detects the same working-fund transaction coming from two sources."""
    return (row.get("date") or "", _s(row.get("beneficiary")).lower(), _int(row.get("amount")) or 0,
            _s(row.get("description")).lower())


# ============================================================================ mappers
def map_legacy_transaction(r: dict) -> dict:
    """working_fund_db.transactions_YYYY row -> transactions."""
    return {
        "date": _date(r.get("date")) or dt.date.today().isoformat(),
        "period": norm_period(r.get("wf_period")) or "000",
        "beneficiary": _s(r.get("beneficiary")) or "(unknown)",
        "description": _s(r.get("description")),
        "amount": _int(r.get("amount")) or 0,
        "account_code": norm_account(r.get("account")),
        "method": norm_method(r.get("method")),
        "notes": _s(r.get("notes")) or None,
        "recorded_at": _datetime(r.get("date")),
        "source": "import",
    }


def map_checks_2025(r: dict) -> dict:
    """checks_db.checks_2025 row -> checks."""
    vendor = _s(r.get("vendor")) or "(unknown)"
    status = CHECK_STATUS.get(_int(r.get("status")) if _int(r.get("status")) is not None else 0, "drafted")
    is_utility = any(v in vendor.upper() for v in UTILITY_VENDORS)
    return {
        "check_number": _s(r.get("check_number")) or None,
        "date": _date(r.get("date")),
        "vendor": vendor,
        "description": _s(r.get("description")),
        "amount": _int(r.get("amount")) or 0,
        "payment_type": "utility" if is_utility else "check",
        "status": status,
    }


def map_payment_checks(rows: Iterable[dict]) -> list[dict]:
    """working_fund_db.checks (one row per line) -> one checks record per check number + payee."""
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        key = (_s(r.get("check_number")), _s(r.get("beneficiary")).upper())
        groups.setdefault(key, []).append(r)
    out = []
    for (number, payee), lines in groups.items():
        items = [{"description": _s(x.get("description")), "amount": _int(x.get("amount")) or 0,
                  "account": norm_account(x.get("account"))} for x in lines]
        out.append({
            "check_number": number or None,
            "vendor": _s(lines[0].get("beneficiary")) or "(unknown)",
            "description": "; ".join(i["description"] for i in items if i["description"]),
            "amount": sum(i["amount"] for i in items),
            "account_code": items[0]["account"] or None,
            "payment_type": "check",
            "status": "drafted",
            "lines": items,
        })
    return out


MISSIONARY_COLUMNS = {
    "missionary_full_name": "full_name", "email": "email", "companions_position": "companions",
    "current_age": "age", "medical_id": "medical_id", "missionary_assignment": "assignment",
    "missionary_arrival_date": "arrival_date", "missionary_birthday": "birthday",
    "missionary_citizenship_country": "citizenship", "missionary_id": "missionary_id",
    "missionary_languages": "languages", "missionary_last_name": "last_name",
    "missionary_first_name": "first_name", "missionary_middle_name": "middle_name",
    "missionary_official_name": "official_name", "missionary_status": "status", "missionary_type": "type",
    "position": "position", "district": "district", "teaching_area_email_address": "area_email",
    "teaching_area_name": "area", "teaching_area_phone": "area_phone", "zone": "zone",
    "missionary_mtc_date": "mtc_date", "missionary_release_date": "release_date",
    "position_abbreviation": "position_abbreviation", "cie_identifier": "cie_identifier",
    "sodeci_identifier": "sodeci_identifier", "house_id": "house_id", "house_name": "house_name",
    "balance": "balance",
}
_MISSIONARY_DATES = {"arrival_date", "birthday", "mtc_date", "release_date"}
_MISSIONARY_INTS = {"age", "balance"}


def map_missionary(r: dict) -> dict:
    out: dict[str, Any] = {}
    for legacy, new in MISSIONARY_COLUMNS.items():
        if legacy not in r:
            continue
        v = r[legacy]
        if new in _MISSIONARY_DATES:
            out[new] = _date(v)
        elif new in _MISSIONARY_INTS:
            out[new] = _int(v)
        else:
            out[new] = _s(v) or None
    return out


def map_apartment(r: dict) -> dict:
    """apartment_utility_information row -> apartments. The first column of that table is the
    apartment number the old prepaid-power script matched against the transfer-instance house_id."""
    keys = list(r.keys())
    first = r.get(keys[0]) if keys else None
    code = _s(r.get("appt_code")) or _s(first)
    out = {
        "code": code or None,
        "name": _s(r.get("appt_name")) or (f"Apartment {code}" if code else "(unnamed)"),
        "power_meter": _s(r.get("power_meter_id")) or None,
        "water_meter": _s(r.get("water_meter_id")) or None,
        "prepaid_power": bool(_int(r.get("prepaid_power_bol")) or 0) if "prepaid_power_bol" in r else None,
        "house_id": _s(r.get("house_id")) or (_s(first) if keys and keys[0] not in ("appt_code", "appt_name") else None),
        "active": True,
    }
    for extra in ("zone", "area", "city", "landlord", "landlord_phone", "notes"):
        if _s(r.get(extra)):
            out[extra] = _s(r.get(extra))
    for extra in ("monthly_rent", "capacity", "deposit_paid"):
        if _int(r.get(extra)) is not None:
            out[extra] = _int(r.get(extra))
    return out


def map_utility_bill(r: dict) -> dict:
    """utilities.`utility-bills` row -> utility_bills."""
    name = _s(r.get("apartment-name"))
    m = re.search(r"#\s*(\w+)\s*$", name)
    return {
        "kind": "power" if _int(r.get("is-power")) else "water",
        "apartment": name or None,
        "apartment_code": m.group(1) if m else None,
        "meter": _s(r.get("meter-id")) or None,
        "amount": _int(r.get("amount")),
        "due_date": _s(r.get("deadline")) or None,
        "status": "unpaid",
    }


def map_wf_local(r: dict, mission_key: str) -> dict | None:
    """working-fund Review Page row (workingfund.db / transaction-backup.csv) -> transactions.
    Returns None for another mission's row."""
    mission = _s(r.get("mission")).lower()
    if mission_key and mission and mission != mission_key.lower():
        return None
    recorded = _datetime(r.get("recorded_at"))
    loc = r.get("location")
    if isinstance(loc, str) and loc.strip():
        try:
            loc = json.loads(loc)
        except ValueError:
            loc = None
    return {
        "date": (recorded or "")[:10] or dt.date.today().isoformat(),
        "period": norm_period(r.get("fund_period")) or "000",
        "beneficiary": _s(r.get("beneficiary")) or "(unknown)",
        "description": _s(r.get("description")),
        "amount": _int(r.get("amount")) or 0,
        "account_code": norm_account(r.get("account_code")),
        "method": norm_method(r.get("method")),
        "recorded_at": recorded,
        "cloud_id": _s(r.get("transaction_id")) or None,
        "signed": bool(_int(r.get("signed")) or 0) if r.get("signed") not in (None, "") else None,
        "location": loc or None,
        "source": "import",
    }


def map_fund_starts(starts: dict, mission_key: str) -> list[dict]:
    out = []
    for key, value in (starts or {}).items():
        mission, _, period = str(key).partition(":")
        if mission_key and mission.lower() != mission_key.lower():
            continue
        out.append({"period": norm_period(period), "start_amount": _int(value)})
    return out


def map_cash_counts(store: dict, mission_key: str) -> list[dict]:
    out = []
    for key, entry in (store or {}).items():
        mission, _, period = str(key).partition(":")
        if mission_key and mission.lower() != mission_key.lower() or not isinstance(entry, dict):
            continue
        counts = {str(k): _int(v) or 0 for k, v in (entry.get("counts") or {}).items()}
        cash = sum(CASH_ROWS.get(int(k), 0) * n for k, n in counts.items() if k.isdigit())
        wave, orange = _int(entry.get("wave")) or 0, _int(entry.get("orange")) or 0
        out.append({
            "period": norm_period(period), "counted_at": _datetime(entry.get("updatedAt")),
            "counts": counts, "cash_total": cash, "wave": {"Wave": wave}, "wave_total": wave,
            "orange": orange, "total": cash + wave + orange, "notes": "Imported from the working-fund Review Page",
        })
    return out


def map_analyse_row(r: dict | list) -> dict | None:
    """analyse_history.csv line (date dd-mm-YYYY, balance, expenses, difference[, wf_period])."""
    vals = list(r.values()) if isinstance(r, dict) else list(r)
    if len(vals) < 4:
        return None
    date = _date(vals[0])
    if not date:
        return None
    return {"date": date, "balance": _int(vals[1]), "expenses": _int(vals[2]), "difference": _int(vals[3]),
            "period": norm_period(vals[4]) if len(vals) > 4 and _s(vals[4]) else None,
            "notes": "Imported from analyse_history.csv"}


# ============================================================================ readers
@dataclass
class Source:
    """One thing to import: rows already mapped to a store table."""
    name: str
    table: str
    rows: list[dict]
    skipped_other_mission: int = 0
    note: str = ""


def mysql_transaction_tables(cfg) -> list[str]:
    from ..core.db import Database
    rows = Database(cfg, "working_fund").query("SHOW TABLES")
    names = [str(list(r.values())[0]) for r in rows]
    return sorted(n for n in names if re.fullmatch(r"transactions_\d{4}", n))


def read_mysql(cfg, transaction_tables: Iterable[str], include: set[str], log: Callable[[str], None]) -> list[Source]:
    """include: subset of {'checks', 'checks_db', 'missionaries', 'apartments', 'utility_bills'}."""
    from ..core.db import Database, safe_ident
    out: list[Source] = []
    wf = Database(cfg, "working_fund")
    for name in transaction_tables:
        rows = wf.query(f"SELECT * FROM `{safe_ident(name)}`")
        out.append(Source(f"MySQL {name}", "transactions", [map_legacy_transaction(r) for r in rows]))
        log(f"{name}: {len(rows)} rows")
    if "checks" in include:
        try:
            tname = safe_ident(cfg.get("finance.payment_checks_table") or "checks")
            rows = wf.query(f"SELECT * FROM `{tname}`")
            out.append(Source(f"MySQL {tname}", "checks", map_payment_checks(rows)))
        except Exception as e:  # noqa: BLE001
            log(f"Skipped payments: {e}")
    if "checks_db" in include:
        try:
            tname = safe_ident(cfg.get("finance.checks_table") or "checks_2025")
            rows = Database(cfg, "checks").query(f"SELECT * FROM `{tname}`")
            out.append(Source(f"MySQL {tname}", "checks", [map_checks_2025(r) for r in rows]))
        except Exception as e:  # noqa: BLE001
            log(f"Skipped checks: {e}")
    if "missionaries" in include:
        try:
            rows = Database(cfg, "mission").query("SELECT * FROM transfer_instance_table")
            out.append(Source("MySQL transfer_instance_table", "missionaries", [map_missionary(r) for r in rows]))
        except Exception as e:  # noqa: BLE001
            log(f"Skipped missionaries: {e}")
    if "apartments" in include:
        try:
            rows = Database(cfg, "mission").query("SELECT * FROM apartment_utility_information")
            out.append(Source("MySQL apartment_utility_information", "apartments", [map_apartment(r) for r in rows]))
        except Exception as e:  # noqa: BLE001
            log(f"Skipped apartments: {e}")
    if "utility_bills" in include:
        try:
            rows = Database(cfg, "utilities").query("SELECT * FROM `utility-bills`")
            out.append(Source("MySQL utility-bills", "utility_bills", [map_utility_bill(r) for r in rows]))
        except Exception as e:  # noqa: BLE001
            log(f"Skipped bills: {e}")
    return out


def read_working_fund_folder(folder: Path, mission_key: str) -> list[Source]:
    folder = Path(folder)
    out: list[Source] = []
    tx_rows: list[dict] = []
    other = 0
    seen_ids: set[str] = set()
    db = folder / "workingfund.db"
    if db.exists():
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            for r in con.execute("SELECT * FROM transactions ORDER BY id"):
                m = map_wf_local(dict(r), mission_key)
                if m is None:
                    other += 1
                    continue
                tx_rows.append(m)
                if m.get("cloud_id"):
                    seen_ids.add(m["cloud_id"])
        finally:
            con.close()
    backup = folder / "transaction-backup.csv"
    if backup.exists():
        with open(backup, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("transaction_id") and r["transaction_id"] in seen_ids:
                    continue
                m = map_wf_local(r, mission_key)
                if m is None:
                    other += 1
                    continue
                tx_rows.append(m)
    if tx_rows or other:
        out.append(Source("Working fund transactions", "transactions", tx_rows,
                          skipped_other_mission=other))
    settings = folder / "app_settings.json"
    if settings.exists():
        try:
            data = json.loads(settings.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        starts = map_fund_starts(data.get("WF_START") or {}, mission_key)
        if starts:
            out.append(Source("Working fund periods", "fund_periods", starts))
        counts = map_cash_counts(data.get("WF_CASH") or {}, mission_key)
        if counts:
            out.append(Source("Working fund counts", "cash_counts", counts))
    return out


def read_analyse_history(path: Path) -> list[Source]:
    path = Path(path)
    if not path.exists():
        return []
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        for i, vals in enumerate(reader):
            if i == 0 and vals and not re.match(r"\d", vals[0] or ""):
                continue  # header
            m = map_analyse_row(vals)
            if m:
                rows.append(m)
    return [Source("analyse_history.csv", "balance_log", rows)] if rows else []


# ============================================================================ plan + apply
KEYS: dict[str, Callable[[dict], tuple]] = {
    "transactions": tx_fingerprint,
    "checks": lambda r: (_s(r.get("check_number")), _s(r.get("vendor")).upper(), _int(r.get("amount")) or 0),
    "missionaries": lambda r: (_s(r.get("missionary_id")),),
    "apartments": lambda r: (_s(r.get("code")),),
    "utility_bills": lambda r: (_s(r.get("meter")), _s(r.get("due_date"))),
    "fund_periods": lambda r: (norm_period(r.get("period")),),
    "cash_counts": lambda r: (norm_period(r.get("period")), _s(r.get("counted_at"))),
    "balance_log": lambda r: (_s(r.get("date")), _int(r.get("balance")), _int(r.get("expenses"))),
}


@dataclass
class PlanItem:
    source: str
    table: str
    new: list[dict] = field(default_factory=list)
    duplicates: int = 0
    other_mission: int = 0
    invalid: int = 0


def build_plan(store, sources: list[Source]) -> list[PlanItem]:
    """Work out what is new. Duplicates = already in the store, or repeated across the sources."""
    seen: dict[str, set] = {}
    plan = []
    for src in sources:
        key_fn = KEYS.get(src.table, lambda r: tuple(sorted((k, str(v)) for k, v in r.items())))
        if src.table not in seen:
            existing = set()
            for r in store.list(src.table, include_voided=True):
                existing.add(key_fn(r))
                if src.table == "transactions" and r.get("cloud_id"):
                    existing.add(("cloud", r["cloud_id"]))
            seen[src.table] = existing
        known = seen[src.table]
        item = PlanItem(src.name, src.table, other_mission=src.skipped_other_mission)
        for r in src.rows:
            k = key_fn(r)
            cloud = ("cloud", r.get("cloud_id")) if src.table == "transactions" and r.get("cloud_id") else None
            if k in known or (cloud and cloud in known):
                item.duplicates += 1
                continue
            known.add(k)
            if cloud:
                known.add(cloud)
            item.new.append(r)
        plan.append(item)
    return plan


def apply_plan(store, plan: list[PlanItem], ctx=None) -> dict[str, dict[str, int]]:
    """Write the new rows. Returns {source: {'added': n, 'failed': n}}."""
    total = sum(len(p.new) for p in plan) or 1
    done = 0
    out: dict[str, dict[str, int]] = {}
    for p in plan:
        added = failed = 0
        for i in range(0, len(p.new), 200):
            if ctx:
                ctx.check_cancelled()
            chunk = p.new[i:i + 200]
            try:
                store.insert_many(p.table, chunk, undoable=False)
                added += len(chunk)
            except Exception as e:  # noqa: BLE001 - fall back row by row to find the bad ones
                for r in chunk:
                    try:
                        store.insert(p.table, r, undoable=False)
                        added += 1
                    except Exception as e2:  # noqa: BLE001
                        failed += 1
                        if ctx:
                            ctx.warn(f"{p.source}: skipped a row: {e2}")
                if ctx and not added:
                    ctx.warn(f"{p.source}: {e}")
            done += len(chunk)
            if ctx:
                ctx.progress(done, total, f"Importing {p.source}")
        out[p.source] = {"added": added, "failed": failed}
    return out
