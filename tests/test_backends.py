"""The same contract test against every storage backend, plus Store end-to-end with file primaries."""
import os

import pytest

from finance_app.core.config import Config
from finance_app.store import Store, codec
from finance_app.store.backends import BackendError, make_backend
from finance_app.store.backends.csv_folder import CSVBackend
from finance_app.store.backends.dynamodb import DynamoBackend, from_dynamo, to_dynamo
from finance_app.store.backends.excel import ExcelBackend
from finance_app.store.backends.gsheets import GoogleSheetsBackend, _col_letter
from finance_app.store.backends.mongodb import MongoBackend
from finance_app.store.backends.sql import SQLBackend
from finance_app.store.schema import TABLES, C, Table

from .fakes_cloud import FakeDynamoResource, FakeSheets

T1 = Table("things", "Things", "Test", (
    C("name", "text", required=True), C("n", "money"), C("flag", "bool"), C("when", "date"), C("meter", "text"),
    C("ratio", "float")))
T2 = Table("things", "Things", "Test", T1.columns + (C("extra", "text"),))


@pytest.fixture
def cfg(tmp_path):
    return Config(path=tmp_path / "config.json", use_keyring=False)


def _factories(tmp_path, cfg):
    import mongomock
    mclient = mongomock.MongoClient()
    sheets = FakeSheets()
    dyn = FakeDynamoResource()
    return {
        "sqlite": lambda: SQLBackend({"id": "s", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "x.db")}, cfg),
        "excel": lambda: ExcelBackend({"id": "e", "kind": "excel", "path": str(tmp_path / "x.xlsx")}, cfg),
        "csv": lambda: CSVBackend({"id": "c", "kind": "csv", "folder": str(tmp_path / "csv")}, cfg),
        "mongodb": lambda: MongoBackend({"id": "m", "kind": "mongodb", "database": "fa"}, cfg, client=mclient),
        "gsheets": lambda: GoogleSheetsBackend({"id": "g", "kind": "gsheets", "spreadsheet_id": "x" * 20}, cfg,
                                               service=sheets),
        "dynamodb": lambda: DynamoBackend({"id": "d", "kind": "dynamodb", "region": "eu", "prefix": "t_"}, cfg,
                                          resource=dyn),
    }


def enc(t, **row):
    base = {"created_at": "2026-01-01T00:00:00", "updated_at": "2026-01-01T00:00:00"}
    return codec.encode_row(t, {**base, **row})


def dec(t, rows):
    return {r["id"]: codec.decode_row(t, r) for r in rows}


@pytest.mark.parametrize("kind", ["sqlite", "excel", "csv", "mongodb", "gsheets", "dynamodb"])
def test_backend_contract(kind, tmp_path, cfg):
    make = _factories(tmp_path, cfg)[kind]
    b = make()
    b.ensure_table(T1)
    assert b.count(T1) == 0
    a = enc(T1, id="a", name="Alpha", n=1500, flag=True, when="05/03/2026", meter="044927342000", ratio=1.5)
    bb = enc(T1, id="b", name="Beta", n=0, flag=False, when=None, meter=None, ratio=None)
    b.insert(T1, a)
    b.insert(T1, bb)
    rows = dec(T1, b.all_rows(T1))
    assert set(rows) == {"a", "b"}
    assert rows["a"]["n"] == 1500 and rows["a"]["flag"] is True and rows["a"]["when"] == "2026-03-05"
    assert rows["a"]["meter"] == "044927342000"            # leading zero kept
    assert rows["a"]["ratio"] == 1.5
    assert rows["b"]["flag"] is False and rows["b"]["n"] == 0
    assert [r["id"] for r in b.find(T1, {"name": "Alpha"})] == ["a"]
    assert [r["id"] for r in b.find(T1, {"n": 1500})] == ["a"]
    assert b.get(T1, "a")["id"] == "a" and b.get(T1, "zzz") is None

    b.update(T1, "a", {"n": 2000, "name": "A2"})
    assert codec.decode_row(T1, b.get(T1, "a"))["n"] == 2000
    b.delete(T1, "b")
    assert b.count(T1) == 1

    a2 = enc(T1, id="a", name="Alpha again", n=1, flag=False)
    c = enc(T1, id="c", name="Gamma", n=3)
    b.upsert_many(T1, [a2, c])
    rows = dec(T1, b.all_rows(T1))
    assert set(rows) == {"a", "c"} and rows["a"]["name"] == "Alpha again" and rows["a"]["flag"] is False

    b.replace_all(T1, [enc(T1, id="d", name="Delta")])
    assert [r["id"] for r in b.all_rows(T1)] == ["d"]
    b.delete_all(T1)
    assert b.count(T1) == 0

    # a later app version adds a column: existing rows keep working
    b.insert(T1, enc(T1, id="old", name="Old row"))
    b.close()
    b = make()
    b.ensure_table(T2)
    b.insert(T2, enc(T2, id="new", name="New row", extra="x"))
    rows = dec(T2, b.all_rows(T2))
    assert rows["old"]["extra"] in (None, "") and rows["new"]["extra"] == "x"
    b.close()


