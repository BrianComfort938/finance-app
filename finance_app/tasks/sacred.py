"""Sacred (missionary support) funds: calculate the monthly distribution and pay it through IMOS.

Port of tasks/transfer_instance/sacred_funds.py (SacredFundProcessor, MissionaryPayment), the
sacred_fund_payment / worker code in tasks/transfer_instance/main.py and tasks/soutien/main.py.

Legacy bug fixed: the old script ran the whole distribution THREE times, re-submitting every
missionary each time. Here it runs once, records which payments failed and lets the user retry
only those.

Missionaries are read from the ``missionaries`` table and every payment is recorded in
``sacred_fund_payments`` (planned -> paid / failed; a retry updates the same record).
"""
from __future__ import annotations

import csv
import datetime as dt
import queue
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from ..core.runner import TaskCancelled, TaskContext
from . import transfer

PRESET_URL = "https://imos.churchofjesuschrist.org/presets/#!/preset-missionary-payments"
SUBMIT_URL = "https://imos.churchofjesuschrist.org/payments/#!/missionary-payments/submit"

# Notes text exactly as the legacy scripts wrote it into IMOS.
NOTE_NORMAL = "Missionary sacred fund allotment of 50,000 XOF with a 12% bank and conversion fee buffer."
NOTE_SISTER = "Sister missionary sacred fund allotment of 55,000 XOF with a 12% bank and conversion fee buffer."
NOTE_DEPARTING = "Departing missionary sacred fund allotment of 25,000 XOF with a 12% bank and conversion fee buffer."
NOTE_ELDER = "Elder missionary sacred fund allotment of 50,000 XOF with a 12% bank and conversion fee buffer."

# XPaths (ported unchanged from the legacy scripts)
_BASE = "/html/body/div[2]/mos-frame/div[1]/div/ui-view/content-container/div/ui-view/div"
XP_NAME_FILTER = _BASE + "/missionary-payments-submit-table/div/table/thead/tr/th[2]/div/div/input"
XP_NAME_LINK = _BASE + "/missionary-payments-submit-table/div/table/tbody/tr[1]/td[2]/a"
XP_EDIT_BUTTON = _BASE + "/missionary-payments-submit-table/div/table/tbody/tr[1]/td[2]/imos-button/div/button"
XP_AMOUNT = _BASE + "/account-distribution/div/table/tbody/tr/td[5]/input"
XP_NOTES = _BASE + "/payment-notes/div/div/div[1]/mission-notes/imos-item-wrapper/div/div/div/textarea"
XP_SUBMIT = _BASE + "/payment-buttons/div/div/imos-button[1]/div/button"
# preset page
_PRESET = _BASE + "/preset-missionary-payments-configuration-section/div/div"
XP_PRESET_AREA = _PRESET + "[2]/div[1]/imos-checkbox[1]/div/label/span"
XP_PRESET_MISSIONARY = _PRESET + "[2]/div[1]/imos-checkbox[2]/div/label/span"
XP_PRESET_ROLE = _PRESET + "[2]/div[1]/imos-checkbox[3]/div/label/span"
XP_PRESET_GENERATE = _PRESET + "[3]/imos-button/div/button"
XP_PRESET_SELECT_ALL = _BASE + "/div/preset-missionary-payments-table/div/table/thead/tr/th[1]/div/div/imos-tri-toggle"
XP_PRESET_SUBMIT = _BASE + "/preset-missionary-payments-button-section/div/div/imos-button/div/button"


# =============================================================================== calculation
def _num(value: Any) -> float:
    try:
        return float(value) if value is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _as_date(value: Any) -> dt.date | None:
    if value is None or value == "":
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    iso = transfer.parse_date(value)
    return dt.date.fromisoformat(iso) if iso else None


