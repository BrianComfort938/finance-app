"""Check paper settings, the 'put the check in' prompt, day-first dates, optional long account names."""
from pathlib import Path

import pytest
from openpyxl import load_workbook

import finance_app.core.office as office
from finance_app.core import accounts
from finance_app.core.config import Config
from finance_app.core.runner import HeadlessBridge, TaskContext
from finance_app.tasks import payments as pay


@pytest.fixture
def cfg(tmp_path):
    c = Config(path=tmp_path / "c.json", use_keyring=False)
    c.set("printing.mode", "print")
    c.set("mission.finance_secretary", "Elder Test")
    return c


@pytest.fixture
def one():
    return pay.Payment("ACME SARL", [pay.Line("RENT", 12500, "04")], "05/03/2026", "ELDER X")


def test_prf_dates_print_day_first(cfg, one, tmp_path, monkeypatch):
    monkeypatch.setattr(office, "OUTPUT_DIR", tmp_path)
    template = load_workbook(pay.PRF_TEMPLATE).active
    assert template["G64"].number_format == "mm/dd/yy"            # the template itself is month first
    ws = load_workbook(office.fill_workbook(pay.PRF_TEMPLATE, pay.prf_cells(one, cfg), "prf")).active
    assert ws["G64"].number_format == ws["S64"].number_format == ws["G71"].number_format == "dd/mm/yyyy"
    one.invoice_date = "2026-03-05"
    assert pay.prf_cells(one, cfg)["F33"] == "05/03/2026"


def test_check_page_settings(cfg, one, tmp_path, monkeypatch):
    monkeypatch.setattr(office, "OUTPUT_DIR", tmp_path)
    assert pay.check_page(cfg) == {"top": None, "left": None}       # nothing set: the template's own page
    cfg.set("printing.check_top", "12,5")
    cfg.set("printing.check_left", "3")
    cfg.set("printing.check_orientation", "portrait")
    cfg.set("printing.check_paper", "9")                            # a paper code can be typed directly
    page = pay.check_page(cfg)
    assert page == {"top": 12.5, "left": 3.0, "orientation": "portrait", "paper": 9}
    ws = load_workbook(office.fill_workbook(pay.CHECK_TEMPLATE, pay.check_cells(one), "chk", page=page)).active
    assert ws.page_setup.paperSize == 9 and ws.page_setup.orientation == "portrait"
    assert abs(ws.page_margins.top - 12.5 / 25.4) < 1e-6 and abs(ws.page_margins.left - 3 / 25.4) < 1e-6
    cfg.set("printing.check_top", "abc")
    with pytest.raises(ValueError, match="Top"):
        pay.check_page(cfg)


class Answers(HeadlessBridge):
    """Says No to the 'put the check in' question only."""

    def confirm(self, message, title="Confirm"):
        return title != "Check"


class FakePrinter:
    def __init__(self, mode="print"):
        self.outputs = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def output(self, path, pages=None, printer=""):
        self.outputs.append((Path(path).name, printer))
        return "printed"


def test_check_waits_for_the_paper_and_can_be_skipped(cfg, one, tmp_path, monkeypatch):
    monkeypatch.setattr(pay, "fill_workbook", lambda t, cells, label, sheet=None, page=None: tmp_path / f"{label}.xlsx")
    printers = []
    monkeypatch.setattr(pay, "ExcelPrinter", lambda mode: printers.append(FakePrinter()) or printers[-1])
    req = pay.PaymentRequest(pay.CHECK, [one], pay.Steps(imos=False, log_db=False))
    res = pay.process_payments(TaskContext(Answers()), cfg, None, req)
    assert res[0]["skipped"] == ["Print check"] and res[0]["done"] == ["Print PRF"]
    assert [o[0] for o in printers[0].outputs] == ["prf_ACME SARL.xlsx"]

    cfg.set("printing.check_printer", "Check printer")
    res = pay.process_payments(TaskContext(HeadlessBridge()), cfg, None, req)
    assert res[0]["done"] == ["Print PRF", "Print check"]
    assert printers[1].outputs[1] == ("check_ACME SARL.xlsx", "Check printer")

    cfg.set("printing.mode", "save")                 # nothing to put in when nothing is printed
    assert pay.load_check(TaskContext(Answers()), cfg) is True


def test_test_check_uses_the_check_settings(cfg, tmp_path, monkeypatch):
    monkeypatch.setattr(pay, "fill_workbook", lambda t, cells, label, sheet=None, page=None: tmp_path / f"{label}.xlsx")
    printers = []
    monkeypatch.setattr(pay, "ExcelPrinter", lambda mode: printers.append(FakePrinter()) or printers[-1])
    pay.print_test_check(TaskContext(HeadlessBridge()), cfg)
    assert printers[0].outputs == [("check_BENEFICIAIRE TEST.xlsx", "")]


class FakeOptions:
    def __init__(self, texts):
        self.texts = texts

    def all_inner_texts(self):
        return self.texts


class FakeSelect:
    def __init__(self, texts):
        self.texts, self.chosen = texts, None

    def select_option(self, label=None, index=None, timeout=None):
        if label is not None:
            if label not in self.texts:
                raise TimeoutError("no such option")
            self.chosen = label
        else:
            self.chosen = self.texts[index]

    def locator(self, _css):
        return FakeOptions(self.texts)


def test_imos_account_is_found_by_its_numbers():
    sel = FakeSelect(["Choose", "400-58620 - Other", "400-5862 - Loyer (Support)"])
    pay.choose_account(sel, "400-5862 - Rent (Support)", "400-5862")
    assert sel.chosen == "400-5862 - Loyer (Support)"
    sel = FakeSelect(["400-5862 - Rent (Support)"])
    pay.choose_account(sel, "400-5862 - Rent (Support)", "400-5862")
    assert sel.chosen == "400-5862 - Rent (Support)"
    with pytest.raises(ValueError):
        pay.choose_account(FakeSelect(["000-1111 - X"]), "400-5862 - Rent", "400-5862")


def test_long_account_name_is_optional():
    accounts.bind(lambda: [{"code": "04", "dept_id": "400", "account": "5862", "name": "", "wf_name": "Rent YM"},
                           {"code": "05", "dept_id": "400", "account": "5920", "name": "Charity (Support)",
                            "wf_name": ""}])
    try:
        a, b = accounts.get("04"), accounts.get("05")
        assert a.name == "Rent YM" and a.etransfer_label == "400-5862 - Rent YM" and a.wf_label == "400-5862 Rent YM"
        assert b.wf_label == "400-5920 Charity (Support)"
    finally:
        accounts.bind(None)