def test_make_backend_registry(cfg, tmp_path):
    b = make_backend({"id": "x", "kind": "csv", "folder": str(tmp_path / "f")}, cfg)
    assert isinstance(b, CSVBackend) and "Ready" in b.test()
    b = make_backend({"id": "y", "kind": "excel", "path": str(tmp_path / "book")}, cfg)
    assert b.path.suffix == ".xlsx"
    with pytest.raises(BackendError):
        make_backend({"id": "z", "kind": "nope"}, cfg)


def test_excel_keeps_user_sheets_and_reports_lock(tmp_path, cfg, monkeypatch):
    from openpyxl import Workbook, load_workbook
    path = tmp_path / "book.xlsx"
    wb = Workbook()
    wb.active.title = "My notes"
    wb.active["A1"] = "keep me"
    wb.save(path)
    b = ExcelBackend({"id": "e", "path": str(path)}, cfg)
    b.ensure_table(T1)
    b.insert(T1, enc(T1, id="a", name="A"))
    wb = load_workbook(path)
    assert wb["My notes"]["A1"].value == "keep me" and "things" in wb.sheetnames

    import finance_app.store.backends.excel as excel_mod

    def locked(*a, **k):
        raise PermissionError("in use")
    monkeypatch.setattr(excel_mod.os, "replace", locked)
    with pytest.raises(BackendError, match="Close book.xlsx in Excel"):
        b.insert(T1, enc(T1, id="b", name="B"))


def test_excel_picks_up_edits_made_in_excel(tmp_path, cfg):
    from openpyxl import load_workbook
    path = tmp_path / "book.xlsx"
    b = ExcelBackend({"id": "e", "path": str(path)}, cfg)
    b.ensure_table(T1)
    b.insert(T1, enc(T1, id="a", name="A"))
    wb = load_workbook(path)
    ws = wb["things"]
    col = [c.value for c in ws[1]].index("name") + 1
    ws.cell(2, col).value = "Edited in Excel"
    wb.save(path)
    os.utime(path, (os.path.getatime(path), os.path.getmtime(path) + 5))
    assert b.get(T1, "a")["name"] == "Edited in Excel"


def test_mongo_needs_uri(cfg):
    b = MongoBackend({"id": "m", "kind": "mongodb"}, cfg)
    with pytest.raises(BackendError, match="connection string"):
        b.test()


def test_dynamo_value_conversion():
    from decimal import Decimal
    assert to_dynamo(1.5) == Decimal("1.5") and to_dynamo(True) == 1
    assert from_dynamo(Decimal("12")) == 12 and isinstance(from_dynamo(Decimal("12")), int)
    assert from_dynamo(Decimal("1.25")) == 1.25


