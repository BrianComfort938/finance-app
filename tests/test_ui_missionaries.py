"""Drives the Transfer / Sacred Funds / Zone Refills / Portal tabs in a real (hidden) Tk window,
on a temp SQLite record store, with every external system (browsers, Google) replaced by stubs."""
import datetime as dt
import time
import tkinter as tk

import pytest

from finance_app.core.config import Config
from finance_app.tasks import portal as portal_logic
from finance_app.tasks import sacred, transfer, zone_refills
from finance_app.ui.app import FinanceApp


@pytest.fixture
def app(tmp_path):
    cfg = Config(path=tmp_path / "config.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    try:
        a = FinanceApp(cfg, background=False)
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    a.withdraw()
    yield a
    a.destroy()


def pump(app, timeout=20.0):
    """Run the Tk event loop until no task is running (and flush posted callbacks)."""
    end = time.time() + timeout
    while time.time() < end:
        app.update()
        if not app.runner.running_names:
            break
        time.sleep(0.01)
    for _ in range(5):
        app.update()
        time.sleep(0.01)


def quiet(tab):
    """Replace modal dialogs with recorders (a real messagebox would block the test)."""
    seen = {"info": [], "error": [], "warn": [], "confirm": []}
    tab.info = lambda m, t="": seen["info"].append(m)
    tab.error = lambda m, t="": seen["error"].append(m)
    tab.warn = lambda m, t="": seen["warn"].append(m)
    tab.confirm = lambda m, t="": (seen["confirm"].append(m) or True)
    return seen


def get(app, module):
    app.show_tab(module)
    app.update()
    tab = app.tabs.get(module)
    assert tab is not None, f"{module} failed to load"
    return tab


def test_all_four_tabs_load(app):
    for m in ("transfer", "sacred_funds", "zone_refills", "portal"):
        get(app, m)


# ----------------------------------------------------------------------------- sacred funds
ITEMS = [
    {"id": 1, "first_name": "A", "last_name": "One", "name": "One, A", "type": "Elder", "status": "In-Field",
     "balance": 6000.0, "amount": 50000, "note": "n", "category": "Standard", "result": ""},
    {"id": 2, "first_name": "B", "last_name": "Two", "name": "Two, B", "type": "Sister", "status": "In-Field",
     "balance": 70000.0, "amount": -14000, "note": "n", "category": "Standard", "result": ""},
    {"id": 3, "first_name": "C", "last_name": "Three", "name": "Three, C", "type": "Elder", "status": "MTC",
     "balance": 0.0, "amount": 56000, "note": "n", "category": "Standard", "result": ""},
]


def fresh_items():
    return [dict(i) for i in ITEMS]


def test_sacred_calculate_edit_submit_retry(app, monkeypatch):
    tab = get(app, "sacred_funds")
    seen = quiet(tab)
    monkeypatch.setattr(sacred, "calculate_from_db", lambda ctx, cfg, final, refresh, store=None: fresh_items())
    tab.calculate()
    pump(app)

    rows = tab.table.all_rows()
    assert [r["name"] for r in rows] == ["One, A", "Two, B", "Three, C"]
    # negative amount is not ticked; the others are
    assert [r["name"] for r in tab.table.checked_rows()] == ["One, A", "Three, C"]
    assert "106,000" in tab.totals.cget("text")

    # editing an amount: junk keeps the old value, digits replace it
    iid = rows[0]["_iid"]
    assert tab._on_edit(iid, "amount", "abc") == 50000
    assert tab._on_edit(iid, "amount", "45 000") == 45000
    tab.table.update_row(iid, amount=45000)
    tab._update_totals()
    assert "101,000" in tab.totals.cget("text")

    # submit: first run One succeeds, Three fails
    calls = []

    def fake_submit(ctx, cfg, items, on_result, workers, store=None, final=False):
        calls.append([i["name"] for i in items])
        for i in items:
            on_result(i, i["name"] == "One, A")
        return {"done": 1, "failed": 1, "skipped": 0}

    monkeypatch.setattr(sacred, "submit_payments", fake_submit)
    tab.submit(retry=False)
    pump(app)
    results = {r["name"]: r["result"] for r in tab.table.all_rows()}
    assert results == {"One, A": "Submitted", "Two, B": "", "Three, C": "Failed"}
    assert calls == [["One, A", "Three, C"]]
    assert seen["confirm"] and "101,000" in seen["confirm"][0]
    assert seen["info"] and "Retry" in seen["info"][-1]

    # retry only touches the failed one - never the already-submitted payment
    tab.submit(retry=True)
    pump(app)
    assert calls[-1] == ["Three, C"]

    # re-submitting everything skips what was already submitted
    for r in tab.table.all_rows():
        tab.table.set_checked(r["_iid"], True)
    tab.table.update_row(rows[1]["_iid"], amount=1000)
    calls.clear()
    tab.submit(retry=False)
    pump(app)
    assert "One, A" not in calls[-1]
    assert seen["warn"] and "already submitted" in seen["warn"][-1]


def test_sacred_submit_needs_something_ticked(app):
    tab = get(app, "sacred_funds")
    seen = quiet(tab)
    tab.submit(retry=False)
    assert seen["error"] and "Nothing to pay" in seen["error"][0]
    tab.submit(retry=True)
    assert seen["info"] and "No failed" in seen["info"][0]


def test_sacred_soutien_needs_files(app):
    tab = get(app, "sacred_funds")
    seen = quiet(tab)
    tab.mode.set("soutien")
    tab.calculate()
    assert seen["error"] and "roster" in seen["error"][0].lower()


def test_sacred_csv_export_requires_data(app):
    tab = get(app, "sacred_funds")
    seen = quiet(tab)
    tab.save_csv()
    assert seen["error"]


# ----------------------------------------------------------------------------- zone refills
ZONES = [
    {"zone": "COCODY", "sheet_id": "s1", "senior_comp": "K, J (1)", "travel": 50000, "health": 1, "refill": 26500,
     "new_balance": 75000, "status": "Needs refill"},
    {"zone": "DOKUI", "sheet_id": "s2", "senior_comp": "A, M (2)", "travel": 72000, "health": 1, "refill": None,
     "new_balance": None, "status": "OK - no refill"},
]


def test_zone_refill_flow(app, monkeypatch):
    tab = get(app, "zone_refills")
    seen = quiet(tab)
    monkeypatch.setattr(zr := zone_refills, "scan_zones", lambda ctx, cfg, on_zone=None, store=None: [dict(z) for z in ZONES])
    tab.scan()
    pump(app)
    rows = tab.table.all_rows()
    assert len(rows) == 2
    assert [r["zone"] for r in tab.table.checked_rows()] == ["COCODY"]       # only the one needing a refill
    assert "26,500" in tab.totals.cget("text")

    # edit the refill: new balance is recomputed, junk is ignored
    iid = rows[0]["_iid"]
    assert tab._on_edit(iid, "refill", "zzz") == 26500
    assert tab._on_edit(iid, "refill", "10600") == 10600
    assert tab.table.row_data(iid)["new_balance"] == 60000
    tab.table.update_row(iid, refill=10600)

    filled = []

    def fake_fill(ctx, cfg, zones, on_status, store=None):
        filled.extend(z["zone"] for z in zones)
        for z in zones:
            ctx.bridge.post(on_status, z, "Submitted - verify")
        return {}

    monkeypatch.setattr(zr, "fill_payments", fake_fill)
    tab.fill()
    pump(app)
    assert filled == ["COCODY"] and rows[0]["status"] == "Submitted - verify"

    written = []

    def fake_update(ctx, cfg, zones, clear, on_status, store=None):
        written.append(([z["zone"] for z in zones], clear))
        return len(zones)

    monkeypatch.setattr(zr, "update_sheets", fake_update)
    tab.clear_rows.set(True)
    tab.update_sheets()
    pump(app)
    assert written == [(["COCODY"], True)]
    assert any("cleared" in c for c in seen["confirm"])           # the destructive option is called out
    assert seen["info"] and "1 sheet" in seen["info"][-1]


def test_zone_fill_requires_ticked_refill(app):
    tab = get(app, "zone_refills")
    seen = quiet(tab)
    tab.fill()
    tab.update_sheets()
    assert len(seen["error"]) == 2 and not seen["confirm"]


# ----------------------------------------------------------------------------- transfer
def test_transfer_import_needs_a_file(app):
    tab = get(app, "transfer")
    seen = quiet(tab)
    tab.import_files()
    assert seen["error"]


def test_transfer_import_runs_task(app, monkeypatch):
    tab = get(app, "transfer")
    seen = quiet(tab)
    got = []
    monkeypatch.setattr(transfer, "import_files", lambda ctx, cfg, r, b, store=None: got.append((r, b)) or
                        {"roster": 3, "balances": 2, "unmatched": 1})
    monkeypatch.setattr(transfer, "load_summary", lambda ctx, cfg, store=None: {
        "status": [{"k": "In-Field", "n": 3}], "zones": [], "total": 3, "rows": [{
            "full_name": "Kone, Jean", "type": "Elder", "status": "In-Field",
            "zone": "Cocody", "position": "ZLL", "balance": 1500, "release_date": "2027-01-05"}]})
    tab.roster_path.set("r.xlsx")
    tab.import_files()
    pump(app)
    assert got == [("r.xlsx", None)]
    assert seen["info"] and "Unmatched" not in seen["info"][0] and "Roster: 3" in seen["info"][0]
    assert len(tab.table) == 1 and "3 missionaries" in tab.counts.cget("text")
    assert tab.table.all_rows()[0]["release"] == "05/01/2027"


def test_transfer_view_reads_the_store(app):
    app.store.replace_all("missionaries", [
        {"missionary_id": "1", "full_name": "Kone, Jean", "last_name": "Kone", "type": "Elder", "status": "In-Field",
         "zone": "COCODY", "balance": 1500, "release_date": "2027-01-05"}])
    tab = get(app, "transfer")
    tab.refresh()
    pump(app)
    assert [r["name"] for r in tab.table.all_rows()] == ["Kone, Jean"] and "1 missionaries" in tab.counts.cget("text")


def test_sacred_calculate_from_the_real_store(app):
    app.store.replace_all("missionaries", [
        {"missionary_id": "1", "first_name": "Jean", "last_name": "Kone", "type": "Elder", "status": "In-Field",
         "release_date": "2099-01-01", "balance": 6000}])
    tab = get(app, "sacred_funds")
    quiet(tab)
    tab.refresh_first.set(False)
    tab.calculate()
    pump(app)
    assert [(r["name"], r["amount"]) for r in tab.table.all_rows()] == [("Kone, Jean", 50000)]


def test_transfer_update_asks_before_opening_browser(app, monkeypatch):
    tab = get(app, "transfer")
    seen = quiet(tab)
    tab.confirm = lambda m, t="": False
    called = []
    monkeypatch.setattr(transfer, "update_transfer_instance", lambda *a, **k: called.append(1))
    tab.update(True, True)
    pump(app)
    assert not called


# ----------------------------------------------------------------------------- portal
class FakeSession:
    alive = False
    last_keepalive = None

    def __init__(self):
        self.calls = []

    def open(self, ctx, cfg):
        self.alive = True

    def switch(self, i):
        self.calls.append(("switch", i))

    def keep_alive(self, working, include_working=False):
        self.calls.append(("ka", working, include_working))
        return ["Journals"]

    def close(self):
        self.alive = False


def test_portal_open_switch_keepalive_close(app, monkeypatch):
    tab = get(app, "portal")
    quiet(tab)
    fake = FakeSession()
    tab.session = fake
    tab.open_browser()
    pump(app)
    assert fake.alive and str(tab.b_close.cget("state")) == "normal" and str(tab.b_open.cget("state")) == "disabled"

    tab.working.set(1)
    tab.switch_selected()
    pump(app)
    assert ("switch", 1) in fake.calls

    tab.keep_alive_now()
    pump(app)
    assert ("ka", 1, False) in fake.calls and "Last" in tab.ka_label.cget("text")
    assert "Refreshed: Journals" in app.log_box.get("1.0", "end")

    tab.close_browser()
    assert not fake.alive and str(tab.b_open.cget("state")) == "normal"


def test_portal_timer_fires_keep_alive(app):
    tab = get(app, "portal")
    quiet(tab)
    fake = FakeSession()
    fake.alive = True
    tab.session = fake
    tab.minutes.set(1)
    tab._set_open(True)
    tab._next_at = time.monotonic() - 1          # interval elapsed
    tab._tick()
    pump(app)
    assert any(c[0] == "ka" for c in fake.calls)
    assert tab._next_at > time.monotonic()        # timer re-armed


def test_refresh_targets_skip_working_tab():
    assert portal_logic.refresh_targets(3, 2) == [0, 1]
    assert portal_logic.refresh_targets(3, 0) == [1, 2]
    assert portal_logic.refresh_targets(3, 1, include_working=True) == [0, 1, 2]
    assert portal_logic.refresh_targets(1, 0) == []
