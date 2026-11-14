"""Review queue: MongoDB (portal) + AWS sources, approve / reject / undo, duplicates, zone sheets, printing."""
import base64
import csv
import datetime as dt
from decimal import Decimal

import mongomock
import pytest
from bson import Binary

from finance_app.core import accounts
from finance_app.core.config import Config
from finance_app.core.runner import HeadlessBridge, TaskContext
from finance_app.store import Store
from finance_app.store.seed import seed_if_empty
from finance_app.tasks import wf_cloud, wf_print

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


@pytest.fixture
def cfg(tmp_path):
    c = Config(path=tmp_path / "config.json", use_keyring=False)
    c.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    c.set("working_fund.period", "007")
    c.set("printing.mode", "save")
    c.set("mission.cloud_key", "south")
    c.set("cloud.csv_batch_size", 3)
    return c


@pytest.fixture
def store(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(wf_cloud, "RECEIPT_DIR", tmp_path / "receipts")
    monkeypatch.setattr(wf_cloud, "BACKUP_CSV", tmp_path / "backup.csv")
    monkeypatch.setattr(wf_cloud, "BATCH_DIR", tmp_path / "batches")
    monkeypatch.setattr(wf_print, "OUTPUT_DIR", tmp_path / "out")
    s = Store(cfg, data_dir=tmp_path)
    seed_if_empty(s, cfg)
    accounts.bind_store(s)
    yield s
    s.close()
    accounts.bind(None)


@pytest.fixture
def mongo():
    return mongomock.MongoClient()


@pytest.fixture
def ctx():
    return TaskContext(HeadlessBridge())


def add_doc(mongo, **kw):
    doc = {"mission": "south", "beneficiary": "Elder Smith", "accountCode": "00",
           "accountName": "400-5102 Travel - Baggage, Visa Other (Support)", "description": "Taxi",
           "amount": 5000, "currency": "XOF", "method": "wave", "receiptImage": Binary(PNG),
           "secondReceiptImage": "data:image/png;base64," + base64.b64encode(PNG).decode(),
           "signature": {"w": 100, "h": 40, "s": [[1, 1, 50, 20, 99, 39]]},
           "location": {"lat": 5.35, "lon": -4.0, "accuracy": 12},
           "clientCreatedAt": "2026-03-05T10:20:00Z", "createdAt": dt.datetime(2026, 3, 5, 10, 21), "logged": False}
    doc.update(kw)
    return str(mongo["workingfund"]["transactions"].insert_one(doc).inserted_id)


# ----------------------------------------------------------------------------- conversions
def test_from_mongo_converts_binary_dataurl_and_dates(mongo, cfg):
    add_doc(mongo)
    tx = wf_cloud.MongoSource(cfg, client=mongo).fetch()[0]
    assert tx.source == "portal" and tx.amount == 5000 and tx.method == "wave"
    assert tx.receipt_main == PNG and tx.receipt_second == PNG
    assert tx.recorded_at.startswith("2026-03-05") and "T" in tx.recorded_at and not tx.recorded_at.endswith("Z")
    assert tx.signature["w"] == 100 and tx.location["lat"] == 5.35


def test_mongo_source_filters_mission_and_logged(mongo, cfg):
    add_doc(mongo)
    add_doc(mongo, mission="east")
    add_doc(mongo, logged=True)
    src = wf_cloud.MongoSource(cfg, client=mongo)
    items = src.fetch()
    assert len(items) == 1
    src.mark(items[0], "approved", "me")
    doc = mongo["workingfund"]["transactions"].find_one({"beneficiary": "Elder Smith", "mission": "south",
                                                        "status": "approved"})
    assert doc["logged"] is True and doc["loggedBy"] == "me"
    assert src.fetch() == []
    src.unmark(items[0])
    assert len(src.fetch()) == 1


def test_mongo_source_needs_mission_key(mongo, cfg):
    cfg.set("mission.cloud_key", "")
    with pytest.raises(RuntimeError, match="cloud key"):
        wf_cloud.MongoSource(cfg, client=mongo).fetch()


def test_purge_logged(mongo, cfg):
    old = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=40)
    add_doc(mongo, logged=True, loggedAt=old)
    add_doc(mongo, logged=True, loggedAt=dt.datetime.now(dt.timezone.utc))
    src = wf_cloud.MongoSource(cfg, client=mongo)
    assert src.count_logged_older_than(30) == 1
    assert src.purge_logged(30) == 1
    assert mongo["workingfund"]["transactions"].count_documents({}) == 1