def test_dynamo_creates_missing_table(cfg):
    res = FakeDynamoResource()
    b = DynamoBackend({"id": "d", "region": "eu", "prefix": "fa_"}, cfg, resource=res)
    b.ensure_table(T1)
    assert "fa_things" in res.tables
    assert "Connected" in b.test()


def test_col_letter():
    assert [_col_letter(n) for n in (1, 26, 27, 52, 53)] == ["A", "Z", "AA", "AZ", "BA"]


def test_gsheets_update_writes_single_row(cfg):
    fake = FakeSheets()
    b = GoogleSheetsBackend({"id": "g", "spreadsheet_id": "x" * 20}, cfg, service=fake)
    b.ensure_table(T1)
    for i in range(3):
        b.insert(T1, enc(T1, id=f"r{i}", name=f"N{i}"))
    b.update(T1, "r1", {"name": "changed"})
    header = fake.tabs["things"][0]
    assert fake.tabs["things"][2][header.index("name")] == "changed"
    assert len(fake.tabs["things"]) == 4


# ----------------------------------------------------------------------------- Store end-to-end
def _store_cfg(tmp_path, primary_spec, mirror_spec):
    c = Config(path=tmp_path / "config.json", use_keyring=False)
    c.set("storage", {"primary": primary_spec["id"], "backends": [primary_spec, mirror_spec]})
    c.set("backup.folder", str(tmp_path / "backups"))
    return c


@pytest.mark.parametrize("primary", [
    {"id": "book", "kind": "excel", "path": "BOOK", "enabled": True},
    {"id": "files", "kind": "csv", "folder": "FOLDER", "enabled": True},
])
def test_store_with_file_primary_and_sqlite_mirror(primary, tmp_path):
    primary = dict(primary)
    if "path" in primary:
        primary["path"] = str(tmp_path / "records.xlsx")
    else:
        primary["folder"] = str(tmp_path / "csv")
    mirror = {"id": "db", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "m.db"), "enabled": True}
    cfg = _store_cfg(tmp_path, primary, mirror)
    store = Store(cfg, data_dir=tmp_path)
    try:
        assert store.primary_id == primary["id"]
        row = store.insert("transactions", {"date": "2026-03-05", "period": "007", "beneficiary": "Elder A",
                                            "amount": 5000, "account_code": "02", "method": "wave"})
        store.update("transactions", row["id"], {"amount": 7500})
        apt = store.insert("apartments", {"code": "178", "name": "COCODY", "power_meter": "044927342000"})
        assert store.get("apartments", apt["id"])["power_meter"] == "044927342000"
        assert store.list("transactions")[0]["amount"] == 7500
        mrows = store.backends["db"].all_rows(TABLES["transactions"])
        assert len(mrows) == 1 and mrows[0]["amount"] == 7500
        store.delete("transactions", row["id"])
        assert store.list("transactions") == []
        store.undo()
        assert len(store.list("transactions")) == 1
        dest = store.backup("test")
        assert dest is not None and any((dest / primary["id"]).iterdir())
    finally:
        store.close()


def test_locked_excel_mirror_is_queued_then_synced(tmp_path, monkeypatch):
    primary = {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "p.db"), "enabled": True}
    mirror = {"id": "book", "kind": "excel", "path": str(tmp_path / "copy.xlsx"), "enabled": True}
    store = Store(_store_cfg(tmp_path, primary, mirror), data_dir=tmp_path)
    try:
        import finance_app.store.backends.excel as excel_mod
        real = excel_mod.os.replace

        def locked(*a, **k):
            raise PermissionError("in use")
        monkeypatch.setattr(excel_mod.os, "replace", locked)
        store.insert("vendors", {"name": "SODECI"})
        pending = store.queue.pending("book")
        assert pending and "Close copy.xlsx in Excel" in pending[0]["error"]
        monkeypatch.setattr(excel_mod.os, "replace", real)
        done, left = store.retry_queue()
        assert left == 0
        assert [r["name"] for r in store.backends["book"].all_rows(TABLES["vendors"])] == ["SODECI"]
    finally:
        store.close()
