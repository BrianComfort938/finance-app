"""The office USD ledger, the "no receipt" choice and the PRF payment method, on the real screens."""
import datetime as dt
from decimal import Decimal

import pytest

from finance_app.core import office
from finance_app.core.config import Config
from finance_app.tasks import payments as pay
from finance_app.tasks import usd, wf_cloud
from finance_app.ui import receipts
from tests.test_wf_tabs_v2 import app, mongo, pump, tx  # noqa: F401 - fixtures and helpers


def test_amounts():
    assert usd.parse_usd("$1,250.50") == Decimal("1250.50")
    for bad in ("", "abc", "0", "-5", "1.234", "nan"):
        with pytest.raises(ValueError):
            usd.parse_usd(bad)
    rows = [{"direction": "in", "amount": 0.1}] * 3 + [{"direction": "out", "amount": 0.3}]
    assert usd.summary(rows)["balance"] == 0


def test_ledger(app):  # noqa: F811
    app.show_tab("usd")
    t = app.tabs["usd"]

    def add(direction, person, amount):
        t.direction.set(direction)
        t.person.set(person)
        t.amount.set(amount)
        t.add()
    add("in", "Elder Palmer", "500")
    add("out", "Elder Smith", "20.50")
    assert pump(app, lambda: t.vals["balance"].cget("text") == "479.50")
    assert t.person.get() == "" and sorted(r["number"] for r in app.store.list("usd_transactions")) == [1, 2]
    add("out", "", "5")
    assert "person" in app.shown[-1].lower() and app.store.count("usd_transactions") == 2
    row = next(r for r in app.store.list("usd_transactions") if r["direction"] == "out")
    app.store.delete("usd_transactions", row["id"])
    assert pump(app, lambda: t.vals["balance"].cget("text") == "500.00")


def test_no_receipt_prints_nothing(app, mongo, monkeypatch):  # noqa: F811
    printed = []
    monkeypatch.setattr(wf_cloud, "output_html", lambda *a, **k: printed.append(a) or "ok")
    mongo["workingfund"]["transactions"].insert_one(
        {"mission": "south", "beneficiary": "Bank", "accountCode": "00", "description": "No change", "amount": -3,
         "method": "cash", "logged": False, "createdAt": dt.datetime.now()})
    app.show_tab("wf_review")
    t = app.tabs["wf_review"]
    t.refresh()
    assert pump(app, lambda: t.cur is not None)
    t.none_btn.invoke()
    assert pump(app, lambda: app.store.count("transactions") == 1 and t.cur is None), app.shown
    rec = app.store.list("transactions")[0]
    assert rec["receipt_status"] == "none" and not rec["printed_at"] and rec["amount"] == -3 and not printed


def test_bulk_print_skips_none(app, monkeypatch):  # noqa: F811
    got = []
    monkeypatch.setattr(receipts.wr, "print_records", lambda ctx, cfg, store, rows: got.append(len(rows)) or [])
    rows = [tx(app, receipt_status="none"), tx(app), tx(app)]
    receipts.print_rows(app, app, rows)
    assert pump(app, lambda: got == [2])
    receipts.print_rows(app, app, rows[:1])         # chosen by itself it still prints
    assert pump(app, lambda: got == [2, 1])


def test_request_and_method_choices(app):  # noqa: F811
    app.show_tab("wf_request")
    r = app.tabs["wf_request"]
    r.no_receipt.set(True)
    r._paper_changed("none")
    assert not r.do_print.get()
    r.do_print.set(True)
    r._paper_changed("print")
    assert not r.no_receipt.get()
    app.show_tab("payments")
    p = app.tabs["payments"]
    p.kind.set("etransfer")
    p._kind_changed()
    assert p.prf_method.get() == "etransfer"
    p.kind.set("apartment")
    p._kind_changed()
    assert p.prf_method.get() == "check"


def test_prf_shows_check_or_eft(tmp_path, monkeypatch):
    from openpyxl import load_workbook
    monkeypatch.setattr(office, "OUTPUT_DIR", tmp_path)
    cfg = Config(path=tmp_path / "c.json", use_keyring=False)
    p = pay.Payment("ACME", [pay.Line("RENT", 5, "04")], "05/03/2026", "X")
    assert pay.prf_cells(p, cfg)["B13"] == "Check"
    p.method = pay.ETRANSFER
    ws = load_workbook(office.fill_workbook(pay.PRF_TEMPLATE, pay.prf_cells(p, cfg), "prf")).active
    assert ws["B12"].value == "Payment Method" and ws["B13"].value == "EFT"


def test_invoice_date_is_its_own_date(app):  # noqa: F811
    app.show_tab("payments")
    t = app.tabs["payments"]
    t.beneficiary.set("ACME")
    t.date.var.set("31/12/2026")
    p = t._collect().payments[0]
    assert pay.prf_cells(p, app.cfg)["F33"] is None                      # empty, never the day of the check
    t.invoice_date.var.set("12/12/2026")
    p = t._collect().payments[0]
    assert pay.prf_cells(p, app.cfg)["F33"] == "12/12/2026" and pay.check_record(p, "1")["date"] == "2026-12-31"
    p.lines, p.requester, p.invoice_date = [pay.Line("RENT", 5, "04")], "X", ""
    errors, warns = pay.validate_payment(p, kind=pay.CHECK, steps=pay.Steps())
    assert not errors and "invoice date" in warns[0]
    errors, _ = pay.validate_payment(p, kind=pay.ETRANSFER, steps=pay.Steps(imos=True))
    assert "Invoice date" in errors[0]
    t.clear_form()
    assert t.invoice_date.get_text() == ""