def _item(row: dict, amount: float, note: str, category: str, balance: float) -> dict:
    first = str(row.get("first_name") or "").strip()
    last = str(row.get("last_name") or "").strip()
    return {
        "id": row.get("id"),
        "first_name": first,
        "last_name": last,
        "name": f"{last}, {first}",           # the format IMOS expects in the name filter
        "type": row.get("type") or "",
        "status": row.get("status") or "",
        "balance": balance,
        "amount": round(amount - balance),
        "note": note,
        "category": category,
        "result": "",
    }


def calculate_allotments(rows: Iterable[dict], *, final: bool, base: int, sister: int, departing: int,
                         departing_weeks: int = 4, today: dt.date | None = None
                         ) -> tuple[list[dict], list[str]]:
    """Distribution amounts from transfer-instance rows.

    ``rows``: dicts with id, first_name, last_name, type, status, release_date, balance.
    Returns (items, skipped_messages).  Rules (same as the legacy SQL):

    * normal   : status In-Field or MTC and release date after today+N weeks -> base - balance
    * final    : In-Field only -
        - Sisters leaving after the cut-off   -> sister - balance
        - anyone leaving on/before the cutoff -> departing - balance
        - Elders leaving after the cut-off    -> base - balance
    Missionaries with no release date never matched the legacy SQL, so they are skipped (and reported).
    """
    today = today or dt.date.today()
    cutoff = today + dt.timedelta(weeks=departing_weeks)
    sisters, departs, elders, normal, skipped = [], [], [], [], []
    for row in rows:
        status = str(row.get("status") or "").strip().casefold()
        mtype = str(row.get("type") or "").strip().casefold()
        release = _as_date(row.get("release_date"))
        balance = _num(row.get("balance"))
        label = f"{row.get('last_name')}, {row.get('first_name')}"
        if status not in ("in-field", "mtc"):
            continue
        if release is None:
            skipped.append(f"{label}: no release date")
            continue
        leaving = release <= cutoff
        if not final:
            if not leaving:
                normal.append(_item(row, base, NOTE_NORMAL, "Standard", balance))
            continue
        if status != "in-field":
            continue
        if leaving:
            departs.append(_item(row, departing, NOTE_DEPARTING, "Departing", balance))
        elif mtype == "sister":
            sisters.append(_item(row, sister, NOTE_SISTER, "Sister", balance))
        elif mtype == "elder":
            elders.append(_item(row, base, NOTE_ELDER, "Elder", balance))
        else:
            skipped.append(f"{label}: type '{row.get('type')}' has no final-transfer amount")
    items = (sisters + departs + elders) if final else normal
    return items, skipped


def fetch_missionaries(store) -> list[dict]:
    """In-Field and MTC missionaries from the ``missionaries`` table, sorted by last then first name."""
    rows = store.list(transfer.TABLE, filter=lambda r: str(r.get("status") or "").strip().casefold()
                      in ("in-field", "mtc"))
    rows.sort(key=lambda r: (str(r.get("last_name") or "").casefold(), str(r.get("first_name") or "").casefold()))
    return [{
        "id": r.get("missionary_id"), "first_name": r.get("first_name"), "last_name": r.get("last_name"),
        "balance": r.get("balance"), "type": r.get("type"), "status": r.get("status"),
        "release_date": r.get("release_date"),
    } for r in rows]


def cfg_amounts(cfg) -> dict[str, int]:
    return dict(base=int(cfg.get("sacred_fund.base_allotment") or 56000),
                sister=int(cfg.get("sacred_fund.sister_allotment") or 62000),
                departing=int(cfg.get("sacred_fund.departing_allotment") or 28000),
                departing_weeks=int(cfg.get("sacred_fund.departing_weeks") or 4))


def calculate_from_db(ctx: TaskContext, cfg, final: bool, refresh: bool = False, store=None) -> list[dict]:
    """Distribution from the missionary list (optionally refreshed from IMOS first)."""
    if store is None:
        raise RuntimeError("Storage is not available.")
    if refresh:
        ctx.log("Refreshing the transfer instance first...")
        transfer.update_transfer_instance(ctx, cfg, store=store)
        ctx.check_cancelled()
    rows = fetch_missionaries(store)
    if not rows:
        raise ValueError("No missionaries. Update the roster first.")
    items, skipped = calculate_allotments(rows, final=final, **cfg_amounts(cfg))
    for s in skipped:
        ctx.warn(f"Skipped {s}")
    ctx.ok(f"{len(items)} missionaries in the {'final transfer' if final else 'standard'} distribution.")
    return items