def test_fetch_pending_reports_problems(ctx):
    class Bad:
        label = "Broken"
        def fetch(self):
            raise RuntimeError("offline")

    class Good:
        label = "Good"
        def fetch(self):
            return [wf_cloud.PendingTx(id="1", source="portal", amount=5, recorded_at="2026-01-02")]

    items, problems = wf_cloud.fetch_pending(ctx, [Bad(), Good()])
    assert len(items) == 1 and problems == ["Broken: offline"]
    assert len(wf_cloud.last_pending()) == 1


# ----------------------------------------------------------------------------- validation / shortcuts
def test_validate_fields():
    base = {"beneficiary": " Elder  Smith ", "description": "Taxi", "amount": "-1,500", "account_code": "0",
            "method": "WAVE", "wave_account": "Office", "date": "05/03/2026"}
    c = wf_cloud.validate_fields(base)
    assert c["amount"] == -1500 and c["account_code"] == "00" and c["method"] == "wave"
    assert c["beneficiary"] == "Elder Smith" and c["date"] == dt.date(2026, 3, 5) and c["wave_account"] == "Office"
    for bad in ({"amount": "0"}, {"account_code": ""}, {"method": ""}, {"description": ""}, {"beneficiary": ""}):
        with pytest.raises(ValueError):
            wf_cloud.validate_fields({**base, **bad})


def test_shortcuts():
    f = {"beneficiary": "A", "description": "z"}
    assert wf_cloud.detect_shortcut("Z") == "z" and wf_cloud.detect_shortcut("prepaid meter") == "p"
    z = wf_cloud.apply_shortcut(f, "z", zone_name="Cocody", travel=False)
    assert z["description"] == "Cocody zone fund health refill" and z["account_code"] == "51"
    s = wf_cloud.apply_shortcut(f, "s", beneficiary="Elder B")
    assert s["beneficiary"] == "Elder B" and s["method"] == "wave"       # legacy bug: whole dict was replaced
    with pytest.raises(ValueError):
        wf_cloud.apply_shortcut(f, "z", zone_name="")


# ----------------------------------------------------------------------------- approve / reject / undo
def fields(**kw):
    f = {"beneficiary": "Elder Smith", "description": "Taxi", "amount": "5000", "account_code": "00",
         "method": "wave", "wave_account": "Office", "date": dt.date(2026, 3, 5)}
    f.update(kw)
    return f


def test_approve_records_saves_prints_and_marks(mongo, cfg, store, ctx, tmp_path):
    add_doc(mongo)
    src = wf_cloud.MongoSource(cfg, client=mongo)
    tx = src.fetch()[0]
    res = wf_cloud.approve(ctx, cfg, store, src, tx, fields(), print_record=True, user="me")
    rec = res["record"]
    assert rec["period"] == "007" and rec["source"] == "portal" and rec["cloud_id"] == tx.id
    assert rec["amount"] == 5000 and rec["signed"] is True and rec["location"]["lat"] == 5.35
    assert set(rec["receipts"]) == {"main", "second", "signature"}
    assert all((tmp_path / "receipts" / f).exists() for f in rec["receipts"].values())
    assert res["marked"] and src.fetch() == []
    assert res["printed"].startswith("saved") and list((tmp_path / "out").glob("*record*.html"))
    with open(tmp_path / "backup.csv", encoding="utf-8") as f:
        assert list(csv.DictReader(f))[0]["record_id"] == rec["id"]
    # the same cloud item can never be recorded twice
    with pytest.raises(ValueError, match="already recorded"):
        wf_cloud.approve(ctx, cfg, store, src, tx, fields(), print_record=False)


