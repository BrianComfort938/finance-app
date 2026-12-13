"""Drives the Utility Bills / Prepaid Power / Food Orders tabs on a temp SQLite store, without Wave, Excel or a printer."""
import time
import tkinter as tk
from tkinter import messagebox

import pytest

from finance_app.core.config import Config
from finance_app.tasks import food as F
from finance_app.tasks import prepaid as P
from finance_app.tasks import utilities as U
from finance_app.ui.app import FinanceApp


@pytest.fixture
def app(tmp_path, monkeypatch):
    shown = []
    for name in ("showerror", "showwarning", "showinfo"):
        monkeypatch.setattr(messagebox, name, lambda title, msg, _n=name, **k: shown.append((_n, msg)))
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    cfg = Config(path=tmp_path / "config.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    try:
        a = FinanceApp(cfg, background=False)
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    a.shown = shown
    yield a
    a.destroy()


def wait_idle(app, timeout=20):
    end = time.time() + timeout
    time.sleep(0.05)
    while app.runner.running_names and time.time() < end:
        app.update()
        time.sleep(0.01)
    for _ in range(5):
        app.update()
        time.sleep(0.01)
    assert not app.runner.running_names, "task did not finish"


def tab(app, module):
    app.show_tab(module)
    app.update()
    t = app.tabs.get(module)
    assert t is not None, f"{module} did not load"
    return t


# ----------------------------------------------------------------------------- food
def test_food_messages(app):
    t = tab(app, "food")
    assert len(t.table) == 4
    t.generate()                                   # no headcounts yet -> nothing generated, warning shown
    assert t.msgs.inner.winfo_children() == []
    assert "people required" in app.log_box.get("1.0", "end")

    for iid in t.table.tree.get_children():
        t.table.update_row(iid, total=40)
    t.generate()
    boxes = t.msgs.inner.winfo_children()
    assert len(boxes) == 4
    text_widget = [w for w in boxes[0].winfo_children() if isinstance(w, tk.Text)][0]
    assert "Tchep au poulet: 20" in text_widget.get("1.0", "end")
    assert "13/01" in text_widget.get("1.0", "end")

    t.pickup.set("12h15")
    t.generate()
    text_widget = [w for w in t.msgs.inner.winfo_children()[0].winfo_children() if isinstance(w, tk.Text)][0]
    assert "12h15" in text_widget.get("1.0", "end")

    # MLC needs a date; manual event works without any database
    t.event.set(F.MLC)
    t.reset_rows()
    t.table.update_row(t.table.tree.get_children()[0], total=24)
    t.generate()
    assert "date required" in app.log_box.get("1.0", "end")
    t.event.set(F.OTHER)
    t.reset_rows()
    t.fetch()                                      # manual event: explains there is no query
    assert any("No automatic count" in m for _, m in app.shown)


def test_food_counts_from_the_missionary_list(app):
    app.store.replace_all("missionaries", [
        {"missionary_id": "1", "zone": "ABOISSO", "status": "In-Field", "position": "Zone Leader"},
        {"missionary_id": "2", "zone": "COCODY", "status": "In-Field", "position": "Companion"}])
    t = tab(app, "food")
    t.fetch()
    wait_idle(app)
    totals = {r["name"]: r["total"] for r in t.table.all_rows()}
    assert totals == {"Aboisso": 16, "Grand-Bassam": 15, "Cocody": 16, "Dokui": 15}


def test_food_locations_come_from_mission_settings(app):
    app.cfg.set("mission.conferences", [{"name": "Yamoussoukro", "date": "02/03"}])
    t = tab(app, "food")
    t.reset_rows()
    assert [(r["name"], r["date"]) for r in t.table.all_rows()] == [("Yamoussoukro", "02/03")]


def test_food_edit_validation(app):
    t = tab(app, "food")
    iid = t.table.tree.get_children()[0]
    assert t._edited(iid, "total", "35") == 35
    assert t._edited(iid, "total", "abc") == ""    # rejected, old value kept
    assert t._edited(iid, "date", " 20/01 ") == "20/01"


# ----------------------------------------------------------------------------- prepaid
def test_prepaid_recalculate_and_edit(app, tmp_path):
    t = tab(app, "prepaid")
    t.apartments = P.apartments_from_rows([
        {"id": 1, "appt_code": "178", "appt_name": "Cocody/Riviera", "power_meter_id": "0123"},
        {"id": 2, "appt_code": "204", "appt_name": "Bonoua"}])
    t.apartments[0].occupants, t.apartments[1].occupants = 4, 2
    t.rate.set("3000")
    t.weeks.set("6")
    t.recalculate()
    rows = t.table.all_rows()
    assert [r["weekly"] for r in rows] == [12000, 6000]
    assert [r["total"] for r in rows] == [72000, 36000]
    assert "108,000" in t.total_label.cget("text")

    # typing your own weekly figure keeps it when the rate changes
    iid = t.table.tree.get_children()[1]
    assert t._edited(iid, "weekly", "10 000") == 10000
    app.update()
    t.rate.set("5000")
    t.recalculate()
    assert [r["weekly"] for r in t.table.all_rows()] == [20000, 10000]

    # clearing the cell returns to rate x occupants
    iid = t.table.tree.get_children()[1]
    t._edited(iid, "weekly", "")
    app.update()
    assert [r["weekly"] for r in t.table.all_rows()] == [20000, 10000]

    # bad input is rejected, not crashed
    t.weeks.set("0")
    t.recalculate()
    assert any("whole numbers" in m for _, m in app.shown)


def test_prepaid_loads_from_the_store(app):
    app.store.insert("apartments", {"code": "178", "name": "COCODY/RIVIERA", "prepaid_power": True,
                                    "power_meter": "0123"})
    app.store.replace_all("missionaries", [{"missionary_id": "1", "house_id": "178"},
                                           {"missionary_id": "2", "house_id": "178"}])
    t = tab(app, "prepaid")
    t.rate.set("3000")
    t.load()
    wait_idle(app)
    assert [(r["name"], r["occupants"], r["weekly"]) for r in t.table.all_rows()] == [("COCODY/RIVIERA", 2, 6000)]


def test_prepaid_export_needs_data(app):
    t = tab(app, "prepaid")
    t.copy()
    assert any("Load first" in m for _, m in app.shown)


# ----------------------------------------------------------------------------- utilities
def _bills():
    return [U.Bill("A #1", 600_000, "044927342000", "12/11/25"),
            U.Bill("B #2", 500_000, "044035339000", "12/11/25"),
            U.Bill("C #3", 450_000, "044003395000", "12/11/25"),
            U.Bill("D #4", 400_000, "256254023000", "12/11/25")]


def test_utilities_selection_optimiser_and_quickpay(app):
    t = tab(app, "utilities")
    t._show_bills(_bills())
    assert "4 of 4 ticked" in t.sel_label.cget("text")
    assert "044-927-342-000 | 600000" in t.quick.get("1.0", "end")

    t.target.set("1000000")
    t.optimise()
    ticked = [U.Bill.from_row(r) for r in t.table.checked_rows()]
    assert sum(b.amount for b in ticked) == 1_000_000        # 600k + 400k or 500k + ... exactly 1,000,000
    assert "Best 1,000,000" in t.opt_label.cget("text")
    assert t.sel_label.cget("text").startswith(f"{len(ticked)} of 4")

    t.target.set("abc")
    t.optimise()
    assert any("whole number" in m for _, m in app.shown)


def test_utilities_amount_edit_and_remove_rows(app):
    t = tab(app, "utilities")
    t._show_bills(_bills())
    iid = t.table.tree.get_children()[0]
    assert t._validate_edit(iid, "amount", "650 000") == 650000
    assert t._validate_edit(iid, "amount", "oops") == 600000     # rejected, old value kept
    t.table.update_row(iid, amount=650000)
    t._selection_changed()
    assert "2,000,000" in t.sel_label.cget("text")              # 650k + 500k + 450k + 400k: edited amount counted

    t.table.set_checked(t.table.tree.get_children()[1], False)
    t._selection_changed()
    t._drop_rows()                                               # removes the three ticked rows
    assert len(t.table) == 1
    assert t.table.all_rows()[0]["apartment"] == "B #2"


def test_utilities_create_validation(app):
    t = tab(app, "utilities")
    t.create()                                                   # nothing ticked
    assert any("Tick bills first" in m for _, m in app.shown)
    t._show_bills(_bills()[:2])
    app.shown.clear()
    t.create()                                                   # no check number
    assert any("First check" in m for _, m in app.shown)

    mixed = _bills()[:2]
    mixed[1].kind = U.WATER
    t._show_bills(mixed)
    app.shown.clear()
    t.first_check.set("100")
    t.create()
    assert any("not both" in m for _, m in app.shown)
    assert app.runner.running_names == []                        # nothing was started


def test_utilities_load_stored_and_ignore(app):
    U.save_bills(app.store, _bills()[:2])
    t = tab(app, "utilities")
    t.load_from_db()
    wait_idle(app)
    assert len(t.table) == 2 and "2 bill(s) loaded" in app.log_box.get("1.0", "end")
    t.table.set_checked(t.table.tree.get_children()[1], False)
    t.remove_from_db()
    wait_idle(app)
    assert len(t.table) == 1
    statuses = {r["meter"]: r["status"] for r in app.store.list("utility_bills")}
    assert sorted(statuses.values()) == ["ignored", "unpaid"]


def test_utilities_create_records_checks_and_marks_paid(app, monkeypatch):
    monkeypatch.setattr(U, "render_and_output", lambda *a, **k: "saved")
    monkeypatch.setattr(U, "print_bill_images", lambda cfg, ids: "saved")
    monkeypatch.setattr(U, "ExcelPrinter", lambda mode: type("P", (), {"close": lambda self: None})())
    from finance_app.tasks import payments as pay
    monkeypatch.setattr(pay, "print_check_template", lambda *a, **k: "saved")
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    from finance_app.ui import dialogs
    monkeypatch.setattr(dialogs, "ask_text", lambda *a, **k: k.get("default") or (a[2] if len(a) > 2 else "100"))
    t = tab(app, "utilities")
    t._show_bills(_bills()[:3])
    t.first_check.set("100")
    t.create()
    wait_idle(app)
    checks = sorted(app.store.list("checks"), key=lambda r: r["check_number"])
    assert [(c["check_number"], c["amount"], c["payment_type"]) for c in checks] ==         [("100", 1_100_000, "utility"), ("101", 450_000, "utility")]
    assert {r["status"] for r in app.store.list("utility_bills")} == {"paid"}
    assert len(t.table) == 0