# =============================================================================== soutien (no database)
def _column(headers: Sequence[str], *names: str, fallback: int | None = None) -> int | None:
    lowered = [h.strip().lower() for h in headers]
    for n in names:
        if n.lower() in lowered:
            return lowered.index(n.lower())
    return fallback


def soutien_from_files(roster_path: str | Path, balances_path: str | Path, *, final: bool, base: int,
                       sister: int) -> list[dict]:
    """Legacy 'soutien' calculation straight from the two IMOS/CARD workbooks.

    Roster columns (README order): full name, ID, Type, Status, First name, Last name, Arrival, Release.
    Standard run: In-Field + MTC only, base - balance.  Final transfer: everyone, sisters get
    ``sister`` - balance, others ``base`` - balance, but only In-Field missionaries are ticked to be paid.
    """
    rows = transfer.read_sheet_rows(roster_path)
    hdr = transfer.find_header_row(rows, "ID") if any(
        isinstance(c, str) and c.strip().lower() == "id" for r in rows for c in r) else 0
    headers = [str(c or "") for c in rows[hdr]]
    ix = {
        "id": _column(headers, "ID", fallback=1), "type": _column(headers, "Type", fallback=2),
        "status": _column(headers, "Status", fallback=3), "first": _column(headers, "First Name", fallback=4),
        "last": _column(headers, "Last Name", fallback=5),
    }
    balances = dict(transfer.read_balances(balances_path))
    items: list[dict] = []
    for r in rows[hdr + 1:]:
        def cell(key):
            i = ix[key]
            return r[i] if i is not None and i < len(r) else None
        mid = transfer.parse_id(cell("id"))
        if not mid:
            continue
        status = str(cell("status") or "").strip()
        mtype = str(cell("type") or "").strip()
        if not final and status.casefold() not in ("in-field", "mtc"):
            continue
        balance = float(balances.get(mid, 0.0))
        is_sister = "sister" in mtype.casefold()
        target = sister if (final and is_sister) else base
        item = _item({"id": mid, "first_name": cell("first"), "last_name": cell("last"), "type": mtype,
                      "status": status}, target, NOTE_SISTER if (final and is_sister) else NOTE_NORMAL,
                     "Sister" if (final and is_sister) else "Standard", balance)
        items.append(item)
    return items


def soutien_download(ctx: TaskContext, cfg) -> tuple[Path, Path]:
    """Download the soutien roster view and the balances workbook with a browser."""
    url = cfg.get("urls.soutien_roster") or cfg.get("urls.transfer_roster")
    if not url:
        url = ctx.ask("Roster URL", title="Roster").strip()
        if url:
            cfg.set("urls.soutien_roster", url)
            try:
                cfg.save()
            except OSError:
                pass
    files = transfer.fetch_files(ctx, cfg, roster=True, balances=True, roster_url=url,
                                 folder=transfer.DOWNLOAD_DIR.parent / "soutien")
    if not files["roster"] or not files["balances"]:
        raise RuntimeError("Roster and balances are both needed.")
    return files["roster"], files["balances"]


# =============================================================================== payment records
STATUS_BY_RESULT = {True: "paid", False: "failed"}


def payment_record(item: dict, final: bool, today: dt.date | None = None) -> dict:
    """The ``sacred_fund_payments`` row for one distribution item."""
    return {"date": (today or dt.date.today()).isoformat(), "missionary_id": str(item.get("id") or ""),
            "name": item.get("name") or "", "category": item.get("category") or "",
            "balance_before": int(round(_num(item.get("balance")))), "amount": int(item.get("amount") or 0),
            "status": "planned", "final_transfer": bool(final), "note": item.get("note") or ""}


