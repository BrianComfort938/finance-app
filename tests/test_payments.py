"""Tests for the payment processor logic (no browser, Excel or printer; checks go to a temp SQLite store)."""
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from finance_app.core.config import Config
from finance_app.core.runner import HeadlessBridge, TaskCancelled, TaskContext, run_sync
from finance_app.store import Store
from finance_app.tasks import payments as pay


@pytest.fixture
def cfg(tmp_path):
    c = Config(path=tmp_path / "c.json", use_keyring=False)
    c.set("mission.finance_secretary", "Elder Test")
    c.set("finance.mission_bank_account", "1389 900 1020 Mission Bank Account")
    return c


@pytest.fixture
def store(cfg, tmp_path):
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    s = Store(cfg, data_dir=tmp_path)
    yield s
    s.close()


def logged(store):
    return [(r["check_number"], r["vendor"], r["amount"]) for r in store.list("checks", order_by="created_at",
                                                                               descending=False)]


@pytest.fixture
def one():
    return pay.Payment("ACME SARL", [pay.Line("PLUMBING", 12500, "42")], "05/03/2026", "ELDER X")


def ctx_with(answers=(), confirm=True):
    b = HeadlessBridge(answers, confirm_default=confirm)
    return TaskContext(b), b


# ----------------------------------------------------------------------------- cell mappings
def test_prf_cells_exact_legacy_mapping(cfg):
    p = pay.Payment("ACME SARL", [pay.Line("RENT", 300000, "04"), pay.Line("DEPOSIT", 600000, "52")],
                    "05/03/2026", "ELDER X")
    c = pay.prf_cells(p, cfg)
    assert c["I18"] == "ACME SARL" and c["F33"] == "05/03/2026" and c["B63"] == "ELDER X"
    assert c["B70"] == "ELDER TEST"
    assert (c["B39"], c["C39"], c["D39"], c["E39"], c["L39"], c["S39"]) == (1, "IVC01", "1389400", "5862", "RENT", 300000)
    assert (c["B40"], c["D40"], c["E40"], c["S40"]) == (2, "1389900", "1925", 600000)


def test_prf_cells_uses_settings_and_keeps_template_officer_when_blank(tmp_path):
    c = Config(path=tmp_path / "c.json", use_keyring=False)
    c.set("finance.unit_code", "ZZ9")
    c.set("finance.ledger_prefix", "1400")
    p = pay.Payment("A", [pay.Line("X", 5, "00")], "01/01/2026", "R")
    cells = pay.prf_cells(p, c)
    assert cells["C39"] == "ZZ9" and cells["D39"] == "1400400"
    assert "B70" not in cells


def test_check_cells(one):
    c = pay.check_cells(one)
    assert c["U1"] == "#12,500#"
    assert c["H3"] == "Douze mille cinq cents francs"
    assert c["D5"] == "ACME SARL"
    assert len(c["V6"]) == 10 and c["V6"][2] == "/"


def test_cells_fit_the_real_templates(cfg, one, tmp_path, monkeypatch):
    """The cell references must exist on the real templates (openpyxl only - no Excel)."""
    from openpyxl import load_workbook
    import finance_app.core.office as office
    monkeypatch.setattr(office, "OUTPUT_DIR", tmp_path)
    out = office.fill_workbook(pay.PRF_TEMPLATE, pay.prf_cells(one, cfg), "prf")
    ws = load_workbook(out).active
    assert ws["D39"].value == "1389600" and ws["I18"].value == "ACME SARL"
    out = office.fill_workbook(pay.CHECK_TEMPLATE, pay.check_cells(one), "chk")
    assert load_workbook(out).active["U1"].value == "#12,500#"


