"""Transaction numbers, receipt status, receipts added later, reprinting and cover sheets."""
import base64
import datetime as dt

import mongomock
import pytest
from bson import Binary

from finance_app.core.config import Config
from finance_app.core.runner import run_sync
from finance_app.store import Store
from finance_app.store.seed import seed_if_empty
from finance_app.tasks import wf_close, wf_cloud, wf_print, wf_records
from finance_app.tasks import working_fund as wf

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


@pytest.fixture
def cfg(tmp_path):
    c = Config(path=tmp_path / "config.json", use_keyring=False)
    c.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    c.set("working_fund.period", "007")
    c.set("printing.mode", "save")
    c.set("mission.cloud_key", "north")
    c.set("mission.president", "Pres Kone")
    c.set("mission.finance_secretary", "Elder Palmer")
    c.set("cloud.csv_batch_size", 2)
    return c


@pytest.fixture
def store(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(wf_cloud, "RECEIPT_DIR", tmp_path / "receipts")
    monkeypatch.setattr(wf_cloud, "BACKUP_CSV", tmp_path / "backup.csv")
    monkeypatch.setattr(wf_cloud, "BATCH_DIR", tmp_path / "batches")
    monkeypatch.setattr(wf_print, "OUTPUT_DIR", tmp_path / "out")
    s = Store(cfg, data_dir=tmp_path)
    seed_if_empty(s, cfg)
    yield s
    s.close()


def tx(store, **kw):
    row = {"date": "2026-11-20", "period": "007", "beneficiary": "Burger King", "amount": 5000,
           "account_code": "02", "method": "cash", "description": "Lunch"}
    row.update(kw)
    return store.insert("transactions", row)


def portal_doc(mongo, **kw):
    doc = {"mission": "north", "beneficiary": "Driver", "accountCode": "02", "description": "Lunch",
           "amount": 5000, "method": "wave", "receiptImage": Binary(PNG), "secondReceiptImage": Binary(PNG),
           "createdAt": dt.datetime(2026, 11, 20, 9), "logged": False}
    doc.update(kw)
    return mongo["workingfund"]["transactions"].insert_one(doc).inserted_id


def fields(**kw):
    f = {"beneficiary": "Driver", "description": "Lunch", "amount": "5000", "account_code": "02",
         "method": "wave", "date": dt.date(2026, 11, 20)}
    f.update(kw)
    return f


# ----------------------------------------------------------------------------- numbers
def test_numbers_count_per_period_and_are_never_reused(store):
    a, b = tx(store), tx(store)
    assert (a["number"], b["number"]) == (1, 2)
    store.delete("transactions", a["id"])                     # voided: keeps its number, nothing shifts
    assert store.get("transactions", b["id"])["number"] == 2
    assert tx(store)["number"] == 3
    assert tx(store, period="008")["number"] == 1             # a new period starts at 1
    assert tx(store, period="8")["number"] == 2               # '8' and '008' are the same period
    many = store.insert_many("transactions", [dict(beneficiary="X", date="2026-11-21", period="007", amount=1)] * 2)
    assert [r["number"] for r in many] == [4, 5]
    assert tx(store, number=40)["number"] == 40 and tx(store)["number"] == 41
    moved = store.update("transactions", b["id"], {"period": "008"})   # moved: next number in its new period
    assert moved["number"] == 3


def test_old_transactions_are_numbered_oldest_first(store):
    from finance_app.store import codec
    from finance_app.store.schema import table
    backend, t = store.backends["local"], table("transactions")
    store.list("transactions")                                   # creates the table
    for i, when in enumerate(("2026-11-03T10:00:00", "2026-11-01T10:00:00", "2026-11-02T10:00:00")):
        enc = codec.encode_row(t, {"id": f"old{i}", "date": when[:10], "period": "007", "beneficiary": "",
                                   "amount": 100, "recorded_at": when, "voided": False})
        enc["method"] = "1"                   # odd legacy values and a blank required field must not matter
        backend.insert(t, enc)
    assert wf.ensure_numbers(store) == 3
    by_id = {r["id"]: r["number"] for r in store.list("transactions")}
    assert by_id == {"old1": 1, "old2": 2, "old0": 3}
    assert wf.ensure_numbers(store) == 0
    assert tx(store)["number"] == 4
    assert wf.number_text(7) == "7" and wf.number_text(None) == "" and wf.number_text(0) == ""


# ----------------------------------------------------------------------------- the printed page
def test_record_page_has_the_number_and_more_receipts_get_their_own_page():
    page = wf_cloud.record_page(beneficiary="Burger King", method="wave", date=dt.date(2026, 11, 20),
                                account_label="400-5930 Food", description="Lunch", amount=5000, period="007",
                                record_id="abc123", number=42, source="portal", receipts=[PNG] * 3,
                                zone_pages=[PNG])
    assert "</small>42</div>" in page and "WF 007" in page and "abc123" in page
    assert page.count('class="sheet"') == 3                    # 2 receipts, then 1 more, then the zone sheet
    assert page.count("data:image/png;base64") == 4
    assert "SIGNATURE DU PRESIDENT" in page and "20/11/2026" in page


# ----------------------------------------------------------------------------- approve / save from the review queue
def test_approve_prints_and_save_waits(cfg, store, monkeypatch):
    printed = []
    monkeypatch.setattr(wf_cloud, "output_html", lambda ctx, cfg, page, name, keep=False: printed.append(page) or "ok")
    mongo = mongomock.MongoClient()
    src = wf_cloud.MongoSource(cfg, client=mongo)
    portal_doc(mongo)
    portal_doc(mongo, beneficiary="Activity")
    portal_doc(mongo, beneficiary="Temple trip")
    first, second, third = src.fetch()
    res, _ = run_sync(wf_cloud.approve, cfg, store, src, first, fields())
    rec = res["record"]
    assert rec["number"] == 1 and rec["receipt_status"] == "complete" and rec["printed_at"]
    assert "</small>1</div>" in printed[0]
    res, _ = run_sync(wf_cloud.approve, cfg, store, src, second, fields(beneficiary="Activity"), print_record=False)
    rec = store.get("transactions", res["record"]["id"])
    assert rec["receipt_status"] == "waiting" and not rec["printed_at"]
    # batch size 2: the third approval prints the cover sheet of the first two, with the two signatures
    res, _ = run_sync(wf_cloud.approve, cfg, store, src, third, fields(beneficiary="Temple trip"))
    cover = printed[-1]
    assert res["batch"] and "Cover Sheet" in cover and "class='no'>1<" in cover and "class='no'>2<" in cover
    assert "Pres Kone" in cover and "Elder Palmer" in cover


def test_print_failure_leaves_it_waiting(cfg, store, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("no printer")
    monkeypatch.setattr(wf_cloud, "output_html", broken)
    mongo = mongomock.MongoClient()
    src = wf_cloud.MongoSource(cfg, client=mongo)
    portal_doc(mongo)
    res, _ = run_sync(wf_cloud.approve, cfg, store, src, src.fetch()[0], fields())
    assert store.get("transactions", res["record"]["id"])["receipt_status"] == "waiting"


def test_backup_rows_written_before_numbers_get_them_on_the_cover(store):
    rec = tx(store)
    rows = [{"record_id": rec["id"], "number": "", "beneficiary": "Burger King", "amount": "5000"}]
    wf_cloud.fill_numbers(store, rows)
    assert rows[0]["number"] == rec["number"]


# ----------------------------------------------------------------------------- receipts that come later
def test_add_receipts_later_then_print(cfg, store, tmp_path, monkeypatch):
    printed = []
    monkeypatch.setattr(wf_records, "output_html", lambda ctx, cfg, page, name, keep=False: printed.append(page) or "ok")
    rec = tx(store, receipt_status="waiting")
    files = []
    for i, ext in enumerate((".png", ".jpg", ".png")):
        f = tmp_path / f"r{i}{ext}"
        f.write_bytes(PNG)
        files.append(f)
    for f in files:
        rec = wf_records.add_receipt(store, rec, f)
    att = wf_records.attachments(rec)
    assert att["main"] and att["second"] and len(att["extra"]) == 1
    assert [k for k, _ in wf_records.receipt_items(rec)] == ["main", "second", "extra:0"]
    bad = tmp_path / "notes.txt"
    bad.write_text("x")
    with pytest.raises(ValueError):
        wf_records.add_receipt(store, rec, bad)
    rec = wf_records.remove_receipt(store, rec, "second")
    assert [k for k, _ in wf_records.receipt_items(rec)] == ["main", "extra:0"]

    done, _ = run_sync(wf_records.print_records, cfg, store, [rec])
    assert done[0]["receipt_status"] == "complete" and done[0]["printed_at"]
    assert printed[0].count("data:image/png;base64") == 2 and f"</small>{rec['number']}</div>" in printed[0]
    wf_records.set_receipt_status(store, [rec], "waiting")
    assert store.get("transactions", rec["id"])["receipt_status"] == "waiting"


def test_request_form_rows_and_number_cell(store):
    req = wf.PaymentRequest("Sodeci", dt.date(2026, 11, 20), "cash", [wf.Line("Water", 9000, "03")], "007")
    assert wf.transaction_rows(req)[0]["receipt_status"] == "waiting"
    assert wf.transaction_rows(req, printed=True)[0]["receipt_status"] == "complete"
    big = wf.paper_cells(req, [12])["F1"]
    assert big.value == "N° 12" and big.bold and big.size >= 20
    assert wf.paper_cells(req, [12, 13])["F1"].value == "N° 12-13"
    assert "F1" not in wf.paper_cells(req)


def test_paper_form_prints_the_number_big(monkeypatch, tmp_path):
    from openpyxl import load_workbook
    from finance_app.core import office
    monkeypatch.setattr(office, "OUTPUT_DIR", tmp_path)
    req = wf.PaymentRequest("Sodeci", dt.date(2026, 11, 20), "cash", [wf.Line("Water", 9000, "03")], "007")
    path = office.fill_workbook(wf.PAPER_TEMPLATE, wf.paper_cells(req, [12]), "t")
    ws = load_workbook(path).active
    cell = ws["F1"]
    assert cell.value == "N° 12" and cell.font.b and cell.font.sz >= 20 and cell.alignment.shrink_to_fit
    assert ws.row_dimensions[1].height >= 30 and ws.column_dimensions["F"].width >= 22
    assert ws["B1"].value == "Sodeci"


# ----------------------------------------------------------------------------- cover sheets
def test_period_and_chosen_cover_sheets(cfg, store):
    tx(store, beneficiary="A", amount=1000)
    tx(store, beneficiary="B <i>", amount=-200)
    rows = wf.period_transactions(store, "007")
    page = wf_close.period_html(cfg, "007", rows)
    assert "class='no'>1<" in page and "class='no'>2<" in page and "800 XOF" in page and "B &lt;i&gt;" in page
    assert "Pres Kone" in page and "Signature" in page
    assert "Cover Sheet" in wf_close.cover_html(cfg, rows[:1])
