"""Drive the working-fund tabs in a real window (temp SQLite store, mongomock portal, printing mode 'save')."""
import base64
import time
import tkinter as tk

import mongomock
import pytest
from bson import Binary

from finance_app.core.config import Config
from finance_app.tasks import wf_close, wf_cloud, wf_print
from finance_app.ui import dialogs
from finance_app.ui.app import FinanceApp

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


@pytest.fixture
def mongo():
    return mongomock.MongoClient()


def log_text(app) -> str:
    return app.log_box.get("1.0", "end")


@pytest.fixture
def app(tmp_path, monkeypatch, mongo):
    cfg = Config(path=tmp_path / "config.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    cfg.set("printing.mode", "save")
    cfg.set("working_fund.period", "007")
    cfg.set("mission.cloud_key", "south")
    cfg.set("mission.name", "South Mission")
    monkeypatch.setattr(wf_cloud, "RECEIPT_DIR", tmp_path / "receipts")
    monkeypatch.setattr(wf_cloud, "BACKUP_CSV", tmp_path / "backup.csv")
    monkeypatch.setattr(wf_cloud, "BATCH_DIR", tmp_path / "batches")
    monkeypatch.setattr(wf_print, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(wf_close, "CLOSURE_DIR", tmp_path / "closures")
    monkeypatch.setattr(wf_cloud, "make_sources", lambda c: [wf_cloud.MongoSource(c, client=mongo)])
    shown = []
    for name in ("error", "info", "warn"):
        monkeypatch.setattr(dialogs, name, lambda parent, msg, *a, **k: shown.append(msg))
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: True)
    try:
        a = FinanceApp(cfg, background=False)
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    a.shown = shown
    yield a
    a.destroy()


def pump(app, cond=lambda: True, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        app.update()
        if not app.runner.running_names and cond():
            break
        time.sleep(0.02)
    for _ in range(5):
        app.update()
    return cond()


def add_doc(mongo, **kw):
    doc = {"mission": "south", "beneficiary": "Elder Smith", "accountCode": "00", "description": "Taxi",
           "amount": 5000, "currency": "XOF", "method": "cash", "receiptImage": Binary(PNG),
           "signature": {"w": 100, "h": 40, "s": [[1, 1, 50, 20, 99, 39]]},
           "location": {"lat": 5.35, "lon": -4.0}, "clientCreatedAt": "2026-03-05T10:20:00Z", "logged": False}
    doc.update(kw)
    mongo["workingfund"]["transactions"].insert_one(doc)


def tx(app, **kw):
    row = {"date": "2026-03-05", "period": "007", "beneficiary": "Elder Smith", "description": "Taxi",
           "amount": 5000, "account_code": "00", "method": "cash"}
    row.update(kw)
    return app.store.insert("transactions", row)


# ----------------------------------------------------------------------------- review queue
def test_review_queue_approve_reject_undo(app, mongo):
    add_doc(mongo)
    add_doc(mongo, beneficiary="Soeur Kone", amount=2500, accountCode="02")
    tab = app.show_tab("wf_review")
    tab.refresh()
    assert pump(app, lambda: len(tab.queue) == 2)
    assert tab.cur is not None and tab.v_ben.get() == "Elder Smith" and tab.acct.code == "00"
    assert tab.v_amount.get() == "5,000" and tab.v_method.get() == "Cash"
    tab.v_desc.set("Taxi to conference")                     # an edit is kept and recorded
    tab.approve(False)
    assert pump(app, lambda: len(tab.queue) == 1)
    rows = app.store.list("transactions")
    assert len(rows) == 1 and rows[0]["description"] == "Taxi to conference" and rows[0]["source"] == "portal"
    assert tab.cur.beneficiary == "Soeur Kone"
    tab.reject()
    assert pump(app, lambda: len(tab.queue) == 0)
    assert len(tab.history) == 2 and str(tab.undo_btn.cget("state")) == "normal"
    tab.undo_last()                                           # undo the rejection
    assert pump(app, lambda: len(tab.queue) == 1)
    tab.undo_last()                                           # undo the approval -> voided
    assert pump(app, lambda: len(tab.queue) == 2)
    assert app.store.list("transactions") == []


def test_review_validation_and_duplicate_warning(app, mongo):
    tx(app)                                                    # same name + amount already recorded
    add_doc(mongo)
    tab = app.show_tab("wf_review")
    tab.refresh()
    assert pump(app, lambda: len(tab.queue) == 1)
    assert pump(app, lambda: len(tab.similar) == 1)
    assert "Possible duplicate" in log_text(app)
    tab.v_amount.set("")
    tab.approve(True)
    assert any("amount" in m.lower() for m in app.shown)
    assert len(app.store.list("transactions")) == 1


def test_review_with_no_sources(app, monkeypatch):
    monkeypatch.setattr(wf_cloud, "make_sources", lambda c: [])
    tab = app.show_tab("wf_review")
    tab.refresh()
    assert "No cloud source." in app.shown


# ----------------------------------------------------------------------------- dashboard
def test_dashboard(app):
    tx(app, amount=5000)
    tx(app, amount=2500, method="wave", account_code="02")
    tx(app, amount=99, period="006")
    tab = app.show_tab("wf_dashboard")
    assert pump(app, lambda: bool(tab.data))
    assert tab.card_vals["spent"].cget("text") == "7,500"
    assert tab.card_vals["remaining"].cget("text") == "7,492,500"
    assert len(tab.tables["account"]) == 2 and len(tab.tables["method"]) == 2
    tab.v_start.set("8 000 000")
    tab.save_start()
    assert pump(app, lambda: tab.card_vals["remaining"].cget("text") == "7,992,500")
    tab.period.set("6")
    tab.refresh()
    assert pump(app, lambda: tab.card_vals["spent"].cget("text") == "99")


# ----------------------------------------------------------------------------- cash & wave
def test_cash_and_wave(app):
    app.store.insert("wave_accounts", {"name": "Office", "opening_balance": 50000})
    tx(app, amount=10000)
    tab = app.show_tab("wf_cash")
    assert pump(app, lambda: "Office" in tab.wave_vars)
    tab.qty["3"].set("2")                                      # 2 x 10,000
    tab.wave_vars["Office"].set("45,000")
    tab.orange.set("500")
    assert tab.mobile_total.cget("text") == "Total 45,500"
    assert tab._counted == 65500
    tab.save_count()
    assert pump(app, lambda: app.store.count("cash_counts") == 1)
    assert app.store.list("cash_counts")[0]["total"] == 65500
    assert tab.rec_vals["remaining"].cget("text") == "7,490,000"
    tab.t_from.set("cash")
    tab.t_to.set("Office")
    tab.t_amount.set("5000")
    tab.add_transfer()
    assert "Transfer cash to Office recorded" in log_text(app)
    assert pump(app, lambda: any(r["name"] == "Office" and r["balance"] == 55000 for r in tab.wave_table.all_rows()))
    tab.clear_count()
    tab.load_last()
    assert tab.qty["3"].get() == "2" and tab.wave_vars["Office"].get() == "45000"


# ----------------------------------------------------------------------------- period close
def test_period_close(app):
    tx(app, amount=5000)
    tab = app.show_tab("wf_balance")
    assert pump(app, lambda: bool(tab.data))
    assert len(tab.acct_table) == 1 and "Total 5,000" in tab.total_lbl.cget("text")
    tab.fill_prf()
    assert pump(app, lambda: bool(tab.last_prf))
    tab.log_balance()
    assert app.store.count("balance_log") == 1
    tab.ask_start = lambda nxt, default: 7000000
    tab.close_period()
    assert app.cfg.get("working_fund.period") == "008"
    assert "Period 007 closed. Period 008 open." in log_text(app)
    p7 = next(r for r in app.store.list("fund_periods") if r["period"] == "007")
    assert p7["closed_on"] and p7["prf_file"].endswith(".xlsx")


# ----------------------------------------------------------------------------- request / search
def test_payment_request_tab(app):
    tab = app.show_tab("wf_request")
    tab.kind.set("Elder")
    tab.name.set("smith")
    tab.do_print.set(False)
    tab.lines.desc.set("Bus fare")
    tab.lines.amount.set("1500")
    tab.lines.acct.set_code("00")
    tab.submit()
    assert pump(app, lambda: app.store.count("transactions") == 1)
    row = app.store.list("transactions")[0]
    assert row["beneficiary"] == "Elder Smith" and row["amount"] == 1500 and row["period"] == "007"


def test_transactions_tab(app):
    tx(app, beneficiary="Elder Kouassi", amount=12500)
    tab = app.show_tab("wf_search")
    tab.query.set("kouassi")
    tab.search()
    assert pump(app, lambda: len(tab.table) == 1)
    tab.f_amount.set("700")
    tab.f_ben.set("Elder New")
    tab.f_desc.set("Water")
    tab.f_account.set_code("02")
    tab.add()
    assert app.store.count("transactions") == 2


def test_publish_dialog_opens(app, monkeypatch):
    from finance_app.ui import publish
    publish.open_publish(app)
    app.update()
    wins = [w for w in app.winfo_children() if isinstance(w, tk.Toplevel)]
    assert wins
    for w in wins:
        w.destroy()


# ----------------------------------------------------------------------------- numbers, receipts later, reprint
def test_transactions_tab_lists_the_period_and_reprints(app, monkeypatch):
    from finance_app.tasks import wf_records
    tx(app)
    tx(app, beneficiary="Soeur Kone", period="006")
    waiting = tx(app, beneficiary="Driver", receipt_status="waiting")
    tab = app.show_tab("wf_search")
    assert pump(app, lambda: len(tab.table) == 2)                 # the current period, newest first
    rows = [tab.table.row_data(i) for i in tab.table.tree.get_children()]
    assert [r["number"] for r in rows] == [2, 1]                  # numbers count within the period
    assert "warn" in tab.table.tree.item(tab.table.tree.get_children()[0], "tags")
    printed = []
    monkeypatch.setattr(wf_records, "output_html", lambda ctx, cfg, page, name, keep=False: printed.append(page) or "ok")
    tab.table.tree.selection_set(tab.table.tree.get_children()[0])
    tab.print_selected()
    assert pump(app, lambda: app.store.get("transactions", waiting["id"])["receipt_status"] == "complete")
    assert "</small>2</div>" in printed[0]
    tab.all_periods.set(True)
    tab.search()
    assert pump(app, lambda: len(tab.table) == 3)


def test_data_editor_receipts_print_and_cover(app, monkeypatch, tmp_path):
    from finance_app.tasks import wf_records
    from finance_app.ui import receipts
    rec = tx(app, receipt_status="waiting")
    tab = app.show_tab("data_editor")
    ed = tab.editor
    assert {"receipts", "print", "cover"} <= set(ed.btns)
    assert pump(app, lambda: len(ed.grid.tree.get_children()) == 1)
    iid = ed.grid.tree.get_children()[0]
    assert "warn" in ed.grid.tree.item(iid, "tags")
    ed.grid.tree.selection_set(iid)
    photo = tmp_path / "late receipt.png"
    photo.write_bytes(PNG)
    monkeypatch.setattr(receipts.filedialog, "askopenfilenames", lambda **k: [str(photo)])
    dlg = tab.edit_receipts()
    dlg.add()
    assert [k for k, _ in wf_records.receipt_items(app.store.get("transactions", rec["id"]))] == ["main"]
    printed = []
    monkeypatch.setattr(wf_records, "output_html", lambda ctx, cfg, page, name, keep=False: printed.append(page) or "ok")
    dlg.print_record()
    assert pump(app, lambda: app.store.get("transactions", rec["id"])["receipt_status"] == "complete")
    assert printed and printed[0].count("data:image/png;base64") == 1
    dlg.destroy()
    ed.grid.tree.selection_remove(ed.grid.tree.selection())
    tab.print_cover()                                             # nothing selected: every row shown
    assert pump(app, lambda: "Cover sheet saved" in log_text(app))