# ----------------------------------------------------------------------------- apartment
def test_apartment_two_checks():
    a, b = pay.build_apartment_payments("Mme Kone", "Cocody Riviera", 150000, 3, 2, "01/02/2026", "ELDER X",
                                        agency="Agence Top")
    assert a.beneficiary == "MME KONE"
    assert [(l.description, l.amount, l.account) for l in a.lines] == [
        ("3 MONTHS RENT NEW COCODY RIVIERA APT", 450000, "04"),
        ("SECURITY DEPOSIT NEW COCODY RIVIERA APT", 300000, "52")]
    assert b.beneficiary == "AGENCE TOP"
    assert [(l.description, l.amount, l.account) for l in b.lines] == [("AGENCY FEES NEW COCODY RIVIERA APT", 150000, "04")]
    assert isinstance(b.total, int) and b.total == 150000     # legacy bug: this was a string


def test_apartment_options():
    pays = pay.build_apartment_payments("X", "Y", 100, 1, 0, "01/01/2026", "R", include_agency=False)
    assert len(pays) == 1 and len(pays[0].lines) == 1       # zero deposit -> no deposit line
    pays = pay.build_apartment_payments("Landlord", "Y", 100, 1, 1, "01/01/2026", "R", agency="  ")
    assert pays[1].beneficiary == "LANDLORD"                # blank agency -> same payee
    for bad in ((0, 1, 1), (100, 0, 1), (100, 1, -1)):
        with pytest.raises(ValueError):
            pay.build_apartment_payments("X", "Y", *bad, "01/01/2026", "R")


# ----------------------------------------------------------------------------- validation
def test_validate_ok(one):
    errs, warns = pay.validate_payment(one, kind=pay.CHECK, steps=pay.Steps())
    assert errs == [] and warns == []


def test_validate_errors():
    p = pay.Payment("", [pay.Line("", 0, "99")], "31/31/2026", "")
    errs, _ = pay.validate_payment(p, kind=pay.CHECK, steps=pay.Steps())
    text = " | ".join(errs)
    for needle in ("beneficiary", "description is required", "more than zero", "account is required",
                   "dd/mm/yyyy", "Requester"):
        assert needle in text, needle
    errs, _ = pay.validate_payment(pay.Payment("A", [], "01/01/2026", "R"), kind=pay.CHECK, steps=pay.Steps())
    assert any("no lines" in e for e in errs)
    too_many = pay.Payment("A", [pay.Line("x", 1, "00")] * 21, "01/01/2026", "R")
    assert any("at most 20" in e for e in pay.validate_payment(too_many, kind=pay.CHECK, steps=pay.Steps())[0])


def test_validate_warnings():
    p = pay.Payment("B" * 50, [pay.Line("D" * 50, 5, "00")], "01/01/2026", "R")
    _, warns = pay.validate_payment(p, kind=pay.CHECK, steps=pay.Steps())
    assert warns == []          # the record store keeps full names (no more 45-character MySQL columns)
    _, warns = pay.validate_payment(p, kind=pay.ETRANSFER, steps=pay.Steps(imos=True, log_db=False, print_check=False))
    assert any("30 characters" in w for w in warns)


def test_validate_request_browser_needed(cfg, one):
    req = pay.PaymentRequest(pay.CHECK, [one], pay.Steps(imos=True))
    errs, _ = pay.validate_request(req, cfg, browser_alive=False)
    assert any("Sign in" in e for e in errs)
    assert pay.validate_request(req, cfg, browser_alive=True)[0] == []
    cfg.set("finance.mission_bank_account", "")                 # blank = the 'Mission Bank Account' option
    assert pay.validate_request(req, cfg, True) == ([], [])
    long = pay.Payment("ACME", [pay.Line("X" * 31, 10, "04")], "05/03/2026", "ELDER X")
    warns = pay.validate_request(pay.PaymentRequest(pay.CHECK, [long], pay.Steps(imos=True)), cfg, True)[1]
    assert any("over 30 characters" in w for w in warns)


