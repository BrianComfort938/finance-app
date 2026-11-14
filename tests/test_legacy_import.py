import csv
import datetime as dt
import json
import sqlite3

import pytest

from finance_app.core import accounts
from finance_app.core.config import Config
from finance_app.core.runner import HeadlessBridge, TaskContext
from finance_app.store import Store
from finance_app.tasks import legacy_import as li


@pytest.fixture
def store(tmp_path):
    cfg = Config(path=tmp_path / "config.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    s = Store(cfg, data_dir=tmp_path)
    yield s
    s.close()
    accounts.bind(None)


def test_map_legacy_transaction():
    r = li.map_legacy_transaction({"ID": 5, "beneficiary": "Elder Kone", "description": "Taxi", "amount": "5000",
                                   "account": "2", "method": "1", "wf_period": "7",
                                   "date": dt.datetime(2026, 3, 5, 10, 30), "notes": ""})
    assert r == {"date": "2026-03-05", "period": "007", "beneficiary": "Elder Kone", "description": "Taxi",
                 "amount": 5000, "account_code": "02", "method": "wave", "notes": None,
                 "recorded_at": "2026-03-05T10:30:00", "source": "import"}
    blank = li.map_legacy_transaction({"amount": None, "method": "0", "wf_period": None, "date": None})
    assert blank["beneficiary"] == "(unknown)" and blank["amount"] == 0 and blank["method"] == "cash"
    assert blank["period"] == "000"


def test_map_checks_and_payment_lines():
    c = li.map_checks_2025({"id": 1, "vendor": "COMPAGNIE IVOIRIENNE D'ELECTRICITE", "description": "POST PAID",
                            "amount": 120000, "check_number": "1234", "date": "2025-11-12 00:00:00", "status": 2})
    assert c["status"] == "journaled" and c["payment_type"] == "utility" and c["date"] == "2025-11-12"
    lines = [{"check_number": "77", "beneficiary": "AGENCE X", "amount": 300000, "description": "RENT", "account": "4"},
             {"check_number": "77", "beneficiary": "AGENCE X", "amount": 150000, "description": "DEPOSIT", "account": "52"},
             {"check_number": "78", "beneficiary": "SHOP", "amount": 1000, "description": "PENS", "account": "16"}]
    out = li.map_payment_checks(lines)
    assert len(out) == 2
    first = next(c for c in out if c["check_number"] == "77")
    assert first["amount"] == 450000 and first["account_code"] == "04" and len(first["lines"]) == 2
    assert first["description"] == "RENT; DEPOSIT"


def test_map_missionary_and_apartment_and_bill():
    m = li.map_missionary({"missionary_id": "123", "missionary_first_name": "Jean", "missionary_last_name": "Kone",
                           "missionary_release_date": dt.date(2027, 1, 2), "current_age": 20, "balance": "1500.0",
                           "house_id": None, "position_abbreviation": "ZLL"})
    assert m["release_date"] == "2027-01-02" and m["age"] == 20 and m["balance"] == 1500
    assert m["house_id"] is None and m["position_abbreviation"] == "ZLL"
    a = li.map_apartment({"appt_id": 178, "appt_name": "COCODY/RIVIERA", "appt_code": "178",
                          "power_meter_id": "044927342000", "water_meter_id": None, "prepaid_power_bol": 1})
    assert a["code"] == "178" and a["prepaid_power"] is True and a["house_id"] == "178"
    assert a["power_meter"] == "044927342000" and a["water_meter"] is None
    no_code = li.map_apartment({"id": 9, "appt_name": "X"})
    assert no_code["code"] == "9"
    b = li.map_utility_bill({"id": 1, "is-power": 1, "meter-id": "123", "amount": "5,000", "deadline": "12/11/25",
                             "apartment-name": "BINGERVILLE/FAYA #198"})
    assert b == {"kind": "power", "apartment": "BINGERVILLE/FAYA #198", "apartment_code": "198", "meter": "123",
                 "amount": 5000, "due_date": "12/11/25", "status": "unpaid"}


def test_map_wf_local_mission_filter():
    row = {"recorded_at": "2026-03-05T09:15:00Z", "mission": "south", "fund_period": "7", "beneficiary": "Sister A",
           "account_code": "02", "description": "food", "amount": 2500, "method": "wave", "signed": 1,
           "transaction_id": "abc", "location": '{"lat": 5.3, "lon": -4.0}'}
    m = li.map_wf_local(row, "south")
    assert m["period"] == "007" and m["cloud_id"] == "abc" and m["location"] == {"lat": 5.3, "lon": -4.0}
    assert m["signed"] is True and m["date"] == m["recorded_at"][:10]
    assert li.map_wf_local({**row, "mission": "east"}, "south") is None


def test_fund_starts_cash_counts_analyse():
    starts = li.map_fund_starts({"south:007": 7500000, "east:007": 1}, "south")
    assert starts == [{"period": "007", "start_amount": 7500000}]
    cc = li.map_cash_counts({"south:007": {"counts": {"3": 10, "14": 2}, "wave": 5000, "orange": 0,
                                           "updatedAt": "2026-03-05T10:00:00"}}, "south")
    assert cc[0]["cash_total"] == 10 * 10000 + 2 * 5 and cc[0]["total"] == 100010 + 5000
    assert li.map_analyse_row(["16-09-2026", "1358502", "7141498", "0"])["date"] == "2026-09-16"
    assert li.map_analyse_row(["17-09-2026", "8250522", "249980", "-502", "7"])["period"] == "007"
    assert li.map_analyse_row(["x"]) is None


def _make_wf_folder(folder):
    folder.mkdir()
    con = sqlite3.connect(folder / "workingfund.db")
    con.execute("""CREATE TABLE transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, recorded_at TEXT, mission TEXT,
        fund_period TEXT, beneficiary TEXT, account_code TEXT, account_name TEXT, description TEXT, amount INTEGER,
        currency TEXT, method TEXT, signed INTEGER, transaction_id TEXT, logged_at TEXT, location TEXT)""")
    con.executemany("INSERT INTO transactions (recorded_at, mission, fund_period, beneficiary, account_code, "
                    "description, amount, method, signed, transaction_id) VALUES (?,?,?,?,?,?,?,?,?,?)", [
                        ("2026-03-05T09:00:00", "south", "007", "Elder A", "02", "food", 1000, "cash", 1, "t1"),
                        ("2026-03-06T09:00:00", "east", "007", "Elder B", "02", "food", 2000, "cash", 0, "t2"),
                    ])
    con.commit()
    con.close()
    with open(folder / "transaction-backup.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["recorded_at", "mission", "fund_period", "beneficiary", "account_code",
                                          "account_name", "description", "amount", "currency", "method", "signed",
                                          "transaction_id"])
        w.writeheader()
        w.writerow({"recorded_at": "2026-03-05T09:00:00", "mission": "south", "fund_period": "007",
                    "beneficiary": "Elder A", "account_code": "02", "description": "food", "amount": 1000,
                    "method": "cash", "signed": 1, "transaction_id": "t1"})        # same as the db row
        w.writerow({"recorded_at": "2026-03-07T09:00:00", "mission": "south", "fund_period": "007",
                    "beneficiary": "Elder C", "account_code": "11", "description": "lunch", "amount": 3000,
                    "method": "orange", "signed": 0, "transaction_id": "t3"})
    (folder / "app_settings.json").write_text(json.dumps({
        "WF_START": {"south:007": 7500000}, "WF_CASH": {"south:007": {"counts": {"3": 1}, "wave": 10, "orange": 0}}}))