def test_undo_approve_voids_and_requeues(mongo, cfg, store, ctx):
    add_doc(mongo)
    src = wf_cloud.MongoSource(cfg, client=mongo)
    tx = src.fetch()[0]
    rec = wf_cloud.approve(ctx, cfg, store, src, tx, fields(), print_record=False)["record"]
    wf_cloud.undo(ctx, store, src, tx, "approved", rec["id"])
    assert store.list("transactions") == [] and store.get("transactions", rec["id"])["voided"] is True
    assert len(src.fetch()) == 1
    rec2 = wf_cloud.approve(ctx, cfg, store, src, tx, fields(amount="4000"), print_record=False)["record"]
    assert rec2["amount"] == 4000                     # re-approval allowed after the void


def test_reject_and_undo(mongo, cfg, ctx):
    add_doc(mongo)
    src = wf_cloud.MongoSource(cfg, client=mongo)
    tx = src.fetch()[0]
    wf_cloud.reject(ctx, src, tx, "me")
    assert src.fetch() == []
    wf_cloud.undo(ctx, None, src, tx, "rejected")
    assert len(src.fetch()) == 1


def test_mark_failure_keeps_record(cfg, store, ctx):
    class Src:
        label = "Phone portal"
        def mark(self, *a, **k):
            raise RuntimeError("network down")

    tx = wf_cloud.PendingTx(id="abc", source="portal", amount=100, beneficiary="A")
    res = wf_cloud.approve(ctx, cfg, store, Src(), tx, fields(amount="100"), print_record=False)
    assert not res["marked"] and len(store.list("transactions")) == 1


def test_batch_rollover_prints_list(mongo, cfg, store, ctx, tmp_path):
    src = wf_cloud.MongoSource(cfg, client=mongo)
    for i in range(4):
        add_doc(mongo, beneficiary=f"Elder {i}", amount=1000 + i)
    batches = []
    for tx in src.fetch():
        res = wf_cloud.approve(ctx, cfg, store, src, tx, fields(beneficiary=tx.beneficiary, amount=str(tx.amount)),
                               print_record=False)
        batches.append(res["batch"])
    assert [b for b in batches if b] and len(list((tmp_path / "batches").glob("batch-*.csv"))) == 1
    with open(tmp_path / "backup.csv", encoding="utf-8") as f:
        assert len(list(csv.DictReader(f))) == 1     # 4 approvals, batch of 3 moved out
    assert list((tmp_path / "out").glob("*batch*.html"))


# ----------------------------------------------------------------------------- duplicates / html / zones
def test_find_similar(store):
    store.insert("transactions", {"date": "2026-03-01", "period": "007", "beneficiary": "Elder John Smith",
                                  "amount": 5000, "account_code": "00", "cloud_id": "x1"})
    store.insert("transactions", {"date": "2026-03-01", "period": "007", "beneficiary": "Soeur Kone",
                                  "amount": 7000, "account_code": "00"})
    hits = wf_cloud.find_similar(store, "Elder Smith", 5000)
    assert hits[0]["match"] == "both" and len(hits) == 1
    assert wf_cloud.find_similar(store, "Smith", 1, exclude_cloud_id="x1") == []
    assert wf_cloud.find_similar(store, "Nobody", 7000)[0]["match"] == "amount"


def test_record_html(store):
    tx = wf_cloud.PendingTx(id="id1", source="portal", receipt_main=PNG, signature={"w": 10, "h": 5, "s": [[0, 0, 9, 4]]})
    clean = wf_cloud.validate_fields(fields(beneficiary="Elder <Smith>", amount="-2500"))
    page = wf_cloud.record_html(tx, clean, period="007", record_id="rec9", exclude={"signature"},
                                zone_pages=[PNG])
    assert "Elder &lt;Smith&gt;" in page and "-2,500 XOF" in page and "WAVE" in page
    assert "2026-03-05" in page and "05/03/2026" in page and "rec9" in page
    assert "400-5102 Travel In-field" in page and "<svg" not in page        # signature excluded
    assert page.count("data:image/png;base64") == 2                          # receipt + zone page


