import datetime as dt

import pytest
from openpyxl import Workbook

from finance_app.core.config import Config
from finance_app.core.runner import HeadlessBridge, TaskContext
from finance_app.store import Store
from finance_app.tasks import transfer as t


def _ctx():
    return TaskContext(HeadlessBridge())


# ----------------------------------------------------------------------------- parsing
def test_parse_date():
    assert t.parse_date("11 Mar 2026") == "2026-03-11"
    assert t.parse_date("2026-03-11") == "2026-03-11"
    assert t.parse_date(dt.datetime(2026, 3, 11, 0, 0)) == "2026-03-11"
    assert t.parse_date(dt.date(2026, 3, 11)) == "2026-03-11"
    assert t.parse_date("") is None
    assert t.parse_date(None) is None
    assert t.parse_date(float("nan")) is None
    assert t.parse_date("not a date") is None


def test_parse_int_and_balance_and_id():
    assert t.parse_int("17") == 17 and t.parse_int("17.0") == 17 and t.parse_int(17.0) == 17
    assert t.parse_int("") is None and t.parse_int("x") is None and t.parse_int(None) is None
    assert t.parse_balance("1,234.5") == 1234.5
    assert t.parse_balance("(500)") == -500
    assert t.parse_balance(0) == 0.0
    assert t.parse_balance("") is None and t.parse_balance("abc") is None
    assert t.parse_id(12345.0) == "12345" and t.parse_id(" 99 ") == "99" and t.parse_id(None) is None


def test_house_part_empty_and_short():
    assert t.house_part(None) is None
    assert t.house_part("") is None
    assert t.house_part("short") is None            # legacy would have stored ''
    assert t.house_part("123456789ABCDEF") == "ABC"


def _row(**over):
    row = {h: None for h, _c, _k, _s in t.ROSTER_COLUMNS}
    row.update({"ID": 4242.0, "First Name": " Jean ", "Last Name": "Kone", "Status": "In-Field", "Type": "Elder",
                "Age": "20.0", "Arrival Date": "11 Mar 2026", "Release Date": dt.datetime(2027, 1, 5),
                "Area": "Cocody", "House ID": "XXXXXXXXX042YY", "Phone": 701234567})
    row.update(over)
    return row


def test_roster_tuple_has_30_values_in_order():
    tup = t.roster_row_to_tuple(_row())
    assert len(tup) == 30 == len(t.ROSTER_COLUMNS)
    cols = [c for _h, c, _k, _s in t.ROSTER_COLUMNS]
    d = dict(zip(cols, tup))
    assert d["missionary_id"] == "4242"
    assert d["missionary_first_name"] == "Jean"
    assert d["current_age"] == 20
    assert d["missionary_arrival_date"] == "2026-03-11"
    assert d["missionary_release_date"] == "2027-01-05"
    assert d["teaching_area_name"] == "Cocody"          # 'Area' -> teaching_area_name
    assert d["house_id"] == "042"
    assert d["teaching_area_phone"] == "701234567"
    assert d["email"] is None


def test_roster_tuple_empty_house_id():
    assert dict(zip([c for _h, c, _k, _s in t.ROSTER_COLUMNS], t.roster_row_to_tuple(_row(**{"House ID": None}))))["house_id"] is None
    assert dict(zip([c for _h, c, _k, _s in t.ROSTER_COLUMNS], t.roster_row_to_tuple(_row(**{"House ID": ""}))))["house_id"] is None


def test_roster_record_uses_the_store_columns():
    from finance_app.store.schema import TABLES
    rec = t.roster_row_to_record(_row())
    assert set(rec) <= set(TABLES["missionaries"].column_names) and len(rec) == 30
    assert rec["missionary_id"] == "4242" and rec["first_name"] == "Jean" and rec["area"] == "Cocody"
    assert rec["release_date"] == "2027-01-05" and rec["house_id"] == "042" and rec["age"] == 20


# ----------------------------------------------------------------------------- workbooks
def _xlsx(path, rows):
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    wb.save(path)
    return path


def test_read_balances_finds_header_row(tmp_path):
    rows = [["Report", None], ["Run date", "x"], [], [], [], [], [], [],
            ["Missionary ID", "Name", "Balance"],
            [1001, "A", 56000], ["1002", "B", "1,500.50"], [None, "no id", 5], [1003, "C", None], [1004.0, "D", 0]]
    got = t.read_balances(_xlsx(tmp_path / "b.xlsx", rows))
    assert got == [("1001", 56000.0), ("1002", 1500.5), ("1004", 0.0)]


def test_read_balances_wrong_file(tmp_path):
    with pytest.raises(ValueError):
        t.read_balances(_xlsx(tmp_path / "x.xlsx", [["a", "b"], [1, 2]]))
    with pytest.raises(ValueError):
        t.read_balances(_xlsx(tmp_path / "y.xlsx", [["Missionary ID", "Name"], [1, 2]]))


