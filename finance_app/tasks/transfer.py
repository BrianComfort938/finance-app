"""Transfer instance: download the roster + balances from IMOS / CARD into the ``missionaries`` table.

Port of tasks/transfer_instance/main.py (transfer_instance class, update_transfer_instance,
update_transfer, dev). Differences from the legacy script:

* the xlsx files are read directly (no CSV round trip) and old downloads are cleared first;
* the table is replaced in ONE step (store.replace_all - one transaction on SQL stores) instead of
  TRUNCATE + INSERT, so a failure leaves the previous data untouched; a roster-only refresh keeps the
  stored balances, and a missionary keeps the same record id from one refresh to the next;
* an empty ``House ID`` no longer crashes the import;
* the balances header row is found by looking for ``Missionary ID`` instead of skipping 8 lines;
* a column the roster export no longer has (IMOS dropped CIE / SODECI Identifier in 2026) keeps the
  values already saved instead of being emptied.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
from pathlib import Path
from typing import Any, Iterable, Sequence

from .. import DATA_DIR
from ..core.runner import TaskContext

DOWNLOAD_DIR = DATA_DIR / "downloads" / "transfer"
STATE_FILE = DATA_DIR / "transfer_state.json"
TABLE = "missionaries"          # record-store table (was MySQL transfer_instance_table)

CARD_URL = "https://card.churchofjesuschrist.org/psc/card/EMPLOYEE/ERP/c/C_MCMS.C_MCM_TRAN_SRCH_FL.GBL"
CARD_SEARCH_ID = "C_MCM_TRANS_WRK_C_SEARCH"
CARD_DOWNLOAD_ID = "C_MCM_TRANS_WRK_C_DOWNLOAD"
CARD_RESULT_XPATH = "/html/body/form/div[2]/div[4]/div[2]/div/div/div/div/div/div[2]/div"
# the roster's Download button, newest IMOS layout first: (how to find it, what to look for)
ROSTER_DOWNLOAD_BUTTONS = [
    ("css", "imos-dynamic-reports-download-button button"),
    ("xpath", '//roster-list//button[normalize-space()="Download"]'),
    ("xpath", '//*[@id="imos-page-wrapper-body"]/roster-list/imos-dynamic-reports-table-header/div/div[1]'
              '/imos-dynamic-reports-download-button/button[1]'),
]

# (roster column header in the IMOS export, old MySQL column, kind, missionaries-table column)
# -- 30 columns, in the legacy INSERT order
ROSTER_COLUMNS: list[tuple[str, str, str, str]] = [
    ("Missionary", "missionary_full_name", "str", "full_name"),
    ("Email", "email", "str", "email"),
    ("Companion(s) - Position", "companions_position", "str", "companions"),
    ("Age", "current_age", "int", "age"),
    ("Medical ID", "medical_id", "str", "medical_id"),
    ("Assignment", "missionary_assignment", "str", "assignment"),
    ("Arrival Date", "missionary_arrival_date", "date", "arrival_date"),
    ("Birthday", "missionary_birthday", "date", "birthday"),
    ("Citizenship Country", "missionary_citizenship_country", "str", "citizenship"),
    ("ID", "missionary_id", "str", "missionary_id"),
    ("Languages", "missionary_languages", "str", "languages"),
    ("Last Name", "missionary_last_name", "str", "last_name"),
    ("First Name", "missionary_first_name", "str", "first_name"),
    ("Middle Name", "missionary_middle_name", "str", "middle_name"),
    ("Official Name", "missionary_official_name", "str", "official_name"),
    ("Status", "missionary_status", "str", "status"),
    ("Type", "missionary_type", "str", "type"),
    ("Position", "position", "str", "position"),
    ("District", "district", "str", "district"),
    ("Teaching Area Email", "teaching_area_email_address", "str", "area_email"),
    ("Area", "teaching_area_name", "str", "area"),          # export 'Area' -> 'teaching_area_name' / 'area'
    ("Phone", "teaching_area_phone", "str", "area_phone"),
    ("Zone", "zone", "str", "zone"),
    ("MTC Date", "missionary_mtc_date", "date", "mtc_date"),
    ("Release Date", "missionary_release_date", "date", "release_date"),
    ("Position Abbr", "position_abbreviation", "str", "position_abbreviation"),
    ("CIE Identifier", "cie_identifier", "str", "cie_identifier"),
    ("SODECI Identifier", "sodeci_identifier", "str", "sodeci_identifier"),
    ("House ID", "house_id", "house", "house_id"),         # only characters 9..12 of the house id are stored
    ("House Name", "house_name", "str", "house_name"),
]
REQUIRED_ROSTER_COLUMNS = ("ID", "First Name", "Last Name", "Status")
STORE_COLUMNS = [c[3] for c in ROSTER_COLUMNS]


# =============================================================================== value parsing
def clean(value: Any) -> Any:
    """Excel/pandas values -> None for blanks/NaN, stripped str otherwise."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


