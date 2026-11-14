"""Zone fund refills: read each zone's Google Sheet balance, work out the refill, pay it through IMOS.

Port of tasks/zone_fund_refills/zone_fund_refill.py (+ queries/zone_leaders.sql, app_script.js).

Differences from the legacy script:
* asyncio is replaced by a thread pool;
* the sheet balance is only updated after the user confirms the payments really went through;
* the legacy script passed ``dev=True`` to the Apps Script ``set_solde_value`` function, which makes it
  do nothing - so the sheets were never actually updated. Writing is explicit here (and confirmed).

Zone leaders come from the ``missionaries`` table, sheet ids from the ``zones`` table (falling back to
Settings > Zone sheets) and every refill is recorded in ``zone_refills``
(planned -> paid / failed -> sheet updated).
"""
from __future__ import annotations

import datetime as dt
import pickle
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from ..core.runner import TaskContext

PAYMENT_URL = "https://imos.churchofjesuschrist.org/payments/#!/one-time-payment/create-new"
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
    "https://www.googleapis.com/auth/script.external_request",
    "https://www.googleapis.com/auth/script.projects",
    "https://www.googleapis.com/auth/script.scriptapp",
]

# queries/zone_leaders.sql: senior companion of every zone (ZLL = zone leader, senior companion):
# status In-Field and position_abbreviation containing 'ZLL' - see fetch_zone_leaders().

# One-time-payment form XPaths (unchanged from the legacy script)
XP_MISSIONARY_OPTION = '//option[@label="Missionary"]'
XP_TRAVEL_ACCOUNT = ('//*[@id="one-time-payment-account-distribution-no-witholding"]'
                     '/tbody/tr/td[3]/select/optgroup[1]/option[1]')
XP_LINE_DESC = '//*[@id="one-time-payment-account-distribution-no-witholding"]/tbody/tr/td[4]/input'
XP_LINE_AMOUNT = '//*[@id="one-time-payment-account-distribution-no-witholding"]/tbody/tr/td[5]/input'
XP_NOTES = "//textarea"
XP_SUBMIT = ("/html/body/div[2]/mos-frame/div[1]/div/ui-view/content-container/div/ui-view/div"
             "/payment-buttons/div/div/imos-button[2]/div/button")


# =============================================================================== maths
def _to_int(value: Any) -> int:
    try:
        return int(float(str(value).replace(",", "").strip()))
    except (TypeError, ValueError):
        return 0