def test_working_fund_folder_plan_and_apply(tmp_path, store):
    folder = tmp_path / "local"
    _make_wf_folder(folder)
    sources = li.read_working_fund_folder(folder, "south")
    by_table = {s.table: s for s in sources}
    assert len(by_table["transactions"].rows) == 2 and by_table["transactions"].skipped_other_mission == 1
    assert by_table["fund_periods"].rows[0]["start_amount"] == 7500000
    plan = li.build_plan(store, sources)
    assert sum(len(p.new) for p in plan) == 4
    ctx = TaskContext(HeadlessBridge())
    res = li.apply_plan(store, plan, ctx)
    assert sum(v["added"] for v in res.values()) == 4
    tx = store.list("transactions")
    assert {t["beneficiary"] for t in tx} == {"Elder A", "Elder C"}
    assert store.count("fund_periods") == 1 and store.count("cash_counts") == 1
    # running it again adds nothing
    again = li.build_plan(store, li.read_working_fund_folder(folder, "south"))
    assert sum(len(p.new) for p in again) == 0
    assert sum(p.duplicates for p in again) == 4


def test_plan_dedupes_across_sources(store):
    row = li.map_legacy_transaction({"beneficiary": "A", "amount": 5, "wf_period": "1", "date": "2026-01-02",
                                     "description": "x", "method": "0", "account": "13"})
    plan = li.build_plan(store, [li.Source("one", "transactions", [row]), li.Source("two", "transactions", [dict(row)])])
    assert len(plan[0].new) == 1 and plan[1].duplicates == 1


def test_analyse_history_file(tmp_path, store):
    p = tmp_path / "analyse_history.csv"
    p.write_text("date,balance,expenses,difference,wf_period\n16-09-2026,1358502,7141498,0\n"
                 "17-09-2026,8250522,249980,-502,007\n", encoding="utf-8")
    sources = li.read_analyse_history(p)
    assert len(sources[0].rows) == 2
    li.apply_plan(store, li.build_plan(store, sources))
    assert [r["difference"] for r in store.list("balance_log", order_by="date", descending=False)] == [0, -502]


def test_read_mysql_uses_database(monkeypatch):
    calls = []

    class FakeDB:
        def __init__(self, cfg, which):
            self.which = which

        def query(self, sql, params=None):
            calls.append((self.which, sql))
            if "transactions_2026" in sql:
                return [{"beneficiary": "A", "amount": 1, "wf_period": "1", "date": "2026-01-01", "method": "0"}]
            if "transfer_instance_table" in sql:
                return [{"missionary_id": "9", "missionary_first_name": "J"}]
            if "SHOW TABLES" in sql:
                return [{"Tables_in_x": "transactions_2025"}, {"Tables_in_x": "transactions_2026"},
                        {"Tables_in_x": "checks"}]
            return []

    import finance_app.core.db as dbmod
    monkeypatch.setattr(dbmod, "Database", FakeDB)
    cfg = Config(use_keyring=False)
    assert li.mysql_transaction_tables(cfg) == ["transactions_2025", "transactions_2026"]
    logs = []
    out = li.read_mysql(cfg, ["transactions_2026"], {"missionaries"}, logs.append)
    assert [s.table for s in out] == ["transactions", "missionaries"]
    assert out[1].rows[0]["first_name"] == "J"
    with pytest.raises(ValueError):
        li.read_mysql(cfg, ["transactions_2026; DROP TABLE x"], set(), logs.append)
