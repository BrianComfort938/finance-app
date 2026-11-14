from finance_app.tasks import reports as rp

ACCOUNTS = [
    {"code": "02", "dept_id": "400", "account": "5930", "name": "Food and Other Expenses (Support)", "category": "Support"},
    {"code": "13", "dept_id": "000", "account": "5500", "name": "Miscellaneous (Admin)", "category": ""},
]

TX = [
    {"date": "2026-03-01", "period": "007", "beneficiary": "A", "amount": 1000, "account_code": "02", "method": "cash"},
    {"date": "2026-03-05", "period": "7", "beneficiary": "B", "amount": 2500, "account_code": "2", "method": "wave",
     "wave_account": "Main"},
    {"date": "2026-04-02", "period": "008", "beneficiary": "C", "amount": 400, "account_code": "13", "method": "wave",
     "wave_account": "main"},
    {"date": "2026-04-03", "period": "008", "beneficiary": "D", "amount": 100, "account_code": "", "method": "cash"},
]


def test_period_key():
    assert rp.period_key("7") == rp.period_key("007") == "007"
    assert rp.period_key("") == ""
    assert rp.period_key("A1") == "A1"


def test_parse_param_date():
    assert rp.parse_param_date("05/03/2026") == "2026-03-05"
    assert rp.parse_param_date("") == ""
    import pytest
    with pytest.raises(ValueError):
        rp.parse_param_date("31/31/2026")


def test_expenses_by_account_period_and_range():
    r = rp.expenses_by_account(TX, ACCOUNTS, period="7")
    assert [(x["code"], x["total"], x["count"]) for x in r.rows] == [("02", 3500, 2)]
    assert r.totals["total"] == 3500 and r.rows[0]["numbers"] == "400-5930"
    r = rp.expenses_by_account(TX, ACCOUNTS, date_from="2026-04-01")
    codes = {x["code"]: x for x in r.rows}
    assert codes["13"]["total"] == 400 and codes["-"]["name"] == "(no account)"
    assert r.totals["total"] == 500
    assert r.chart[0][1] == 400


def test_monthly_expenses_by_category():
    r = rp.monthly_expenses(TX, ACCOUNTS, year="2026")
    by_month = {x["month"]: x for x in r.rows}
    assert by_month["2026-03"]["c_support"] == 3500
    assert by_month["2026-04"]["c_admin"] == 400        # category from dept 000
    assert by_month["2026-04"]["c_noaccount"] == 100
    assert r.totals["total"] == 4000
    assert rp.monthly_expenses(TX, ACCOUNTS, year="2025").rows == []


def test_check_register_filters():
    checks = [{"date": "2026-01-02", "check_number": "101", "vendor": "SODECI", "amount": 5000, "status": "drafted"},
              {"date": "2026-02-02", "check_number": "102", "vendor": "CIE", "amount": 7000, "status": "journaled"}]
    r = rp.check_register(checks, status="journaled")
    assert [x["check_number"] for x in r.rows] == ["102"] and r.totals["amount"] == 7000
    r = rp.check_register(checks, date_to="2026-01-31")
    assert [x["check_number"] for x in r.rows] == ["101"]
    assert dict(rp.check_register(checks).chart) == {"journaled": 7000, "drafted": 5000}


def test_wave_cash_balances():
    waves = [{"name": "Main", "opening_balance": 100000, "opening_date": "2026-03-01", "active": True},
             {"name": "Second", "opening_balance": 0, "active": True}]
    transfers = [{"date": "2026-03-02", "from_account": "cash", "to_account": "Main", "amount": 20000},
                 {"date": "2026-03-03", "from_account": "Main", "to_account": "Second", "amount": 5000, "fee": 100},
                 {"date": "2026-02-01", "from_account": "cash", "to_account": "Main", "amount": 999}]  # before opening
    counts = [{"counted_at": "2026-03-01T10:00:00", "cash_total": 1, "orange": 2, "wave": {"Main": 1}},
              {"counted_at": "2026-03-06T10:00:00", "period": "007", "cash_total": 50000, "orange": 3000,
               "wave": {"main": 112000}}]
    r = rp.wave_cash(counts, waves, transfers, TX)
    rows = {x["name"]: x for x in r.rows}
    main = rows["Main"]
    assert main["transfers_in"] == 20000 and main["transfers_out"] == 5000 and main["fees"] == 100
    assert main["payments"] == 2900                       # 2500 + 400 (case-insensitive account)
    assert main["expected"] == 100000 + 20000 - 5000 - 100 - 2900
    assert main["counted"] == 112000 and main["difference"] == 112000 - main["expected"]
    assert rows["Second"]["expected"] == 5000
    assert rows["Cash"]["counted"] == 50000 and rows["Orange"]["counted"] == 3000