def parse_date(value: Any, fmt: str = "%d %b %Y") -> str | None:
    """'11 Mar 2026' (or a real date / ISO text) -> '2026-03-11'. Blank or invalid -> None."""
    value = clean(value)
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    text = str(value).strip()
    for f in (fmt, "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y", "%d-%m-%Y", "%d %B %Y"):
        try:
            return dt.datetime.strptime(text, f).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def parse_int(value: Any) -> int | None:
    """'17', '17.0', 17.0 -> 17. Blank / junk -> None."""
    value = clean(value)
    if value is None:
        return None
    try:
        return int(float(str(value).replace(",", "")))
    except (ValueError, TypeError, OverflowError):
        return None


def parse_balance(value: Any) -> float | None:
    """'1,234.5', '(500)', 1234 -> float. Blank / junk -> None."""
    value = clean(value)
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).replace(",", "").replace(" ", "").replace(" ", "")
    neg = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    try:
        n = float(text)
    except ValueError:
        return None
    return -n if neg else n


def parse_id(value: Any) -> str | None:
    """Missionary id as text: 12345.0 -> '12345'."""
    value = clean(value)
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def house_part(value: Any) -> str | None:
    """Legacy stored House ID[9:12]; an empty / short id gives None instead of an error."""
    value = clean(value)
    if value is None:
        return None
    return str(value)[9:12] or None


def roster_row_to_tuple(row: dict[str, Any]) -> tuple:
    """One roster row (keys = export headers) -> the 30 values for INSERT_SQL, in order."""
    out: list[Any] = []
    for header, _col, kind, _store_col in ROSTER_COLUMNS:
        raw = row.get(header)
        if kind == "int":
            out.append(parse_int(raw))
        elif kind == "date":
            out.append(parse_date(raw))
        elif kind == "house":
            out.append(house_part(raw))
        elif header == "ID":
            out.append(parse_id(raw))
        else:
            v = clean(raw)
            out.append(None if v is None else str(v))
    return tuple(out)


def roster_row_to_record(row: dict[str, Any]) -> dict[str, Any]:
    """One roster row -> a ``missionaries`` record (no balance)."""
    return dict(zip(STORE_COLUMNS, roster_row_to_tuple(row)))


# =============================================================================== reading workbooks
def read_sheet_rows(path: str | Path) -> list[list[Any]]:
    """All rows of the first sheet as lists of cell values (.xlsx / .xlsm / .csv)."""
    path = Path(path)
    if path.suffix.lower() == ".csv":
        import csv
        with open(path, newline="", encoding="utf-8-sig") as f:
            return [list(r) for r in csv.reader(f)]
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.worksheets[0]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    finally:
        wb.close()


def find_header_row(rows: Sequence[Sequence[Any]], must_contain: str) -> int:
    """Index of the first row that has a cell equal (case-insensitive) to ``must_contain``."""
    target = must_contain.strip().lower()
    for i, row in enumerate(rows):
        if any(isinstance(c, str) and c.strip().lower() == target for c in row):
            return i
    raise ValueError(f"No '{must_contain}' header. Is this the right file?")