def test_summary_mentions_everything(one):
    text = pay.request_summary(pay.PaymentRequest(pay.CHECK, [one], pay.Steps(imos=True)))
    for needle in ("ACME SARL", "12,500", "print PRF", "print check", "journal"):
        assert needle in text


# ----------------------------------------------------------------------------- journal / db text
def test_journal_text(one):
    assert pay.journal_description(one, "0042") == "ACME SARL - PLUMBING - CHQ#0042"
    assert pay.bank_line_description(one, "0042") == "CHQ#0042 ACME SARL"
    long = pay.Payment("EKIE YAPI FRANCOIS ALEXIS", one.lines)
    assert pay.bank_line_description(long, "3886230") == "CHQ#3886230 EKIE YAPI FRANCOIS"   # IMOS keeps 30
    spec = pay.journal_spec(one, "0042")
    assert spec.bank_amount == -12500


def test_check_record():
    p = pay.Payment("B" * 60, [pay.Line("D" * 60, 100, "04"), pay.Line("E", 50, "52")], "05/03/2026", "REQ")
    p.date = "05/03/2026"
    rec = pay.check_record(p, "77", pay.APARTMENT)
    assert rec["check_number"] == "77" and rec["vendor"] == "B" * 60 and rec["amount"] == 150
    assert rec["date"] == "2026-03-05" and rec["payment_type"] == "apartment" and rec["status"] == "drafted"
    assert rec["account_code"] == "04" and rec["requester"] == "REQ"
    assert rec["lines"] == [{"description": "D" * 60, "amount": 100, "account": "04"},
                            {"description": "E", "amount": 50, "account": "52"}]


def test_next_check_number():
    assert pay.next_check_number("0099") == "0100"
    assert pay.next_check_number("12") == "13"
    assert pay.next_check_number("A12") == "" and pay.next_check_number(None) == ""


def test_log_check_records_one_row_in_the_store(store, one):
    assert not pay.check_number_exists(store, "55")
    row = pay.log_check(store, one, "55")
    assert row["id"] and pay.check_number_exists(store, "55")
    rows = store.list("checks")
    assert len(rows) == 1 and rows[0]["lines"][0]["account"] == "42" and rows[0]["payment_type"] == "check"
    assert [a["action"] for a in store.list("audit_log")] == ["insert"]      # audited


def test_prf_uses_account_glbu_when_set(cfg, one, store):
    from finance_app.core import accounts
    from finance_app.store.seed import seed_if_empty
    cfg.set("finance.ledger_prefix", "1389")
    seed_if_empty(store, cfg)
    accounts.bind_store(store)
    try:
        assert pay.prf_cells(one, cfg)["D39"] == "1389600"
        row = store.find_one("accounts", code="42")
        store.update("accounts", row["id"], {"glbu": "1385"})
        assert pay.prf_cells(one, cfg)["D39"] == "1385600"
    finally:
        accounts.bind(None)


# ----------------------------------------------------------------------------- Stepper / Playwright (mock page)
def test_stepper_falls_back_to_manual_pause():
    ctx, bridge = ctx_with()
    st = pay.Stepper(ctx, max_failures=3)

    def boom():
        raise RuntimeError("selector not found\nlong playwright log")
    assert st.run("click the thing", boom) is False
    assert len(bridge.pauses) == 1 and "click the thing" in bridge.pauses[0]
    assert st.run("fine step", lambda: None) is True
    assert st.failures == 1


def test_stepper_offers_manual_mode_after_repeated_failures():
    ctx, bridge = ctx_with(confirm=True)
    st = pay.Stepper(ctx, max_failures=2)
    for _ in range(2):
        st.run("x", lambda: 1 / 0)
    assert st.manual is True
    assert st.run("later", lambda: None) is False     # skipped silently once manual
    assert len(bridge.pauses) == 2


def test_stepper_propagates_cancel():
    ctx, _ = ctx_with()
    with pytest.raises(TaskCancelled):
        pay.Stepper(ctx).run("x", lambda: (_ for _ in ()).throw(TaskCancelled()))


