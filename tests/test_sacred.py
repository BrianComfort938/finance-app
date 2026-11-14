import datetime as dt
import threading
import time

import pytest
from openpyxl import Workbook

from finance_app.tasks import sacred as s

TODAY = dt.date(2026, 11, 14)
CUT = TODAY + dt.timedelta(weeks=4)          # 2026-12-12
KW = dict(base=56000, sister=62000, departing=28000, departing_weeks=4, today=TODAY)


def m(i, last, typ, status, release, balance, first="A"):
    return {"id": i, "first_name": first, "last_name": last, "type": typ, "status": status,
            "release_date": release, "balance": balance}


ROWS = [
    m(1, "Elder-stay", "Elder", "In-Field", dt.date(2027, 6, 1), 6000),
    m(2, "Elder-leave", "Elder", "In-Field", CUT, 3000),                       # on the cut-off -> departing
    m(3, "Sister-stay", "Sister", "In-Field", dt.date(2027, 6, 1), 2000),
    m(4, "Sister-leave", "Sister", "In-Field", dt.date(2026, 12, 1), 0),
    m(5, "Mtc", "Elder", "MTC", dt.date(2027, 9, 1), None),
    m(6, "Couple", "Couple", "In-Field", dt.date(2027, 6, 1), 100),
    m(7, "Home", "Elder", "Released", dt.date(2027, 6, 1), 0),
    m(8, "NoDate", "Elder", "In-Field", None, 0),
    m(9, "Elder-stay2", "Elder", "in-field", dt.date(2027, 6, 1), "1500.4"),   # case + string balance
]


def by_id(items):
    return {i["id"]: i for i in items}


def test_normal_distribution():
    items, skipped = s.calculate_allotments(ROWS, final=False, **KW)
    got = by_id(items)
    assert set(got) == {1, 3, 5, 6, 9}               # released/leaving/no-date excluded; MTC + couples included
    assert got[1]["amount"] == 50000 and got[3]["amount"] == 54000
    assert got[5]["amount"] == 56000                  # MTC, no balance
    assert got[9]["amount"] == round(56000 - 1500.4)
    assert all(i["note"] == s.NOTE_NORMAL for i in items)
    assert skipped == ["NoDate, A: no release date"]


def test_final_transfer_distribution():
    items, skipped = s.calculate_allotments(ROWS, final=True, **KW)
    got = by_id(items)
    assert set(got) == {1, 2, 3, 4, 9}                # MTC excluded, couple skipped with a message
    assert got[3]["amount"] == 62000 - 2000 and got[3]["category"] == "Sister"
    assert got[3]["note"] == s.NOTE_SISTER
    assert got[4]["amount"] == 28000 and got[4]["category"] == "Departing"   # departing sister
    assert got[2]["amount"] == 25000 and got[2]["note"] == s.NOTE_DEPARTING
    assert got[1]["amount"] == 50000 and got[1]["note"] == s.NOTE_ELDER
    # order = sisters, departing, elders (legacy query order)
    assert [i["category"] for i in items] == ["Sister", "Departing", "Departing", "Elder", "Elder"]
    assert any("Couple" in x for x in skipped) and any("NoDate" in x for x in skipped)


def test_release_date_as_text_and_configurable_weeks():
    rows = [m(1, "X", "Elder", "In-Field", "20 Dec 2026", 0)]
    # 20 Dec is after the 12 Dec cut-off -> staying -> paid
    assert len(s.calculate_allotments(rows, final=False, **KW)[0]) == 1
    # with a 6-week cut-off (26 Dec) the same missionary is leaving -> not in the standard run
    assert s.calculate_allotments(rows, final=False, **{**KW, "departing_weeks": 6})[0] == []


def test_name_format_and_defaults():
    items, _ = s.calculate_allotments([m(1, "Kone", "Elder", "In-Field", dt.date(2027, 1, 1), 0, first="Jean")],
                                      final=False, **KW)
    assert items[0]["name"] == "Kone, Jean"
    assert s.default_checked({"amount": 0, "status": "In-Field"}, False) is False
    assert s.default_checked({"amount": -5, "status": "In-Field"}, False) is False
    assert s.default_checked({"amount": 10, "status": "MTC"}, True, soutien=True) is False
    assert s.default_checked({"amount": 10, "status": "In-Field"}, True, soutien=True) is True
    assert s.totals([{"amount": 10}, {"amount": 5}]) == (2, 15)


# ----------------------------------------------------------------------------- soutien
def _xlsx(path, rows):
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    wb.save(path)
    return path


def _soutien_files(tmp_path):
    roster = _xlsx(tmp_path / "soutien.xlsx", [
        ["Missionary", "ID", "Type", "Status", "First Name", "Last Name", "Arrival Date", "Release Date"],
        ["Kone, Jean", 1, "Elder", "In-Field", "Jean", "Kone", "x", "x"],
        ["Aka, Marie", 2, "Sister", "In-Field", "Marie", "Aka", "x", "x"],
        ["Diallo, Paul", 3, "Elder", "MTC", "Paul", "Diallo", "x", "x"],
        ["Bamba, Luc", 4, "Elder", "Released", "Luc", "Bamba", "x", "x"],
        ["Zed, Ann", 5, "Sister", "Released", "Ann", "Zed", "x", "x"],
    ])
    bal = _xlsx(tmp_path / "bal.xlsx", [["x"], [], ["Missionary ID", "Name", "Balance"],
                                        [1, "a", 6000], [2, "b", 1000], [3, "c", 56000]])
    return roster, bal