def rows_to_dicts(rows: Sequence[Sequence[Any]], header_index: int) -> list[dict[str, Any]]:
    headers = [str(c).strip() if c is not None else "" for c in rows[header_index]]
    out = []
    for r in rows[header_index + 1:]:
        if not any(clean(c) is not None for c in r):
            continue
        out.append({h: r[i] if i < len(r) else None for i, h in enumerate(headers) if h})
    return out


def read_roster(path: str | Path) -> list[dict[str, Any]]:
    """Roster export -> list of dict rows. Raises ValueError if key columns are missing."""
    rows = read_sheet_rows(path)
    if not rows:
        raise ValueError("Roster file is empty.")
    idx = find_header_row(rows, "ID")
    data = rows_to_dicts(rows, idx)
    present = set(data[0]) if data else {str(c).strip() for c in rows[idx] if c}
    missing = [c for c in REQUIRED_ROSTER_COLUMNS if c not in present]
    if missing:
        raise ValueError("Roster is missing: " + ", ".join(missing) + ".")
    return [r for r in data if clean(r.get("ID")) is not None or clean(r.get("Last Name")) is not None]


def read_balances(path: str | Path) -> list[tuple[str, float]]:
    """CARD balances workbook -> [(missionary_id, balance)]. Rows with no id or balance are skipped."""
    rows = read_sheet_rows(path)
    idx = find_header_row(rows, "Missionary ID")
    headers = [str(c).strip() if c is not None else "" for c in rows[idx]]
    if "Balance" not in headers:
        raise ValueError("Balances file has no Balance column.")
    id_col, bal_col = headers.index("Missionary ID"), headers.index("Balance")
    out: list[tuple[str, float]] = []
    for r in rows[idx + 1:]:
        mid = parse_id(r[id_col] if id_col < len(r) else None)
        bal = parse_balance(r[bal_col] if bal_col < len(r) else None)
        if mid and bal is not None:
            out.append((mid, bal))
    return out


# =============================================================================== record store
def missing_columns(roster: Sequence[dict[str, Any]]) -> list[str]:
    """Roster headers the app reads that this export does not have."""
    present: set[str] = set()
    for r in roster:
        present.update(r)
    return [header for header, *_ in ROSTER_COLUMNS if header not in present]


def replace_roster(store, roster: Iterable[dict[str, Any]], keep_balances: bool = True) -> int:
    """Replace the whole transfer instance in one step. Returns the number of missionaries stored.

    A missionary already in the table keeps its record id (so edits / mirrors follow the person) and,
    with ``keep_balances``, its balance - the roster export has no balance column. Columns the export
    does not have at all keep their saved values too."""
    roster = list(roster)
    absent = set(missing_columns(roster))
    kept = [col for header, _c, _k, col in ROSTER_COLUMNS if header in absent]
    records = [roster_row_to_record(r) for r in roster]
    records = [r for r in records if r.get("missionary_id") or r.get("last_name")]
    if not records:
        raise ValueError("Roster has no missionaries.")
    old = {str(r.get("missionary_id")): r for r in store.list(TABLE) if r.get("missionary_id")}
    for rec in records:
        prev = old.get(str(rec.get("missionary_id") or ""))
        if prev:
            rec["id"] = prev["id"]
            rec["created_at"] = prev.get("created_at")
            if keep_balances:
                rec["balance"] = prev.get("balance")
            for col in kept:
                rec[col] = prev.get(col)
    return store.replace_all(TABLE, records, note="transfer instance roster")


def _round_balance(value: float | None) -> int | None:
    return None if value is None else int(round(value))