def test_read_roster(tmp_path):
    headers = [h for h, _c, _k, _s in t.ROSTER_COLUMNS]
    data = [headers, [("4242" if h == "ID" else "x") for h in headers], [None] * len(headers)]
    got = t.read_roster(_xlsx(tmp_path / "r.xlsx", data))
    assert len(got) == 1 and got[0]["ID"] == "4242"       # blank row dropped


def test_read_roster_missing_columns(tmp_path):
    with pytest.raises(ValueError, match="First Name"):
        t.read_roster(_xlsx(tmp_path / "r.xlsx", [["ID", "Status", "Last Name"], [1, "x", "y"]]))


# ----------------------------------------------------------------------------- record store
@pytest.fixture
def store(tmp_path):
    cfg = Config(path=tmp_path / "c.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    s = Store(cfg, data_dir=tmp_path)
    yield s
    s.close()


def test_replace_roster_keeps_balances_and_record_ids(store):
    t.replace_roster(store, [_row()])
    first = store.find_one("missionaries", missionary_id="4242")
    store.update("missionaries", first["id"], {"balance": 1500})
    n = t.replace_roster(store, [_row(), _row(ID=7, **{"First Name": "Awa"})])
    assert n == 2 and store.count("missionaries") == 2
    again = store.find_one("missionaries", missionary_id="4242")
    assert again["id"] == first["id"] and again["balance"] == 1500         # same record, balance kept
    assert store.find_one("missionaries", missionary_id="7")["balance"] is None
    t.replace_roster(store, [_row()], keep_balances=False)
    assert store.find_one("missionaries", missionary_id="4242")["balance"] is None
    assert store.count("missionaries") == 1                                 # people who left are gone


def test_columns_the_new_roster_dropped_keep_their_saved_values(store):
    t.replace_roster(store, [_row(**{"CIE Identifier": "CIE-1", "SODECI Identifier": "SOD-1"})])
    newer = _row(Zone="ABOBO")
    del newer["CIE Identifier"], newer["SODECI Identifier"]          # IMOS no longer exports these
    assert t.missing_columns([newer]) == ["CIE Identifier", "SODECI Identifier"]
    t.replace_roster(store, [newer, dict(newer, ID=9)])
    kept = store.find_one("missionaries", missionary_id="4242")
    assert (kept["cie_identifier"], kept["sodeci_identifier"], kept["zone"]) == ("CIE-1", "SOD-1", "ABOBO")
    assert store.find_one("missionaries", missionary_id="9")["cie_identifier"] is None
    t.replace_roster(store, [_row()])                                  # an export that has them: replaced
    assert store.find_one("missionaries", missionary_id="4242")["cie_identifier"] is None


def test_replace_roster_refuses_empty(store):
    t.replace_roster(store, [_row()])
    with pytest.raises(ValueError):
        t.replace_roster(store, [])
    assert store.count("missionaries") == 1                                 # nothing was emptied


def test_update_balances_reports_unmatched(store):
    t.replace_roster(store, [_row(ID=1), _row(ID=2)])
    updated, unmatched = t.update_balances(store, [("1", 10.4), ("2", 20.0), ("9", 5.0)])
    assert (updated, unmatched) == (2, 1)
    assert {r["missionary_id"]: r["balance"] for r in store.list("missionaries")} == {"1": 10, "2": 20}


def test_summary(store):
    t.replace_roster(store, [_row(ID=1, Zone="COCODY"), _row(ID=2, Zone="ABOISSO", Status="MTC")])
    s = t.db_summary(store)
    assert s["total"] == 2 and {r["k"]: r["n"] for r in s["status"]} == {"In-Field": 1, "MTC": 1}
    assert [r["zone"] for r in s["rows"]] == ["ABOISSO", "COCODY"]


def test_import_files_from_disk(store, tmp_path):
    headers = [h for h, _c, _k, _s in t.ROSTER_COLUMNS]
    roster = _xlsx(tmp_path / "r.xlsx", [headers, [("4242" if h == "ID" else ("Kone" if h == "Last Name" else "x"))
                                                   for h in headers]])
    bal = _xlsx(tmp_path / "b.xlsx", [["Missionary ID", "Balance"], [4242, 1200], [9, 5]])
    res = t.import_files(_ctx(), None, roster, bal, store=store)
    assert res == {"roster": 1, "balances": 1, "unmatched": 1}
    assert store.find_one("missionaries", missionary_id="4242")["balance"] == 1200


def test_import_files_requires_a_file():
    with pytest.raises(ValueError):
        t.import_files(_ctx(), object(), None, None)