def compute_refill(balance: Any, *, target: int = 75000, trigger_below: int = 70000, round_to: int = 5000,
                   buffer_pct: float = 6) -> tuple[int | None, int | None]:
    """Refill needed for a zone travel fund -> (amount_to_pay, new_sheet_balance), or (None, None).

    Legacy logic: when 0 < balance < trigger: diff = target - balance; base = whole multiples of
    ``round_to``; pay base + buffer; the sheet then shows target - (diff - base).
    """
    bal = _to_int(balance)
    if not (0 < bal < trigger_below):
        return None, None
    diff = target - bal
    if diff <= 0 or round_to <= 0:
        return None, None
    base = (diff // round_to) * round_to
    if base <= 0:
        return None, None
    amount = int(base * (1 + buffer_pct / 100))
    return amount, target - (diff - base)


def refill_params(cfg) -> dict[str, Any]:
    return dict(target=int(cfg.get("zone_refill.travel_target") or 75000),
                trigger_below=int(cfg.get("zone_refill.trigger_below") or 70000),
                round_to=int(cfg.get("zone_refill.round_to") or 5000),
                buffer_pct=float(cfg.get("zone_refill.buffer_pct") if cfg.get("zone_refill.buffer_pct") is not None else 6))


def balance_after(travel: Any, refill: int, buffer_pct: float = 6) -> int:
    """Sheet balance once ``refill`` (which includes the fee buffer) has been paid: travel + base."""
    return _to_int(travel) + int(round(int(refill) / (1 + buffer_pct / 100)))


def notes_text(zone: str, amount: int, buffer_pct: float = 6) -> str:
    pct = int(buffer_pct) if float(buffer_pct).is_integer() else buffer_pct
    return f"{zone.capitalize()} zone travel fund recharge of {amount:,} XOF with {pct}% buffer"


def senior_comp_label(last: str, first: str, missionary_id: Any) -> str:
    """The payee text in the IMOS dropdown: 'Last, First (id)'."""
    return f"{last}, {first} ({missionary_id})"


def xpath_literal(text: str) -> str:
    """Quote ``text`` for XPath, even when it contains both ' and "."""
    if "'" not in text:
        return f"'{text}'"
    if '"' not in text:
        return f'"{text}"'
    return "concat(" + ", \"'\", ".join(f"'{p}'" for p in text.split("'")) + ")"


def build_zones(leaders: Iterable[dict], sheets: dict[str, str]) -> tuple[list[dict], list[str]]:
    """Match zone leaders to Google Sheet ids (case-insensitive). Returns (zones, zones_without_sheet)."""
    norm = {k.strip().upper(): v for k, v in sheets.items()}
    zones, missing = [], []
    for r in leaders:
        zone = str(r.get("zone") or "").strip()
        sheet = norm.get(zone.upper())
        if not sheet:
            missing.append(zone or "(blank zone)")
            continue
        zones.append({
            "zone": zone, "sheet_id": sheet,
            "senior_comp": senior_comp_label(r.get("missionary_last_name"), r.get("missionary_first_name"),
                                             r.get("missionary_id")),
            "travel": None, "health": None, "refill": None, "new_balance": None, "status": "",
        })
    return zones, missing


def fetch_zone_leaders(store) -> list[dict]:
    """Senior zone leaders (status In-Field, position abbreviation containing ZLL), sorted by zone then name.
    Keys as the legacy query returned them."""
    out = []
    for r in store.list("missionaries"):
        if str(r.get("status") or "").strip().casefold() != "in-field":
            continue
        if "ZLL" not in str(r.get("position_abbreviation") or "").upper():
            continue
        out.append({"missionary_last_name": r.get("last_name"), "missionary_first_name": r.get("first_name"),
                    "zone": r.get("zone"), "missionary_id": r.get("missionary_id")})
    out.sort(key=lambda r: (str(r["zone"] or "").upper(), str(r["missionary_last_name"] or "").upper()))
    return out


def zone_sheets(store, cfg) -> dict[str, str]:
    """Zone name -> Google Sheet id: the ``zones`` table (active rows with a sheet id) first, then any
    zone only listed in Settings > Zone sheets."""
    sheets: dict[str, str] = {}
    try:
        for z in store.list("zones"):
            if z.get("active") is False or not z.get("sheet_id") or not z.get("name"):
                continue
            sheets[str(z["name"]).strip().upper()] = str(z["sheet_id"]).strip()
    except Exception:  # noqa: BLE001 - fall back to the settings list
        pass
    for name, sheet in (cfg.get("google.zone_sheets") or {}).items():
        sheets.setdefault(str(name).strip().upper(), sheet)
    return sheets


# =============================================================================== records (zone_refills)
def refill_record(z: dict, status: str = "planned", today: dt.date | None = None) -> dict:
    return {"date": (today or dt.date.today()).isoformat(), "zone": z.get("zone"),
            "senior_comp": z.get("senior_comp"), "travel_balance": z.get("travel"),
            "health_balance": z.get("health"), "amount": z.get("refill"), "new_balance": z.get("new_balance"),
            "status": status}


def record_refill(store, z: dict, status: str) -> None:
    """Create or update the zone's refill record (its id is kept in ``z['record_id']``)."""
    if store is None:
        return
    if z.get("record_id") and store.get("zone_refills", z["record_id"]):
        store.update("zone_refills", z["record_id"], {"status": status, "amount": z.get("refill"),
                                                      "new_balance": z.get("new_balance")})
    else:
        z["record_id"] = store.insert("zone_refills", refill_record(z, status))["id"]


# =============================================================================== Google Apps Script
def parse_script_response(response: dict) -> Any:
    """Return the script's result or raise a readable error."""
    if not isinstance(response, dict):
        raise RuntimeError("Unexpected reply from Google Apps Script.")
    if "error" in response:
        err = response["error"]
        try:
            msg = err["details"][0]["errorMessage"]
        except (KeyError, IndexError, TypeError):
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
        raise RuntimeError(f"Apps Script error: {msg}")
    return (response.get("response") or {}).get("result")


def token_path(cfg) -> Path:
    """Zone refills need broader Google scopes than the receipts download, so they keep their own token."""
    base = cfg.resolve_path("google.token_file")
    return base.with_name(f"{base.stem}_zone_refill{base.suffix or '.pkl'}")


def get_google_creds(ctx: TaskContext, cfg):
    """Load (or create via browser sign-in) Google credentials for Apps Script + Sheets."""
    cred_file = cfg.resolve_path("google.credentials_file")
    tok = token_path(cfg)
    creds = None
    if tok.exists():
        try:
            with open(tok, "rb") as f:
                creds = pickle.load(f)   # noqa: S301 - our own token file
        except Exception:  # noqa: BLE001
            creds = None
    if creds is not None:
        try:
            if getattr(creds, "expired", False) and getattr(creds, "refresh_token", None):
                from google.auth.transport.requests import Request
                creds.refresh(Request())
        except Exception:  # noqa: BLE001
            creds = None
    if creds is None or not getattr(creds, "valid", False) or not creds.has_scopes(SCOPES):
        if not cred_file.exists():
            raise FileNotFoundError(f"Google credentials not found: {cred_file}")
        from google_auth_oauthlib.flow import InstalledAppFlow
        ctx.log("Opening your browser to sign in to Google...")
        flow = InstalledAppFlow.from_client_secrets_file(str(cred_file), SCOPES)
        creds = flow.run_local_server(port=0)
        tok.parent.mkdir(parents=True, exist_ok=True)
        with open(tok, "wb") as f:
            pickle.dump(creds, f)
    return creds


def run_script(creds, script_id: str, function: str, parameters: list) -> Any:
    """Call a function of the zone Apps Script. (A fresh service per call: httplib2 isn't thread-safe.)"""
    from googleapiclient.discovery import build
    service = build("script", "v1", credentials=creds, cache_discovery=False)
    body = {"function": function, "parameters": parameters, "devMode": True}
    return parse_script_response(service.scripts().run(scriptId=script_id, body=body).execute())


def read_balances(creds, script_id: str, sheet_id: str) -> dict[str, Any]:
    """``backupAndClearSheets(sheet, health_refill=False, dev=True)``: backs up the sheet to Drive and
    returns the current balances WITHOUT clearing anything (dev=True)."""
    return run_script(creds, script_id, "backupAndClearSheets", [sheet_id, False, True]) or {}


def write_solde(creds, script_id: str, sheet_id: str, new_balance: int) -> None:
    """``set_solde_value(sheet, 0, balance, dev=False)`` - actually writes cell D3 of the travel sheet."""
    run_script(creds, script_id, "set_solde_value", [sheet_id, 0, int(new_balance), False])


def clear_rows(creds, script_id: str, sheet_id: str) -> None:
    """Back up the sheet and clear its expense rows (A6:D36) - ``dev=False``."""
    run_script(creds, script_id, "backupAndClearSheets", [sheet_id, False, False])


# =============================================================================== tasks
def scan_zones(ctx: TaskContext, cfg, on_zone: Callable[[dict], None] | None = None, store=None) -> list[dict]:
    """Find zone leaders, read every zone's balance in parallel and compute refills."""
    if store is None:
        raise RuntimeError("Storage is not available.")
    leaders = fetch_zone_leaders(store)
    zones, missing = build_zones(leaders, zone_sheets(store, cfg))
    for z in missing:
        ctx.warn(f"{z}: no sheet, skipped.")
    if not zones:
        raise RuntimeError("No zones to scan.")
    script_id = cfg.get("google.apps_script_id")
    if not script_id:
        raise RuntimeError("Apps Script ID is not set.")
    creds = get_google_creds(ctx, cfg)
    params = refill_params(cfg)
    ctx.log(f"Reading {len(zones)} zone sheets (each is also backed up to Drive as a PDF)...")

    def one(z: dict) -> dict:
        ctx.check_cancelled()
        try:
            res = read_balances(creds, script_id, z["sheet_id"])
            z["travel"] = _to_int(res.get("travel", 0))
            z["health"] = _to_int(res.get("health", 0))
            z["refill"], z["new_balance"] = compute_refill(z["travel"], **params)
            z["status"] = "Refill" if z["refill"] else "OK"
        except Exception as e:  # noqa: BLE001
            z["status"] = f"Error: {e}"
            ctx.error(f"{z['zone']}: {e}")
        if on_zone:
            ctx.bridge.post(on_zone, z)
        return z

    with ThreadPoolExecutor(max_workers=min(6, len(zones))) as pool:
        done = list(pool.map(one, zones))
    needing = sum(1 for z in done if z["refill"])
    ctx.ok(f"Scan complete: {needing} of {len(done)} zones need a refill.")
    return done


def fill_payment(driver, zone: dict, buffer_pct: float = 6) -> bool:
    """Fill the IMOS one-time payment form for one zone (current window). Port of execute_payment_in_tab."""
    from ..core.browser import type_into, wait_for

    wait_for(driver, XP_MISSIONARY_OPTION, "xpath").click()
    try:
        wait_for(driver, f"//option[contains(text(), {xpath_literal(zone['senior_comp'])})]", "xpath",
                 timeout=5).click()
    except Exception:  # noqa: BLE001
        return False
    wait_for(driver, XP_TRAVEL_ACCOUNT, "xpath").click()
    type_into(wait_for(driver, XP_LINE_DESC, "xpath"), "ZONE TRAVEL FUND RECHARGE")
    type_into(wait_for(driver, XP_LINE_AMOUNT, "xpath"), zone["refill"])
    type_into(wait_for(driver, XP_NOTES, "xpath"), notes_text(zone["zone"], int(zone["refill"]), buffer_pct))
    wait_for(driver, XP_SUBMIT, "xpath").click()
    return True


def fill_payments(ctx: TaskContext, cfg, zones: Sequence[dict],
                  on_status: Callable[[dict, str], None] | None = None, store=None) -> dict[str, str]:
    """Open IMOS, one tab per zone, fill and submit the refill forms. Returns zone -> status.
    With a ``store`` each refill is recorded in ``zone_refills`` (paid / failed)."""
    from ..core.browser import IMOS_HOME, chrome_driver, imos_login, safe_quit

    zones = [z for z in zones if z.get("refill")]
    if not zones:
        raise ValueError("No refills ticked.")
    buffer_pct = refill_params(cfg)["buffer_pct"]
    driver = chrome_driver(cfg)
    results: dict[str, str] = {}

    def status(z, text):
        results[z["zone"]] = text
        if on_status:
            ctx.bridge.post(on_status, z, text)

    try:
        imos_login(driver, ctx, cfg, IMOS_HOME)
        handles: dict[str, str] = {}
        for z in zones:
            driver.execute_script("window.open('');")
            handle = driver.window_handles[-1]
            driver.switch_to.window(handle)
            driver.get(PAYMENT_URL)
            handles[z["zone"]] = handle
            ctx.log(f"Tab opened for {z['zone']}")
        for z in zones:
            ctx.check_cancelled()
            driver.switch_to.window(handles[z["zone"]])
            try:
                ok = fill_payment(driver, z, buffer_pct)
            except Exception as e:  # noqa: BLE001
                ctx.error(f"{z['zone']}: {e}")
                ok = False
            status(z, "Submitted" if ok else "Failed")
            try:
                record_refill(store, z, "paid" if ok else "failed")
            except Exception as e:  # noqa: BLE001 - the payment work matters more than the record
                ctx.warn(f"{z['zone']}: refill not recorded ({e})")
            (ctx.ok if ok else ctx.error)(f"{z['zone']}: {'form filled and submitted' if ok else 'could not fill the form'}")
        ctx.pause("Check each tab in IMOS and fix any failed payment, then Continue.", title="Verify")
    finally:
        safe_quit(driver)
    return results


def update_sheets(ctx: TaskContext, cfg, zones: Sequence[dict], clear: bool = False,
                  on_status: Callable[[dict, str], None] | None = None, store=None) -> int:
    """Write each zone's new balance to its sheet (and optionally back up + clear the expense rows)."""
    zones = [z for z in zones if z.get("new_balance") is not None]
    if not zones:
        raise ValueError("Nothing to update.")
    creds = get_google_creds(ctx, cfg)
    script_id = cfg.get("google.apps_script_id")
    n = 0
    for z in zones:
        ctx.check_cancelled()
        try:
            if clear:
                clear_rows(creds, script_id, z["sheet_id"])
            write_solde(creds, script_id, z["sheet_id"], int(z["new_balance"]))
            n += 1
            ctx.ok(f"{z['zone']}: sheet balance set to {int(z['new_balance']):,}")
            try:
                record_refill(store, z, "sheet updated")
            except Exception as e:  # noqa: BLE001
                ctx.warn(f"{z['zone']}: record not updated ({e})")
            if on_status:
                ctx.bridge.post(on_status, z, "Updated")
        except Exception as e:  # noqa: BLE001
            ctx.error(f"{z['zone']}: {e}")
            if on_status:
                ctx.bridge.post(on_status, z, f"Error: {e}")
    return n