def update_balances(store, pairs: Sequence[tuple[str, float]]) -> tuple[int, int]:
    """Write balances (whole XOF). Returns (updated, unmatched) - unmatched ids are not in the roster."""
    rows = store.list(TABLE)
    by_id = {str(r.get("missionary_id")): r for r in rows if r.get("missionary_id")}
    matched = 0
    for mid, bal in pairs:
        r = by_id.get(str(mid))
        if r is not None:
            r["balance"] = _round_balance(bal)
            matched += 1
    if matched:
        store.replace_all(TABLE, rows, note="missionary balances")
    return matched, len(pairs) - matched


def _sort_key(r: dict) -> tuple:
    return (str(r.get("zone") or "").lower(), str(r.get("last_name") or "").lower(),
            str(r.get("first_name") or "").lower())


def db_summary(store, limit: int = 300) -> dict[str, Any]:
    rows = store.list(TABLE)
    status: dict[str, int] = {}
    zones: dict[str, int] = {}
    for r in rows:
        status[r.get("status") or ""] = status.get(r.get("status") or "", 0) + 1
        zones[r.get("zone") or ""] = zones.get(r.get("zone") or "", 0) + 1
    return {
        "status": [{"k": k, "n": n} for k, n in sorted(status.items(), key=lambda kv: -kv[1])],
        "zones": [{"k": k, "n": n} for k, n in sorted(zones.items())],
        "rows": sorted(rows, key=_sort_key)[:limit],
        "total": len(rows),
    }


# =============================================================================== state (last updated)
def load_state() -> dict[str, str]:
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def mark_updated(kind: str) -> None:
    state = load_state()
    state[kind] = dt.datetime.now().strftime("%d/%m/%Y %H:%M")
    try:
        STATE_FILE.write_text(json.dumps(state), encoding="utf-8")
    except OSError:
        pass