def test_wave_cash_single_account_takes_unassigned_and_no_count_note():
    waves = [{"name": "Only", "opening_balance": 10000, "active": True}]
    tx = [{"date": "2026-01-01", "amount": 300, "method": "wave"}]
    r = rp.wave_cash([], waves, [], tx)
    assert r.rows[0]["payments"] == 300 and r.rows[0]["expected"] == 9700
    assert "No count" in r.notes


def test_wave_cash_unassigned_with_two_accounts():
    waves = [{"name": "A", "active": True}, {"name": "B", "active": True}]
    r = rp.wave_cash([], waves, [], [{"date": "2026-01-01", "amount": 300, "method": "wave"}])
    assert any(x["name"] == "Unassigned" for x in r.rows)


def test_utility_history():
    bills = [{"kind": "power", "apartment": "COCODY #178", "amount": 1000, "found_at": "2026-03-02T09:00:00", "status": "paid"},
             {"kind": "power", "apartment": "COCODY #178", "amount": 500, "found_at": "2026-03-20T09:00:00", "status": "unpaid"},
             {"kind": "water", "apartment": "BONOUA #204", "amount": 300, "due_date": "06/04/26"}]
    r = rp.utility_history(bills)
    first = r.rows[1] if r.rows[0]["apartment"].startswith("BONOUA") else r.rows[0]
    assert first["count"] == 2 and first["paid"] == 1000 and first["unpaid"] == 500
    water = [x for x in r.rows if x["kind"] == "water"][0]
    assert water["month"] == "2026-04"
    assert [x["kind"] for x in rp.utility_history(bills, kind="water").rows] == ["water"]


def test_sacred_history():
    pays = [{"date": "2026-03-01", "category": "Elder", "amount": 50000, "status": "paid"},
            {"date": "2026-03-01", "category": "Elder", "amount": 40000, "status": "failed"},
            {"date": "2026-03-01", "category": "Sister", "amount": 55000, "status": "paid"}]
    r = rp.sacred_history(pays)
    elder = [x for x in r.rows if x["category"] == "Elder"][0]
    assert elder["count"] == 2 and elder["paid"] == 50000 and elder["failed"] == 40000
    assert r.totals["total"] == 145000


def test_period_summary_uses_start_or_default():
    r = rp.period_summary(TX, [{"period": "7", "start_amount": 7500000, "closed_on": "2026-03-31"}], 1000)
    rows = {x["period"]: x for x in r.rows}
    assert rows["007"]["start"] == 7500000 and rows["007"]["spent"] == 3500 and rows["007"]["remaining"] == 7496500
    assert rows["007"]["closed_on"] == "2026-03-31" and rows["007"]["first"] == "2026-03-01"
    assert rows["008"]["start"] == 1000 and rows["008"]["remaining"] == 500


def test_export_report(tmp_path):
    from openpyxl import load_workbook
    r = rp.expenses_by_account(TX, ACCOUNTS)
    p = rp.export_report(r, tmp_path / "x.xlsx")
    ws = load_workbook(p).active
    values = [[c.value for c in row] for row in ws.iter_rows()]
    assert values[0][0] == r.title
    assert ["Code", "Account", "Name", "Lines", "Total"] in values
    assert values[-1][0] == "Total" and values[-1][4] == 4000