class FakeSelect:
    def __init__(self, options):
        self.options, self.chosen = list(options), None

    def locator(self, _sel):
        outer = self

        class Options:
            def nth(self, _i):
                return MagicMock()

            def all_inner_texts(self):
                return outer.options
        return Options()

    def select_option(self, index=None, value=None, **_):
        self.chosen = self.options[index] if index is not None else value

    def wait_for(self, **_):
        pass


class FakeJournalPage:
    """Just enough of the new IMOS journal form (React, data-testid per line) for fill_journal."""
    OPTIONS = ["Select an account", "1388 000 5461 Bank Fees", "1388 400 5862 Rent \u2013 Young Missionaries",
               "1388 600 5772 Vehicle Maintenance and Repairs", "1388 900 1020-B01320 Mission Bank Account",
               "1388 900 1925 Security Deposits"]

    def __init__(self, lines=2):
        self.lines = lines
        self.selects, self.texts, self.typed = {}, {}, {}
        self.description = None
        self.goto = MagicMock()

    def set_default_timeout(self, _ms):
        pass

    def get_by_role(self, role, name="", exact=False):
        assert (role, name, exact) == ("button", "Add", True)
        page = self

        class Add:
            def click(self):
                page.lines += 1
        return Add()

    def locator(self, sel):
        page = self
        if sel.startswith('[data-testid^="journal-account-line-"]'):
            return MagicMock(count=lambda: page.lines)
        if sel == '[maxlength="254"]':
            return MagicMock(first=MagicMock(fill=lambda v: setattr(page, "description", v)))
        import re
        kind, n = re.match(r'\[data-testid="journal-(\w+)-line-(\d+)"\]', sel).groups()
        n = int(n)
        assert n <= page.lines, f"line {n} does not exist"
        if kind == "account":
            box = page.selects.setdefault(n, FakeSelect(self.OPTIONS))
        else:
            box = MagicMock()
            store = page.texts if kind == "description" else page.typed
            box.fill.side_effect = lambda v, n=n: store.__setitem__(n, v)
            box.press_sequentially.side_effect = lambda v, n=n: store.__setitem__(n, v)
        return MagicMock(first=box)


def test_fill_journal_on_the_new_imos_form(cfg):
    cfg.set("finance.ledger_prefix", "1389")          # another mission's GLBU still finds 400 5862
    ctx, bridge = ctx_with()
    page = FakeJournalPage()
    p = pay.Payment("KOUYATE MAMADOU", [pay.Line("2 MONTHS CAUTION 6 MONTHS ADVANCE NEW APT", 100, "04"),
                                        pay.Line("DEPOSIT", 50, "52")])
    assert pay.fill_journal(ctx, page, cfg, pay.journal_spec(p, "3886221"), "CHQ#3886221") == 0
    page.goto.assert_called_with(pay.JOURNAL_URL)
    assert page.lines == 3                                               # one 'Add' for two lines + bank
    assert page.description == "KOUYATE MAMADOU - 2 MONTHS CAUTION 6 MONTHS ADVANCE NEW APT - CHQ#3886221"
    assert [page.selects[n].chosen for n in (1, 2, 3)] == [
        "1388 400 5862 Rent \u2013 Young Missionaries", "1388 900 1925 Security Deposits",
        "1388 900 1020-B01320 Mission Bank Account"]
    assert page.texts == {1: "2 MONTHS CAUTION 6 MONTHS ADVA", 2: "DEPOSIT", 3: "CHQ#3886221 KOUYATE MAMADOU"}
    assert page.typed == {1: "100", 2: "50", 3: "-150"}                 # the total is zero
    assert len(bridge.pauses) == 1 and "CHQ#3886221" in bridge.pauses[0]  # final review pause only