def test_zone_gid_resolution(store, monkeypatch):
    monkeypatch.setattr(wf_cloud, "_resolve_tab_gid", lambda *a: None)
    sheet = "1Jp4RffstqgIxuAb4CbBN0ikxA3nQO6tGv_p8J1bfrF4"
    assert wf_cloud.resolve_gid(sheet, "transport") == 0
    assert wf_cloud.resolve_gid(sheet, "sante", store) == 658531995                 # from the zones table
    row = store.find_one("zones", sheet_id=sheet)
    store.update("zones", row["id"], {"sante_gid": "123"})
    assert wf_cloud.resolve_gid(sheet, "sante", store) == 123                      # the table wins
    assert wf_cloud.resolve_gid("unknownsheetid0000000000", "sante") is None
    assert wf_cloud.fetch_zone_pdf("bad id", "transport") == b""


def test_pdf_to_pngs():
    import fitz
    doc = fitz.open()
    doc.new_page()
    pdf = doc.tobytes()
    pages = wf_cloud.pdf_to_pngs(pdf, zoom=0.5)
    assert len(pages) == 1 and pages[0][:4] == b"\x89PNG"
    assert wf_cloud.pdf_to_pngs(b"not a pdf") == []


# ----------------------------------------------------------------------------- AWS source
class FakeTable:
    def __init__(self, items):
        self.items = {i["id"]: i for i in items}

    def scan(self, **kw):
        return {"Items": list(self.items.values())}

    def delete_item(self, Key):
        self.items.pop(Key["id"])

    def put_item(self, Item):
        self.items[Item["id"]] = Item


class FakeS3:
    def __init__(self):
        self.objects = {"r1.jpg": PNG}
        self.deleted, self.uploaded = [], []

    def download_file(self, bucket, key, dest):
        with open(dest, "wb") as f:
            f.write(self.objects[key])

    def delete_object(self, Bucket, Key):
        self.deleted.append(Key)

    def upload_file(self, path, bucket, key):
        self.uploaded.append(key)


def test_aws_source_flow(cfg, store, ctx, tmp_path):
    table = FakeTable([{"id": "a1", "name": "Elder Z", "reason": "z", "amount": Decimal("7500"),
                        "working_fund": "006", "date": "2026-03-04", "receipt_file": "r1.jpg"}])
    s3 = FakeS3()
    src = wf_cloud.AWSSource(cfg, table=table, s3=s3)
    tx = src.fetch()[0]
    assert tx.source == "aws" and tx.amount == 7500 and tx.receipt_main == PNG and tx.period_hint == "006"
    assert (tmp_path / "receipts" / "r1.jpg").exists()
    res = wf_cloud.approve(ctx, cfg, store, src, tx, fields(beneficiary="Elder Z", amount="7500", method="cash"),
                           print_record=False)
    assert res["record"]["receipts"]["main"] == "r1.jpg" and table.items == {} and s3.deleted == ["r1.jpg"]
    assert (tmp_path / "receipts" / "r1.jpg").exists()                    # the local copy is kept
    wf_cloud.undo(ctx, store, src, tx, "approved", res["record"]["id"])
    assert "a1" in table.items and s3.uploaded == ["r1.jpg"]


def test_make_sources(cfg):
    cfg.set("cloud.use_mongodb", True)
    cfg.set("cloud.use_aws", True)
    assert [s.name for s in wf_cloud.make_sources(cfg)] == ["portal", "aws"]
    cfg.set("cloud.use_mongodb", False)
    cfg.set("cloud.use_aws", False)
    assert wf_cloud.make_sources(cfg) == []


def test_map_html_and_signature_svg():
    page = wf_print.map_html([{"lat": 5.3, "lon": -4.0, "label": "<x>"}, {"lat": None, "lon": 1}])
    assert "leaflet" in page and "5.3" in page and "\\u003cx>" in page
    assert wf_print.signature_svg({"w": 10, "h": 5, "s": [[0, 0, 5, 5]]}).startswith("<svg")
    assert wf_print.signature_svg(None) == ""