def test_soutien_standard(tmp_path):
    roster, bal = _soutien_files(tmp_path)
    items = s.soutien_from_files(roster, bal, final=False, base=56000, sister=62000)
    got = by_id(items)
    assert set(got) == {"1", "2", "3"}                    # released ones filtered
    assert got["1"]["amount"] == 50000
    assert got["2"]["amount"] == 55000                    # standard: sisters get base too
    assert got["3"]["amount"] == 0
    assert got["1"]["name"] == "Kone, Jean"


def test_soutien_final_transfer(tmp_path):
    roster, bal = _soutien_files(tmp_path)
    items = s.soutien_from_files(roster, bal, final=True, base=56000, sister=62000)
    got = by_id(items)
    assert set(got) == {"1", "2", "3", "4", "5"}          # nobody filtered out, balance defaults to 0
    assert got["2"]["amount"] == 61000 and got["2"]["note"] == s.NOTE_SISTER
    assert got["4"]["amount"] == 56000
    assert s.default_checked(got["4"], True, soutien=True) is False     # Released -> not ticked
    assert s.default_checked(got["1"], True, soutien=True) is True


def test_csv_export(tmp_path):
    items, _ = s.calculate_allotments(ROWS, final=False, **KW)
    p = tmp_path / "o.csv"
    assert s.write_csv(p, items) == len(items)
    text = p.read_text(encoding="utf-8-sig")
    assert text.splitlines()[0].startswith("name,type,status,balance,amount")


# ----------------------------------------------------------------------------- worker pool
class FakeWorker:
    instances = []

    def __init__(self, fail_names=(), boom=()):
        self.fail_names, self.boom, self.closed, self.paid = set(fail_names), set(boom), False, []
        FakeWorker.instances.append(self)

    def pay(self, item):
        time.sleep(0.01)
        if item["name"] in self.boom:
            raise RuntimeError("browser exploded")
        self.paid.append(item["name"])
        return item["name"] not in self.fail_names

    def close(self):
        self.closed = True


def _items(n):
    return [{"name": f"P{i}", "amount": 100} for i in range(n)]


def test_pool_processes_everything_once_with_failures():
    FakeWorker.instances.clear()
    results = []
    pool = s.PaymentPool(_items(20), lambda wid: FakeWorker(fail_names={"P3", "P7"}, boom={"P9"}), 3,
                         on_result=lambda item, ok: results.append((item["name"], ok)))
    res = pool.run()
    assert len(results) == 20 and len({n for n, _ in results}) == 20        # each exactly once
    assert {n for n, ok in results if ok is False} == {"P3", "P7", "P9"}
    assert all(ok is True for n, ok in results if n not in {"P3", "P7", "P9"})
    assert sum(len(w.paid) for w in FakeWorker.instances) == 19              # the exploding one never recorded
    assert all(w.closed for w in FakeWorker.instances) and len(FakeWorker.instances) == 3
    assert len(res) == 20


def test_pool_survives_a_worker_that_cannot_start():
    def factory(wid):
        if wid == 0:
            raise RuntimeError("no chrome")
        return FakeWorker()

    errors = []
    pool = s.PaymentPool(_items(6), factory, 2, on_error=errors.append)
    res = pool.run()
    assert all(v is True for v in res.values()) and len(res) == 6
    assert any("could not start" in e for e in errors)


def test_pool_all_workers_fail_marks_not_attempted():
    def factory(wid):
        raise RuntimeError("x")

    results = []
    pool = s.PaymentPool(_items(4), factory, 2, on_result=lambda i, ok: results.append(ok))
    res = pool.run()                                      # must not hang
    assert results == [None] * 4 and set(res.values()) == {None}


def test_pool_stop_requested():
    stop = threading.Event()
    seen = []

    class W(FakeWorker):
        def pay(self, item):
            seen.append(item["name"])
            stop.set()
            return True

    pool = s.PaymentPool(_items(10), lambda wid: W(), 1, should_stop=stop.is_set)
    res = pool.run()
    assert len(seen) == 1 and list(res.values()).count(None) == 9


def test_pool_ui_callback_error_is_harmless():
    def boom(item, ok):
        raise RuntimeError("ui gone")

    pool = s.PaymentPool(_items(3), lambda wid: FakeWorker(), 2, on_result=boom)
    assert set(pool.run().values()) == {True}