def test_fill_journal_finds_the_bank_account_from_any_setting(cfg, one):
    for setting in ("", "1389 900 1020 Mission Bank Account", "900 1020", "1020", "Mission Bank Account"):
        cfg.set("finance.mission_bank_account", setting)
        ctx, bridge = ctx_with()
        page = FakeJournalPage()
        assert pay.fill_journal(ctx, page, cfg, pay.journal_spec(one, "1")) == 0, setting
        assert page.selects[2].chosen == "1388 900 1020-B01320 Mission Bank Account"


def test_fill_journal_wrong_bank_setting_asks_for_manual_step(cfg, one):
    cfg.set("finance.mission_bank_account", "1388 900 9999 Nowhere")
    ctx, bridge = ctx_with()
    pay.fill_journal(ctx, FakeJournalPage(), cfg, pay.journal_spec(one, "1"))
    assert len(bridge.pauses) == 2 and "bank line" in bridge.pauses[0]


def test_fill_journal_line_without_account_is_left_for_the_user(cfg):
    ctx, bridge = ctx_with()
    page = FakeJournalPage()
    pay.fill_journal(ctx, page, cfg, pay.JournalSpec("d", [pay.Line("x", 10, "")], "b", -10))
    assert page.selects[1].chosen is None and page.selects[2].chosen.endswith("Mission Bank Account")
    assert page.texts[1] == "x" and "Pick the account" in bridge.pauses[-1]


def test_etransfer_payee_type_falls_back_when_react_id_changes():
    page = MagicMock()
    broken = MagicMock()
    broken.select_option.side_effect = RuntimeError("no such element")
    working = MagicMock()
    page.locator.side_effect = lambda sel: broken if "_r_8_" in sel else MagicMock(first=working)
    pay._select_payee_type(page)
    working.select_option.assert_called_with(value="ALL")


def test_fill_etransfer_with_fake_page(cfg, one):
    payee_type = FakeSelect(["All my vendors"])
    vendors = FakeSelect(["Select", "Acme Sarl (77)", "Other (1)"])
    account = FakeSelect(["Select", "600-5772 - Vehicle Maintenance and Repairs \u2013 Vehicles"])
    selects = MagicMock()
    selects.count.return_value = 2
    selects.nth.side_effect = lambda k: [payee_type, vendors][k]
    filled = {}

    def box(name):
        b = MagicMock()
        b.fill.side_effect = lambda v: filled.__setitem__(name, v)
        return b

    def locator(sel):
        if sel == '[id="_r_8_"]':
            return payee_type
        if sel == "select":
            return selects
        if "tbody/tr[1]" in sel:
            return account
        if sel == '[maxlength="30"]':
            return MagicMock(nth=lambda i: box(f"description {i}"))
        if "XOF" in sel:
            return MagicMock(nth=lambda i: box(f"amount {i}"))
        if sel == '[type="date"]':
            return MagicMock(first=box("date"))
        return MagicMock()
    page = MagicMock()
    page.locator.side_effect = locator
    ctx, bridge = ctx_with()
    assert pay.fill_etransfer(ctx, page, cfg, one) == 0
    page.goto.assert_called_with(pay.PAYMENT_URL)
    assert payee_type.chosen == "ALL" and vendors.chosen == "Acme Sarl (77)"
    assert account.chosen.startswith("600-5772")                  # found by its numbers, name aside
    assert filled == {"date": "2026-03-05", "description 1": "PLUMBING", "amount 0": "12500"}
    assert len(bridge.pauses) == 1


def test_vendor_is_picked_in_whichever_dropdown_lists_it():
    payee_type = FakeSelect(["All my vendors", "Missionaries"])
    vendors = FakeSelect(["Select", "Adisc Limited (12680)", "ACME (SARL) (55)", "Shelem Consulting and Services (11558)"])
    selects = MagicMock()
    selects.count.return_value = 2
    selects.nth.side_effect = lambda k: [payee_type, vendors][k]
    page = MagicMock()
    page.locator.return_value = selects
    pay._select_vendor(page, "ACME (SARL)")                          # regex characters are fine
    assert vendors.chosen == "ACME (SARL) (55)" and payee_type.chosen is None
    pay._select_vendor(page, "SHELEM CONSULTING & SERVICES")
    assert vendors.chosen == "Shelem Consulting and Services (11558)"
    pay._select_vendor(page, "ADISC", imos_name="Adisc Limited (12680)")
    assert vendors.chosen == "Adisc Limited (12680)"