def record_planned(store, items: Iterable[dict], final: bool, today: dt.date | None = None) -> int:
    """Save each item as a 'planned' payment (or reset its existing record on a retry).
    Stores the record id in ``item['record_id']``. Returns how many records were written."""
    n = 0
    for it in items:
        rec = payment_record(it, final, today)
        if it.get("record_id") and store.get("sacred_fund_payments", it["record_id"]):
            store.update("sacred_fund_payments", it["record_id"],
                         {"status": "planned", "amount": rec["amount"], "date": rec["date"]})
        else:
            it["record_id"] = store.insert("sacred_fund_payments", rec)["id"]
        n += 1
    return n


def record_result(store, item: dict, ok: bool | None) -> None:
    """paid / failed after a submit attempt; not attempted (None) stays 'planned'."""
    if ok is None or not item.get("record_id"):
        return
    store.update("sacred_fund_payments", item["record_id"], {"status": STATUS_BY_RESULT[bool(ok)]})


# =============================================================================== helpers for the UI
def default_checked(item: dict, final: bool, soutien: bool = False) -> bool:
    if item["amount"] <= 0:
        return False
    if soutien and final and str(item["status"]).casefold() != "in-field":
        return False
    return True


def totals(items: Iterable[dict]) -> tuple[int, int]:
    items = list(items)
    return len(items), sum(int(i["amount"]) for i in items)


CSV_FIELDS = ["name", "type", "status", "balance", "amount", "category", "note", "result"]


def write_csv(path: str | Path, items: Iterable[dict]) -> int:
    n = 0
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for it in items:
            w.writerow(it)
            n += 1
    return n