# ----------------------------------------------------------------------------- selenium flow with a fake driver
def test_pay_missionary_happy_path_and_failure(monkeypatch):
    from unittest.mock import MagicMock
    from selenium.common.exceptions import NoSuchElementException

    monkeypatch.setattr(s.time, "sleep", lambda *_: None)
    driver = MagicMock()
    driver.current_url = s.SUBMIT_URL
    driver.find_element.return_value.is_displayed.return_value = True
    assert s.pay_missionary(driver, "win1", "Kone, Jean", 50000, "note", wait_time=1) is True
    driver.switch_to.window.assert_called_with("win1")
    sent = [c.args for c in driver.find_element.return_value.send_keys.call_args_list]
    assert ("50000",) in sent and ("Kone, Jean",) in sent and ("note",) in sent    # name, amount, note typed

    bad = MagicMock()
    bad.current_url = "elsewhere"
    bad.find_element.side_effect = NoSuchElementException("nope")
    assert s.pay_missionary(bad, "w", "X, Y", 1, "n", wait_time=0.2) is False
    assert bad.get.call_args_list[-1].args == (s.SUBMIT_URL,)                      # reset to the list page


# ----------------------------------------------------------------------------- record store
@pytest.fixture
def store(tmp_path):
    from finance_app.core.config import Config
    from finance_app.store import Store
    cfg = Config(path=tmp_path / "c.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    st = Store(cfg, data_dir=tmp_path)
    st.cfg_for_test = cfg
    yield st
    st.close()


def _people(store):
    store.replace_all("missionaries", [
        {"missionary_id": "1", "first_name": "Jean", "last_name": "Kone", "type": "Elder", "status": "In-Field",
         "release_date": "2099-06-01", "balance": 6000},
        {"missionary_id": "2", "first_name": "Awa", "last_name": "Bamba", "type": "Sister", "status": "MTC",
         "release_date": "2099-06-01", "balance": None},
        {"missionary_id": "3", "first_name": "Old", "last_name": "Zed", "type": "Elder", "status": "Released",
         "release_date": "2099-06-01", "balance": 0},
    ])


def test_fetch_missionaries_from_the_store(store):
    _people(store)
    rows = s.fetch_missionaries(store)
    assert [(r["id"], r["last_name"], r["balance"]) for r in rows] == [("2", "Bamba", None), ("1", "Kone", 6000)]


def test_calculate_from_db_uses_the_store(store):
    from finance_app.core.runner import run_sync
    with pytest.raises(ValueError, match="No missionaries"):
        run_sync(s.calculate_from_db, store.cfg_for_test, False, store=store)
    _people(store)
    items, _ = run_sync(s.calculate_from_db, store.cfg_for_test, False, store=store)
    assert {i["id"]: i["amount"] for i in items} == {"2": 56000, "1": 50000}


def test_payment_records_planned_then_results(store):
    items = [{"id": "1", "name": "Kone, Jean", "category": "Standard", "balance": 6000.0, "amount": 50000,
              "note": s.NOTE_NORMAL},
             {"id": "2", "name": "Bamba, Awa", "category": "Standard", "balance": 0, "amount": 56000,
              "note": s.NOTE_NORMAL}]
    assert s.record_planned(store, items, final=False, today=dt.date(2026, 11, 14)) == 2
    rows = {r["missionary_id"]: r for r in store.list("sacred_fund_payments")}
    assert rows["1"]["status"] == "planned" and rows["1"]["balance_before"] == 6000 and rows["1"]["date"] == "2026-11-14"
    s.record_result(store, items[0], True)
    s.record_result(store, items[1], False)
    s.record_result(store, items[1], None)               # not attempted: unchanged
    st = {r["missionary_id"]: r["status"] for r in store.list("sacred_fund_payments")}
    assert st == {"1": "paid", "2": "failed"}
    s.record_planned(store, [items[1]], final=False)     # retry re-uses the same record
    assert store.count("sacred_fund_payments") == 2
    assert store.get("sacred_fund_payments", items[1]["record_id"])["status"] == "planned"


def test_submit_payments_records_results(store, monkeypatch):
    from finance_app.core.runner import run_sync

    class FakeWorker:
        def __init__(self, ctx, cfg, lock, wid, *a, **k):
            pass

        def pay(self, item):
            return item["id"] != "bad"

        def close(self):
            pass

    monkeypatch.setattr(s, "ImosPaymentWorker", FakeWorker)
    cfg = store.cfg_for_test
    cfg.set("imos.username", "u")
    cfg.set("imos.password", "p")
    items = [{"id": "ok", "name": "A, B", "category": "Standard", "balance": 0, "amount": 100, "note": "n"},
             {"id": "bad", "name": "C, D", "category": "Standard", "balance": 0, "amount": 200, "note": "n"},
             {"id": "zero", "name": "E, F", "category": "Standard", "balance": 0, "amount": 0, "note": "n"}]
    res, _ = run_sync(s.submit_payments, cfg, items, None, 2, store=store, final=True)
    assert res == {"done": 1, "failed": 1, "skipped": 0}
    st = {r["missionary_id"]: (r["status"], r["final_transfer"]) for r in store.list("sacred_fund_payments")}
    assert st == {"ok": ("paid", True), "bad": ("failed", True)}          # nothing recorded for the zero amount