# ----------------------------------------------------------------------------- the whole flow
class FakePrinter:
    instances = []

    def __init__(self, mode):
        self.mode = mode
        self.outputs = []
        FakePrinter.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def output(self, path, pages=None, printer=""):
        self.outputs.append(Path(path).name)
        return "printed"


@pytest.fixture
def flow(monkeypatch, cfg, tmp_path, store):
    FakePrinter.instances.clear()
    monkeypatch.setattr(pay, "ExcelPrinter", FakePrinter)
    monkeypatch.setattr(pay, "fill_workbook", lambda t, cells, label, sheet=None, page=None: tmp_path / f"{Path(t).stem}_{label}.xlsx")
    monkeypatch.setattr(pay, "output_check", lambda ctx, cfg, excel, path, label: excel.output(path, (1, 1)))
    return store


def test_process_check_offline(cfg, one, flow):
    req = pay.PaymentRequest(pay.CHECK, [one], pay.Steps(imos=False))
    results, bridge = run_sync(pay.process_payments, cfg, None, req, store=flow, answers=["1001"])
    assert results[0]["check_number"] == "1001" and results[0]["failed"] == []
    assert results[0]["done"] == ["Print PRF", "Print check", "Record check"]
    assert logged(flow) == [("1001", "ACME SARL", 12500)]
    assert len(FakePrinter.instances[0].outputs) == 2


def test_process_apartment_makes_two_checks_in_order(cfg, flow):
    pays = pay.build_apartment_payments("Landlord", "Apt", 100000, 2, 1, "01/02/2026", "ELDER X", agency="Agency")
    req = pay.PaymentRequest(pay.APARTMENT, pays, pay.Steps(imos=False))
    results, _ = run_sync(pay.process_payments, cfg, None, req, store=flow, answers=["500", "501"])
    assert [r["check_number"] for r in results] == ["500", "501"]
    assert sorted(logged(flow)) == [("500", "LANDLORD", 300000), ("501", "AGENCY", 100000)]
    assert {r["payment_type"] for r in flow.list("checks")} == {"apartment"}
    assert len(FakePrinter.instances[0].outputs) == 4        # PRF+check for each


def test_process_etransfer_skips_check_and_db(cfg, one, flow):
    svc = MagicMock(alive=True)
    svc.call.side_effect = lambda fn: fn(MagicMock())
    req = pay.PaymentRequest(pay.ETRANSFER, [one], pay.Steps(imos=True, print_check=True, log_db=True))
    results, bridge = run_sync(pay.process_payments, cfg, svc, req, store=flow)
    assert results[0]["done"] == ["Print PRF", "Fill e-transfer"]
    assert logged(flow) == [] and results[0]["check_number"] is None


def test_process_journal_uses_the_check_number(cfg, one, flow):
    seen = []
    svc = MagicMock(alive=True)
    svc.call.side_effect = lambda fn: fn(MagicMock())
    orig = pay.fill_journal
    pay.fill_journal = lambda ctx, page, cfg, spec, label="": seen.append((spec.description, label)) or 0
    try:
        req = pay.PaymentRequest(pay.CHECK, [one], pay.Steps(imos=True))
        run_sync(pay.process_payments, cfg, svc, req, store=flow, answers=["31"])
    finally:
        pay.fill_journal = orig
    assert seen == [("ACME SARL - PLUMBING - CHQ#31", "CHQ#31")]