# =============================================================================== browser downloads
def _clear_downloads(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for p in folder.iterdir():
        if p.is_file() and p.suffix.lower() in (".xlsx", ".xls", ".csv", ".crdownload", ".tmp"):
            try:
                p.unlink()
            except OSError:
                pass


def _adopt(downloaded: Path, dest: Path) -> Path:
    os.replace(downloaded, dest)
    return dest


def download_roster(ctx: TaskContext, cfg, driver, url: str, folder: Path = DOWNLOAD_DIR,
                    dest_name: str = "roster.xlsx") -> Path:
    """Open the IMOS roster view and click Download. Returns the saved file."""
    from ..core.browser import wait_for, wait_for_download

    if not url:
        raise ValueError("Roster URL is not set.")
    folder.mkdir(parents=True, exist_ok=True)
    existing = {p.name for p in folder.iterdir()}
    ctx.log("Opening the IMOS roster...")
    driver.get(url)
    clicked = False
    for i, (by, where) in enumerate(ROSTER_DOWNLOAD_BUTTONS):
        try:
            wait_for(driver, where, by, timeout=40 if i == 0 else 5, visible=True).click()
            clicked = True
            break
        except Exception:  # noqa: BLE001 - try the next known layout
            continue
    if not clicked:
        ctx.pause("Click Download in the browser, then Continue.", title="Download")
    ctx.log("Waiting for the roster download...")
    try:
        got = wait_for_download(folder, existing, timeout=60)
    except TimeoutError:      # the button may open a choice (Excel / CSV) first
        ctx.pause("Finish the download in the browser (choose Excel if it asks), then Continue.",
                  title="Download")
        got = wait_for_download(folder, existing, timeout=120)
    ctx.ok("Roster downloaded.")
    return _adopt(got, folder / dest_name)


def download_balances(ctx: TaskContext, cfg, driver, folder: Path = DOWNLOAD_DIR,
                      dest_name: str = "balances.xlsx") -> Path:
    """Search + Download on the CARD missionary balances page. Returns the saved file."""
    from ..core.browser import imos_login, wait_for, wait_for_download

    folder.mkdir(parents=True, exist_ok=True)
    existing = {p.name for p in folder.iterdir()}
    ctx.log("Opening the missionary balances page (CARD)...")
    imos_login(driver, ctx, cfg, CARD_URL)
    wait_for(driver, CARD_SEARCH_ID, "id", timeout=30).click()
    wait_for(driver, CARD_RESULT_XPATH, "xpath", timeout=30)
    wait_for(driver, CARD_DOWNLOAD_ID, "id", timeout=30).click()
    ctx.log("Waiting for the balances download...")
    got = wait_for_download(folder, existing, timeout=120)
    ctx.ok("Balances downloaded.")
    return _adopt(got, folder / dest_name)


def fetch_files(ctx: TaskContext, cfg, *, roster: bool = True, balances: bool = True,
                roster_url: str | None = None, folder: Path = DOWNLOAD_DIR) -> dict[str, Path | None]:
    """Sign in once and download the requested workbooks. A balances failure does not lose the roster."""
    from ..core.browser import IMOS_HOME, chrome_driver, imos_login, safe_quit

    url = roster_url if roster_url is not None else cfg.get("urls.transfer_roster")
    if roster and not url:
        url = ctx.ask("Roster URL", title="Roster").strip()
        if url:
            cfg.set("urls.transfer_roster", url)
            try:
                cfg.save()
            except OSError:
                pass
    _clear_downloads(folder)
    out: dict[str, Path | None] = {"roster": None, "balances": None}
    driver = chrome_driver(cfg, download_dir=folder)
    try:
        if roster:
            imos_login(driver, ctx, cfg, IMOS_HOME)
            out["roster"] = download_roster(ctx, cfg, driver, url, folder)
        ctx.check_cancelled()
        if balances:
            try:
                out["balances"] = download_balances(ctx, cfg, driver, folder)
            except Exception as e:  # noqa: BLE001
                if not roster:
                    raise
                ctx.warn(f"Balances could not be downloaded ({e}). The roster will still be updated "
                         "and the stored balances kept.")
    finally:
        safe_quit(driver)
    return out


# =============================================================================== tasks
def _need_store(store):
    if store is None:
        raise RuntimeError("Storage is not available.")
    return store


def import_files(ctx: TaskContext, cfg, roster_path: str | Path | None = None,
                 balances_path: str | Path | None = None, store=None) -> dict[str, int]:
    """Load already-downloaded workbooks into the missionaries table (no browser). Either file is optional."""
    if not roster_path and not balances_path:
        raise ValueError("Choose a file.")
    store = _need_store(store)
    result = {"roster": 0, "balances": 0, "unmatched": 0}
    if roster_path:
        ctx.log(f"Reading roster: {Path(roster_path).name}")
        roster = read_roster(roster_path)
        ctx.log(f"{len(roster)} missionaries found. Updating the missionary list...")
        gone = missing_columns(roster)
        if gone:
            ctx.log("Not in this roster (saved values kept): " + ", ".join(gone) + ".")
        result["roster"] = replace_roster(store, roster, keep_balances=True)
        mark_updated("roster")
        ctx.ok(f"Roster updated: {result['roster']} missionaries.")
    ctx.check_cancelled()
    if balances_path:
        ctx.log(f"Reading balances: {Path(balances_path).name}")
        pairs = read_balances(balances_path)
        updated, unmatched = update_balances(store, pairs)
        result["balances"], result["unmatched"] = updated, unmatched
        mark_updated("balances")
        ctx.ok(f"Balances updated for {updated} missionaries.")
        if unmatched:
            ctx.warn(f"{unmatched} balance row(s) did not match any missionary in the roster (ignored).")
    return result


def update_transfer_instance(ctx: TaskContext, cfg, roster: bool = True, balances: bool = True,
                             store=None) -> dict[str, int]:
    """Download from IMOS/CARD and update the missionaries table."""
    _need_store(store)
    files = fetch_files(ctx, cfg, roster=roster, balances=balances)
    ctx.check_cancelled()
    return import_files(ctx, cfg, files.get("roster"), files.get("balances"), store=store)


def load_summary(ctx: TaskContext, cfg, store=None) -> dict[str, Any]:
    return db_summary(_need_store(store))
