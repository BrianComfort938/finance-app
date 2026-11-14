"""Working fund on the records store: requests, search, summaries, cash count, closure PRF, period close."""
import datetime as dt

import pytest
from openpyxl import load_workbook

from finance_app.core import accounts
from finance_app.core.config import Config
from finance_app.core.runner import HeadlessBridge, TaskContext
from finance_app.store import Store
from finance_app.store.seed import seed_if_empty
from finance_app.tasks import wf_close
from finance_app.tasks import working_fund as wf


@pytest.fixture
def cfg(tmp_path):
    c = Config(path=tmp_path / "config.json", use_keyring=False)
    c.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    c.set("finance.ledger_prefix", "1389")
    c.set("finance.unit_code", "IVC01")
    c.set("working_fund.period", "7")
    c.set("printing.mode", "save")
    c.set("mission.name", "Cote d'Ivoire Abidjan South Mission")
    c.set("mission.cloud_key", "south")
    return c


@pytest.fixture
def store(cfg, tmp_path):
    s = Store(cfg, data_dir=tmp_path)
    seed_if_empty(s, cfg)
    accounts.bind_store(s)
    yield s
    s.close()
    accounts.bind(None)


@pytest.fixture
def ctx():
    return TaskContext(HeadlessBridge())


def tx(store, **kw):
    row = {"date": "2026-03-05", "period": "007", "beneficiary": "Elder Smith", "description": "Taxi",
           "amount": 5000, "account_code": "00", "method": "cash"}
    row.update(kw)
    return store.insert("transactions", row)


# ----------------------------------------------------------------------------- periods / methods
def test_periods_and_methods():
    assert wf.norm_period("7") == "007" and wf.same_period("07", "007") and not wf.same_period("", "")
    assert wf.next_period("007") == "008" and wf.next_period("999") == "999"
    with pytest.raises(ValueError):
        wf.next_period("abc")
    assert wf.method_key("1") == "wave" and wf.method_key("CASH") == "cash" and wf.method_key("Orange Money") == "orange"
    assert wf.method_key("bitcoin") == ""


def test_current_period_normalised(cfg):
    assert wf.current_period(cfg) == "007"


# ----------------------------------------------------------------------------- request
def make_req(**kw):
    req = wf.PaymentRequest(beneficiary="Elder Smith", date=dt.date(2026, 3, 5), method="wave",
                            lines=[wf.Line("Taxi to zone conference", 5000, "00")], wave_account="Office")
    for k, v in kw.items():
        setattr(req, k, v)
    return req


def test_validate_request(store):
    wf.validate_request(make_req())
    with pytest.raises(ValueError, match="beneficiary"):
        wf.validate_request(make_req(beneficiary=" "))
    with pytest.raises(ValueError, match="method"):
        wf.validate_request(make_req(method="2"))
    with pytest.raises(ValueError, match="choose an account"):
        wf.validate_request(make_req(lines=[wf.Line("x", 5, "")]))
    with pytest.raises(ValueError, match="holds 5 lines"):
        wf.validate_request(make_req(lines=[wf.Line("x", 5, "00")] * 6), for_paper=True)


def test_paper_cells_match_legacy_layout(store):
    cells = wf.paper_cells(make_req())
    assert cells["B1"] == "Elder Smith" and cells["A2"] == "WAVE"
    assert cells["D2"] == cells["A16"] == "2026-03-05"           # the request date, not 'now in UTC'
    assert cells["A5"] == "400-5102 Travel In-field"
    assert cells["D5"] == 5000 and cells["D10"] == "5000 XOF"


def test_submit_request_records_then_prints(store, cfg, ctx, monkeypatch):
    printed = []
    monkeypatch.setattr(wf, "render_and_output", lambda cfg, tpl, cells, label: printed.append(cells) or "saved x")
    res = wf.submit_request(ctx, cfg, store, make_req(lines=[wf.Line("Taxi", 5000, "00"), wf.Line("Food", 2500, "02")]),
                            do_print=True, do_save=True)
    assert res["saved"] and res["printed"] and res["period_total"] == 7500
    rows = store.list("transactions")
    assert {r["amount"] for r in rows} == {5000, 2500}
    assert all(r["period"] == "007" and r["method"] == "wave" and r["wave_account"] == "Office" for r in rows)
    assert printed and printed[0]["A2"] == "WAVE"