# =============================================================================== worker pool
class PaymentPool:
    """Runs ``items`` through N workers (each worker = object with ``pay(item)->bool`` and ``close()``).

    * a worker that fails to start just drops out; the others carry on;
    * ``task_done`` is always called, so nothing can hang;
    * items nobody got to (stop requested / every worker failed) are reported as ``None``.
    """

    def __init__(self, items: Sequence[Any], worker_factory: Callable[[int], Any], n_workers: int,
                 on_result: Callable[[Any, bool | None], None] | None = None,
                 should_stop: Callable[[], bool] | None = None,
                 on_error: Callable[[str], None] | None = None):
        self.items = list(items)
        self.factory = worker_factory
        self.n = max(1, min(int(n_workers), max(1, len(self.items))))
        self.on_result = on_result or (lambda item, ok: None)
        self.should_stop = should_stop or (lambda: False)
        self.on_error = on_error or (lambda msg: None)
        self.results: dict[int, bool | None] = {}
        self._lock = threading.Lock()

    def _record(self, idx: int, item: Any, ok: bool | None) -> None:
        with self._lock:
            self.results[idx] = ok
        try:
            self.on_result(item, ok)
        except Exception:  # noqa: BLE001 - a UI callback must never kill a worker
            pass

    def _work(self, q: "queue.Queue[tuple[int, Any]]", wid: int) -> None:
        worker = None
        try:
            worker = self.factory(wid)
        except Exception as e:  # noqa: BLE001
            self.on_error(f"Worker {wid + 1} could not start: {e}")
            return
        try:
            while not self.should_stop():
                try:
                    idx, item = q.get_nowait()
                except queue.Empty:
                    break
                try:
                    ok = bool(worker.pay(item))
                except Exception as e:  # noqa: BLE001
                    self.on_error(f"{getattr(item, 'get', lambda k, d=None: d)('name', item)}: {e}")
                    ok = False
                finally:
                    q.task_done()
                self._record(idx, item, ok)
        finally:
            try:
                worker.close()
            except Exception:  # noqa: BLE001
                pass

    def run(self) -> dict[int, bool | None]:
        q: "queue.Queue[tuple[int, Any]]" = queue.Queue()
        for i, item in enumerate(self.items):
            q.put((i, item))
        threads = [threading.Thread(target=self._work, args=(q, w), daemon=True, name=f"pay-{w}")
                   for w in range(self.n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        while True:  # whatever is left was never attempted
            try:
                idx, item = q.get_nowait()
            except queue.Empty:
                break
            q.task_done()
            self._record(idx, item, None)
        return dict(self.results)


# =============================================================================== Selenium: IMOS payment pages
def _input_field(element, text: Any, delay: float = 2.0) -> None:
    """Legacy inpField: select all, delete, wait, type (the wait lets the Angular filter settle)."""
    from selenium.webdriver.common.keys import Keys
    element.send_keys(Keys.CONTROL, "a")
    element.send_keys(Keys.DELETE)
    time.sleep(delay)
    element.send_keys(str(text))


def pay_missionary(driver, window, name: str, amount: Any, note: str, wait_time: float = 10) -> bool:
    """Create one missionary payment on the IMOS 'submit' page. Port of MissionaryPayment.enterName.
    Returns True when the submit button was clicked, False when the page could not be driven."""
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.common.by import By

    def present(xp):
        return WebDriverWait(driver, wait_time).until(EC.presence_of_element_located((By.XPATH, xp)))

    amount = str(amount)
    driver.switch_to.window(window)
    if driver.current_url != SUBMIT_URL:
        driver.get(SUBMIT_URL)
        time.sleep(5)
    try:
        _input_field(present(XP_NAME_FILTER), name)
        time.sleep(0.5)
        present(XP_NAME_LINK).click()
        time.sleep(0.5)
        present(XP_EDIT_BUTTON).click()
        time.sleep(3)
        amount_field = present(XP_AMOUNT)
        amount_field.click()
        _input_field(amount_field, amount)
        time.sleep(3)
        _input_field(present(XP_NOTES), note)
        WebDriverWait(driver, wait_time).until(
            EC.visibility_of_element_located((By.XPATH, XP_SUBMIT))).click()
        return True
    except Exception:  # noqa: BLE001 - fall back to the already-open edit form, as the legacy script did
        try:
            amount_field = present(XP_AMOUNT)
            amount_field.click()
            _input_field(amount_field, amount)
            time.sleep(1.5)
            try:
                _input_field(present(XP_NOTES), note)
            except Exception:  # noqa: BLE001
                pass
            WebDriverWait(driver, wait_time).until(
                EC.visibility_of_element_located((By.XPATH, XP_SUBMIT))).click()
            return True
        except Exception:  # noqa: BLE001
            driver.get(SUBMIT_URL)   # back to the list, dropping the half-edited payment
            try:
                driver.switch_to.alert.accept()
            except Exception:  # noqa: BLE001
                pass
            return False


class _CredentialCfg:
    """cfg wrapper that supplies the IMOS login asked for once, so parallel browsers don't each ask."""

    def __init__(self, cfg, username: str, password: str):
        self._cfg, self._over = cfg, {"imos.username": username, "imos.password": password}

    def get(self, key, default=None):
        return self._over[key] if key in self._over else self._cfg.get(key, default)


class ImosPaymentWorker:
    """One signed-in Chrome with several tabs on the missionary-payments submit page."""

    def __init__(self, ctx: TaskContext, cfg, login_lock: threading.Lock, index: int, tabs: int = 5):
        from ..core.browser import IMOS_HOME, chrome_driver, imos_login
        self.ctx, self.index = ctx, index
        self.driver = chrome_driver(cfg)
        try:
            with login_lock:               # one login / 2FA prompt at a time
                imos_login(self.driver, ctx, cfg, IMOS_HOME)
            for _ in range(tabs):
                self.driver.execute_script("window.open('');")
            self.driver.execute_script("window.alert = null;")
            self.windows = self.driver.window_handles
            for handle in self.windows:
                self.driver.switch_to.window(handle)
                self.driver.get(SUBMIT_URL)
                time.sleep(2)
        except BaseException:
            self.close()
            raise
        self._n = 0
        ctx.log(f"Browser {index + 1} ready.")

    def pay(self, item: dict) -> bool:
        window = self.windows[self._n % len(self.windows)]
        self._n += 1
        return pay_missionary(self.driver, window, item["name"], item["amount"], item["note"])

    def close(self) -> None:
        from ..core.browser import safe_quit
        safe_quit(self.driver)


def submit_payments(ctx: TaskContext, cfg, items: Sequence[dict],
                    on_result: Callable[[dict, bool | None], None] | None = None,
                    workers: int | None = None, store=None, final: bool = False) -> dict[str, int]:
    """Pay ``items`` through IMOS with N parallel browsers. Returns counts {done, failed, skipped}.

    With a ``store`` every payment is recorded in ``sacred_fund_payments`` (planned, then paid / failed)."""
    items = [i for i in items if int(i["amount"]) > 0]
    if not items:
        raise ValueError("Nothing to pay.")
    if store is not None:
        record_planned(store, items, final)
    workers = workers or int(cfg.get("sacred_fund.workers") or 2)
    username = cfg.get("imos.username") or ctx.ask("Username", title="Sign in")
    password = cfg.get("imos.password") or ctx.ask("Password", title="Sign in", secret=True)
    login_cfg = _CredentialCfg(cfg, username, password)
    lock = threading.Lock()
    counter = {"done": 0, "failed": 0}
    total = len(items)

    def result(item, ok):
        if ok is not None:
            counter["done" if ok else "failed"] += 1
        if store is not None:
            try:
                record_result(store, item, ok)
            except Exception as e:  # noqa: BLE001 - never stop paying because a record could not be saved
                ctx.warn(f"{item.get('name')}: payment result not saved ({e})")
        ctx.progress(counter["done"] + counter["failed"], total,
                     f"{counter['done']} paid, {counter['failed']} failed of {total}")
        if on_result:
            on_result(item, ok)

    ctx.log(f"Paying {total} missionaries with {min(workers, total)} browser(s)...")
    pool = PaymentPool(items, lambda wid: ImosPaymentWorker(ctx, login_cfg, lock, wid), workers,
                       on_result=result, should_stop=lambda: ctx.cancelled, on_error=ctx.error)
    res = pool.run()
    skipped = sum(1 for v in res.values() if v is None)
    ctx.log(f"Finished: {counter['done']} submitted, {counter['failed']} failed, {skipped} not attempted.")
    if ctx.cancelled:
        raise TaskCancelled()
    return {"done": counter["done"], "failed": counter["failed"], "skipped": skipped}


def create_preset_payments(ctx: TaskContext, cfg) -> None:
    """Open the IMOS 'preset missionary payments' page, configure and generate the list.
    Port of SacredFundProcessor.create_payments - the two ``input()`` pauses are dialogs now."""
    from ..core.browser import IMOS_HOME, chrome_driver, imos_login, safe_quit, wait_for

    driver = chrome_driver(cfg)
    try:
        imos_login(driver, ctx, cfg, IMOS_HOME)
        driver.get(PRESET_URL)
        ctx.pause("Set the period dates in the browser, then Continue.", title="Dates")
        # turn off the area, missionary and role adjustments
        for xp in (XP_PRESET_AREA, XP_PRESET_MISSIONARY, XP_PRESET_ROLE):
            wait_for(driver, xp, "xpath", timeout=15).click()
        wait_for(driver, XP_PRESET_GENERATE, "xpath", timeout=15).click()
        ctx.log("Generating the list...")
        wait_for(driver, XP_PRESET_SELECT_ALL, "xpath", timeout=30).click()
        ctx.pause("Review the list in the browser, then Continue to submit.", title="Review")
        wait_for(driver, XP_PRESET_SUBMIT, "xpath", timeout=15).click()
        ctx.pause("Wait until the payments appear in IMOS, then Continue.", title="Wait")
        ctx.ok("Preset payments created.")
    finally:
        safe_quit(driver)
