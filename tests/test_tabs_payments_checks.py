"""GUI-level tests for the Payments and Checks tabs (dialogs and external systems are faked; a temp SQLite store)."""
import tkinter as tk
import time
from pathlib import Path

import pytest

from finance_app.core.config import Config
from finance_app.tasks import checks as chk
from finance_app.tasks import payments as pay
from finance_app.ui import dialogs
from finance_app.ui.app import FinanceApp


@pytest.fixture
def app(tmp_path, monkeypatch):
    cfg = Config(path=tmp_path / "config.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    try:
        a = FinanceApp(cfg, background=False)
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    shown = {"error": [], "info": [], "confirm": []}
    monkeypatch.setattr(dialogs, "error", lambda parent, msg, title="Error": shown["error"].append(msg))
    monkeypatch.setattr(dialogs, "info", lambda parent, msg, title="": shown["info"].append(msg))
    monkeypatch.setattr(dialogs, "confirm", lambda parent, msg, title="": shown["confirm"].append(msg) or True)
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


def tab_of(app, module):
    app.show_tab(module)
    app.update()
    t = app.tabs.get(module)
    assert t is not None, f"{module} tab failed to load"
    return t


# ----------------------------------------------------------------------------- payments tab
def test_payments_tab_loads_and_switches_kind(app):
    t = tab_of(app, "payments")
    t.kind.set(pay.APARTMENT)
    t._kind_changed()
    app.update()
    assert t.apt_box.winfo_manager() and not t.lines_box.winfo_manager()
    t.kind.set(pay.ETRANSFER)
    t._kind_changed()
    assert not t.s_check.get() and not t.s_db.get()
    t.kind.set(pay.CHECK)
    t._kind_changed()
    assert t.s_check.get() and t.s_db.get() and t.lines_box.winfo_manager()


def test_payments_validation_blocks_processing(app):
    t = tab_of(app, "payments")
    t.requester.set("")
    t.process()                                    # empty form
    assert app.shown["error"] and "Fix the errors" in app.shown["error"][0]
    text = t.summary.get("1.0", "end")
    assert "Beneficiary" in text and "no lines" in text and "Requester" in text
    assert not app.runner.running_names


def test_payments_vendor_list(app):
    app.store.insert("vendors", {"name": "Agence Top"})
    t = tab_of(app, "payments")
    t._refresh_vendors()
    values = t.beneficiary_box.cget("values")
    assert "AGENCE TOP" in values and "SODECI" in values         # seeded vendors are offered too


def test_payments_imos_step_needs_browser(app):
    t = tab_of(app, "payments")
    t.beneficiary.set("acme")
    t.requester.set("elder x")
    t.lines.add("plumbing", 12500, "42")
    t.s_imos.set(True)
    assert t.preview() is False
    assert "Sign in first" in t.summary.get("1.0", "end")


def test_apartment_preview_and_validation(app):
    t = tab_of(app, "payments")
    t.kind.set(pay.APARTMENT)
    t._kind_changed()
    t.beneficiary.set("mme kone")
    t.apt_name.set("riviera")
    t.apt_rent.set("150000")
    t.apt_months_rent.set("3")
    t.apt_months_deposit.set("2")
    t.apt_agency.set("agence top")
    app.update()
    label = t.apt_preview.cget("text")
    assert "450,000" in label and "300,000" in label and "AGENCE TOP" in label
    t.apt_months_rent.set("x")
    assert t.preview() is False
    assert "Rent months must be a whole number" in t.summary.get("1.0", "end")


class FakePrinter:
    outputs = []

    def __init__(self, mode):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def output(self, path, pages=None, printer=""):
        FakePrinter.outputs.append(Path(path).name)
        return "printed"


def test_full_check_flow_records_the_check_in_the_store(app, monkeypatch, tmp_path):
    FakePrinter.outputs.clear()
    monkeypatch.setattr(pay, "ExcelPrinter", FakePrinter)
    monkeypatch.setattr(pay, "fill_workbook", lambda t, cells, label, sheet=None, page=None: tmp_path / f"{label}.xlsx")
    monkeypatch.setattr(pay, "output_check", lambda ctx, cfg, excel, path, label: excel.output(path, (1, 1)))
    monkeypatch.setattr(dialogs, "ask_text", lambda parent, prompt, default="", title="", secret=False: "1001")

    t = tab_of(app, "payments")
    t.beneficiary.set("acme sarl")
    t.requester.set("elder x")
    t.lines.add("plumbing", 12500, "42")
    t.process()
    wait_idle(app)
    rows = app.store.list("checks")
    assert [(r["check_number"], r["vendor"], r["amount"], r["status"]) for r in rows] == \
        [("1001", "ACME SARL", 12500, "drafted")]
    assert rows[0]["lines"] == [{"description": "PLUMBING", "amount": 12500, "account": "42"}]
    assert len(FakePrinter.outputs) == 2
    assert "Done." in t.summary.get("1.0", "end")
    assert t.beneficiary.get() == "" and len(t.lines.items()) == 0        # form cleared after full success
    assert app.shown["confirm"] and "12,500" in app.shown["confirm"][0]


def test_failed_step_keeps_the_form(app, monkeypatch, tmp_path):
    class Offline:
        def __init__(self, mode): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def output(self, path, pages=None, printer=""): raise RuntimeError("printer offline")

    monkeypatch.setattr(pay, "ExcelPrinter", Offline)
    monkeypatch.setattr(pay, "fill_workbook", lambda t, cells, label, sheet=None, page=None: tmp_path / f"{label}.xlsx")
    monkeypatch.setattr(pay, "output_check", lambda ctx, cfg, excel, path, label: excel.output(path, (1, 1)))
    monkeypatch.setattr(dialogs, "ask_text", lambda *a, **k: "1")
    t = tab_of(app, "payments")
    t.beneficiary.set("acme")
    t.requester.set("x")
    t.lines.add("d", 5, "00")
    t.s_check.set(False)
    t.s_db.set(False)
    t.process()
    wait_idle(app)
    assert t.beneficiary.get().upper() == "ACME"                          # not cleared
    assert "failed: Print PRF" in t.summary.get("1.0", "end")
    assert app.store.list("checks") == []


# ----------------------------------------------------------------------------- checks tab
def _seed_checks(app):
    a = app.store.insert("checks", {"vendor": "A", "description": "d1", "amount": 1000, "check_number": "5",
                                    "status": "drafted", "date": "2026-01-02", "payment_type": "check"})
    b = app.store.insert("checks", {"vendor": "B", "description": "d2", "amount": 2000, "check_number": "6",
                                    "status": "journaled", "date": "2026-01-03", "payment_type": "utility"})
    return a, b


def test_checks_tab_lists_and_marks(app):
    a, b = _seed_checks(app)
    t = tab_of(app, "checks")
    wait_idle(app)
    assert len(t.table) == 1                                 # default filter: not journaled yet
    t.status.set("All")
    t.refresh()
    wait_idle(app)
    assert len(t.table) == 2 and t.count_label.cget("text") == "2 checks"
    iid = next(i for i in t.table.tree.get_children() if t.table.row_data(i)["id"] == a["id"])
    t.table.tree.selection_set(iid)
    app.update()
    assert "1 selected" in t.selection_label.cget("text")
    t.mark(chk.RECEIPTED)
    wait_idle(app)
    assert app.store.get("checks", a["id"])["status"] == "receipted"
    t.table.tree.selection_set(next(i for i in t.table.tree.get_children() if t.table.row_data(i)["id"] == a["id"]))
    t.mark(chk.VOID)
    wait_idle(app)
    assert app.store.get("checks", a["id"])["voided"] is True


def test_checks_tab_type_filter(app):
    _seed_checks(app)
    t = tab_of(app, "checks")
    wait_idle(app)
    t.status.set("All")
    t.ptype.set("Utility")
    t.refresh()
    wait_idle(app)
    assert [r["vendor"] for r in t.table.all_rows()] == ["B"]


def test_checks_tab_add_validation_and_insert(app):
    t = tab_of(app, "checks")
    wait_idle(app)
    t.add_check()                                  # empty -> error dialog, nothing added
    assert app.shown["error"] and app.store.list("checks") == []
    t.n_vendor.set("acme")
    t.n_desc.set("plumbing")
    t.n_amount.set("12 500")
    t.n_number.set("42")
    t.n_account.set_code("42")
    t.add_check()
    wait_idle(app)
    rows = app.store.list("checks")
    assert [(r["vendor"], r["description"], r["amount"], r["check_number"], r["account_code"]) for r in rows] == \
        [("ACME", "PLUMBING", 12500, "42", "42")]
    assert t.n_vendor.get() == ""


def test_checks_tab_journal_requires_browser(app):
    _seed_checks(app)
    t = tab_of(app, "checks")
    wait_idle(app)
    t.journal()                                    # nothing selected
    assert app.shown["info"]
    t.table.tree.selection_set(t.table.tree.get_children()[0])
    t.journal()                                    # browser not open
    assert any("Sign in first" in m for m in app.shown["error"])