def test_print_failure_keeps_the_record(store, cfg, ctx, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no printer")
    monkeypatch.setattr(wf, "render_and_output", boom)
    res = wf.submit_request(ctx, cfg, store, make_req(), do_print=True, do_save=True)
    assert res["saved"] and not res["printed"] and "no printer" in res["print_error"]
    assert len(store.list("transactions")) == 1


# ----------------------------------------------------------------------------- summaries
def test_fund_summary_and_breakdowns(store, cfg):
    tx(store, amount=5000)
    tx(store, amount=2500, account_code="02", method="wave", beneficiary="Soeur Kone")
    tx(store, amount=99999, period="006")
    voided = tx(store, amount=777)
    store.delete("transactions", voided["id"])
    s = wf.fund_summary(store, cfg, "7")
    assert s["recorded_total"] == 7500 and s["recorded_count"] == 2 and s["start"] == 7500000
    assert s["remaining"] == 7500000 - 7500
    wf.set_fund_start(store, cfg, "007", "8,000,000")
    s2 = wf.fund_summary(store, cfg, "007", pending=[{"amount": 1000}], mode="all")
    assert s2["start"] == 8000000 and s2["spent"] == 8500 and s2["pending_count"] == 1
    b = wf.breakdowns(wf.period_transactions(store, "007"))
    assert b["account"][0]["key"] == "00" and b["account"][0]["total"] == 5000
    assert {x["label"] for x in b["method"]} == {"Cash", "Wave"}
    assert wf.account_totals(wf.period_transactions(store, "007"))[1]["total"] == 2500
    assert "007" in wf.known_periods(store, cfg) and "006" in wf.known_periods(store, cfg)


def test_compute_difference():
    assert wf.compute_difference(8500000, 1000000, 7500000) == 0
    assert wf.compute_difference("100", None, "40") == 60


# ----------------------------------------------------------------------------- search / add
def test_search_amount_name_phone(store, cfg):
    tx(store, beneficiary="Elder Kouassi", amount=12500)
    tx(store, beneficiary="Sœur Bamba", amount=3000)
    tx(store, beneficiary="Elder Other", amount=12500, period="006")
    store.insert("missionaries", {"missionary_id": "1", "first_name": "Jean", "last_name": "Kouassi",
                                  "area_phone": "07 15 26 26 45"})
    cfg.set("working_fund.phone_prefix", "07152626")
    assert len(wf.search_transactions(store, cfg, "auto", "12500")) == 1
    assert len(wf.search_transactions(store, cfg, "auto", "12 500", all_periods=True)) == 2
    assert wf.search_transactions(store, cfg, "auto", "bamba")[0]["amount"] == 3000      # accents ignored
    hits = wf.search_transactions(store, cfg, "auto", "nn45")                            # prefix + 45
    assert [h["beneficiary"] for h in hits] == ["Elder Kouassi"]
    assert wf.search_transactions(store, cfg, "auto", "n2645")[0]["beneficiary"] == "Elder Kouassi"
    with pytest.raises(ValueError):
        wf.search_transactions(store, cfg, "auto", "  ")


def test_add_transaction(store, cfg):
    with pytest.raises(ValueError, match="account"):
        wf.add_transaction(store, cfg, {"amount": "100", "beneficiary": "x", "description": "y", "account": "",
                                        "method": "cash", "date": dt.date(2026, 1, 1)})
    row = wf.add_transaction(store, cfg, {"amount": "1 500", "beneficiary": "Elder X", "description": "Bus",
                                          "account": "0", "method": "wave", "wave_account": "Office",
                                          "date": "05/03/2026"})
    assert row["amount"] == 1500 and row["account_code"] == "00" and row["period"] == "007"
    assert row["date"] == "2026-03-05" and row["wave_account"] == "Office" and row["source"] == "manual"


# ----------------------------------------------------------------------------- cash count / wave
def test_cash_count_and_reconciliation(store, cfg):
    counts = {"3": "10", "7": 2, "8": 1, "14": "4"}            # 10x10000, 2x500 notes, 1x500 coin, 4x5
    assert wf_close.cash_total(counts) == 100000 + 1000 + 500 + 20
    row = wf_close.save_cash_count(store, "7", counts, {"Office": "50,000"}, "10000", "evening")
    assert row["cash_total"] == 101520 and row["wave_total"] == 50000 and row["total"] == 161520
    assert wf_close.latest_cash_count(store, "007")["id"] == row["id"]
    tx(store, amount=7000000)
    rec = wf_close.reconciliation(wf.fund_summary(store, cfg, "007"), row)
    assert rec["remaining"] == 500000 and rec["difference"] == 161520 - 500000


def test_wave_balances_and_transfers(store, cfg):
    store.insert("wave_accounts", {"name": "Office", "opening_balance": 100000, "opening_date": "2026-03-01"})
    store.insert("wave_accounts", {"name": "President", "opening_balance": 0})
    wf_close.add_transfer(store, cfg, dt.date(2026, 3, 2), "Office", "President", 20000, fee=200)
    wf_close.add_transfer(store, cfg, dt.date(2026, 2, 1), "cash", "Office", 99999)   # before opening: ignored
    tx(store, method="wave", wave_account="Office", amount=5000, date="2026-03-03")
    tx(store, method="wave", wave_account="", amount=1000)
    bal = {b["name"]: b for b in wf_close.wave_balances(store)}
    assert bal["Office"]["balance"] == 100000 - 20000 - 200 - 5000
    assert bal["President"]["balance"] == 20000
    assert bal["Unassigned"]["spent"] == 1000
    with pytest.raises(ValueError):
        wf_close.add_transfer(store, cfg, dt.date.today(), "Office", "Office", 5)


# ----------------------------------------------------------------------------- closure PRF / period
def test_fill_close_on_the_real_template(store, cfg, tmp_path):
    totals = {"00": 15000, "02": 2500, "52": 100000}
    res = wf_close.fill_close(cfg, "007", totals, {"3": 2, "8": 1}, {"Office": 50000}, 1000,
                              "1 MARCH TO 5 MARCH 2026", out_dir=tmp_path)
    assert {w["code"] for w in res["written"]} | {u["code"] for u in res["unmapped"]} == {"00", "02", "52"}
    assert res["counted_cash"] == 20500 and res["wave"] == 50000 and res["counted_total"] == 71500
    wb = load_workbook(res["path"])
    assert wb.active.title == "Payment Request"
    pr, cc, wfs = wb["Payment Request"], wb["Cash Count"], wb["Working Fund"]
    w00 = next(w for w in res["written"] if w["code"] == "00")
    assert pr.cell(w00["row"], 19).value == 15000
    assert str(pr.cell(w00["row"], 4).value) == "1389400" and str(pr.cell(w00["row"], 5).value) == "5102"
    assert cc.cell(3, 2).value == 2 and cc.cell(16, 3).value == 50000 and cc.cell(17, 3).value == 1000
    assert wfs["A3"].value == "Cote d'Ivoire Abidjan South Mission" and wfs["D3"].value == "1 MARCH TO 5 MARCH 2026"
    # S column cleared except our lines
    filled = [r for r in range(39, 64) if pr.cell(r, 19).value]
    assert sorted(filled) == sorted(w["row"] for w in res["written"])


def test_date_range_text():
    assert wf_close.date_range_text([{"date": "2026-03-05"}]) == "5 MARCH 2026"
    assert wf_close.date_range_text([{"date": "2026-03-05"}, {"date": "2026-04-02"}]) == "5 MARCH TO 2 APRIL 2026"
    assert wf_close.date_range_text([]) == ""


def test_make_closure_and_close_period(store, cfg, ctx, monkeypatch, tmp_path):
    monkeypatch.setattr(wf_close, "CLOSURE_DIR", tmp_path / "closures")
    tx(store, amount=5000)
    res = wf_close.make_closure(ctx, cfg, store, "007")
    assert res["path"].exists() and res["spent_total"] == 5000
    nxt = wf_close.close_period(store, cfg, "007", str(res["path"]), "7,000,000")
    assert nxt == "008" and cfg.get("working_fund.period") == "008"
    p7, p8 = wf.find_period_row(store, "007"), wf.find_period_row(store, "008")
    assert p7["closed_on"] == dt.date.today().isoformat() and p7["prf_file"].endswith(".xlsx")
    assert p8["start_amount"] == 7000000 and wf.fund_start(store, cfg, "8") == 7000000


def test_period_html_and_balance_log(store, cfg):
    tx(store, beneficiary="Elder <b>", amount=-500)
    tx(store, amount=1500)
    page = wf_close.period_html(cfg, "007", wf.period_transactions(store, "007"))
    assert "Elder &lt;b&gt;" in page and "1,000 XOF" in page and "neg" in page and "South Mission" in page
    wf_close.save_cash_count(store, "007", {"3": 1}, {}, 0)
    row = wf_close.log_balance(store, cfg, "007")
    assert row["balance"] == 10000 and row["expenses"] == 1000 and row["difference"] == 7500000 - 11000