def test_process_requires_open_browser(cfg, one, flow):
    req = pay.PaymentRequest(pay.CHECK, [one], pay.Steps(imos=True))
    with pytest.raises(RuntimeError, match="Sign in"):
        run_sync(pay.process_payments, cfg, None, req, store=flow)
    dead = MagicMock(alive=False)
    with pytest.raises(RuntimeError):
        run_sync(pay.process_payments, cfg, dead, req, store=flow)


def test_process_needs_the_store_to_record_checks(cfg, one, flow):
    req = pay.PaymentRequest(pay.CHECK, [one], pay.Steps(imos=False))
    with pytest.raises(RuntimeError, match="Storage"):
        run_sync(pay.process_payments, cfg, None, req)


def test_failed_step_asks_to_continue(cfg, one, flow, monkeypatch):
    monkeypatch.setattr(pay, "log_check", lambda *a: (_ for _ in ()).throw(RuntimeError("db down")))
    req = pay.PaymentRequest(pay.CHECK, [one], pay.Steps(imos=False))
    results, _ = run_sync(pay.process_payments, cfg, None, req, store=flow, answers=["7"])
    assert results[0]["failed"] == ["Record check"]
    assert "failed: Record check" in pay.results_text(results)

    class No(HeadlessBridge):
        def confirm(self, *a, **k):
            return False
    ctx = TaskContext(No(["7"]))
    with pytest.raises(TaskCancelled):
        pay.process_payments(ctx, cfg, None, req, store=flow)


def test_duplicate_check_number_can_be_skipped(cfg, one, flow, monkeypatch):
    pay.log_check(flow, one, "7")          # check 7 is already in the register
    cfg.set("printing.check_pause", False)  # only the duplicate question is answered No here

    class No(HeadlessBridge):
        def confirm(self, *a, **k):
            return False
    ctx = TaskContext(No(["7"]))
    req = pay.PaymentRequest(pay.CHECK, [one], pay.Steps(imos=False))
    res = pay.process_payments(ctx, cfg, None, req, store=flow)
    assert res[0]["skipped"] == ["Record check"] and len(logged(flow)) == 1


# ----------------------------------------------------------------------------- browser sign-in
def test_login_fills_credentials_in_legacy_order():
    page = MagicMock()
    page.url = "https://imos.churchofjesuschrist.org/payment-creation/one-time/"
    assert pay._login(page, "user", "pw") is True
    page.goto.assert_called_with(pay.PAYMENT_URL)
    names = [c.kwargs["name"] for c in page.get_by_role.call_args_list if c.args[0] == "button"]
    assert names == ["Next", "Verify"]
    fills = [c.args[0] for c in page.get_by_role.return_value.fill.call_args_list]
    assert fills == ["user", "pw"]


def test_login_already_signed_in_when_no_login_box():
    page = MagicMock()
    page.get_by_role.return_value.wait_for.side_effect = RuntimeError("timeout")
    page.url = "https://imos.churchofjesuschrist.org/home"
    assert pay._login(page, "u", "p") is True
    page.url = "https://id.churchofjesuschrist.org/login"
    assert pay._login(page, "u", "p") is False


def test_open_browser_asks_for_missing_credentials_and_pauses_if_not_signed_in(cfg):
    svc = MagicMock()
    svc.call.side_effect = lambda fn: False          # sign-in did not complete
    ctx, bridge = ctx_with(["me", "secret"])
    assert pay.open_browser(ctx, svc, cfg) is True
    svc.start.assert_called_once()
    assert len(bridge.pauses) == 1 and "signing in" in bridge.pauses[0]


def test_open_browser_uses_saved_credentials(cfg):
    cfg.set("imos.username", "u")
    cfg.set("imos.password", "p")
    svc = MagicMock()
    svc.call.side_effect = lambda fn: True
    ctx, bridge = ctx_with()                          # no answers needed
    pay.open_browser(ctx, svc, cfg)
    assert bridge.pauses == []
