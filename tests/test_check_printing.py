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


def test_check_settings_and_cutting_the_check_out():
    from PIL import Image
    c = Config(path=Path("unused.json"), use_keyring=False)
    s = pay.check_settings(c)
    assert s["size"] == (175.0, 80.0) and s["right"] == 0 and s["down"] == 0 and not s["flip"]
    c.set("printing.check_width", "80")             # either way round
    c.set("printing.check_height", "175")
    c.set("printing.check_left", "-2,5")            # offsets may be negative
    c.set("printing.check_top", "3")
    s = pay.check_settings(c)
    assert s["size"] == (175.0, 80.0) and s["right"] == -2.5 and s["down"] == 3.0
    c.set("printing.check_width", "-1")
    with pytest.raises(ValueError, match="Width"):
        pay.check_settings(c)
    wide = Image.new("RGB", (3300, 2550), "white")   # a landscape page drawn at 300 dpi
    assert pay.cut_check(wide, (175, 80)).size == (2067, 945)
    tall = Image.new("RGB", (2550, 3300), "white")
    assert pay.cut_check(tall, (175, 80)).size == (945, 2067)


def test_tray_choice():
    from finance_app.core.printing import choose_tray
    trays = [(7, "Automatically Select"), (1, "Tray 1"), (15, "Tray 2"), (4, "Manual Feed")]
    assert choose_tray("", trays=trays) == (4, "Manual Feed")                 # the hand-fed slot first
    assert choose_tray("", trays=[(7, "Auto"), (1, "Cassette 1"), (2, "Cassette 2")]) == (1, "Cassette 1")
    assert choose_tray("", "tray 2", trays=trays) == (15, "Tray 2")           # as chosen in settings
    assert choose_tray("", "260", trays=trays) == (260, "260")
    assert choose_tray("", "Nope", trays=trays) == (None, "")
    assert choose_tray("", trays=[]) == (None, "")


def test_shift_moves_the_picture():
    from PIL import Image
    from finance_app.core.printing import shift
    img = Image.new("RGB", (300, 200), "white")
    img.putpixel((0, 0), (0, 0, 0))
    moved = shift(img, 25.4, 25.4, 100)                  # one inch right and down at 100 dpi
    assert moved.size == img.size and moved.getpixel((100, 100)) == (0, 0, 0)
    assert shift(img, 0, 0, 100) is img


def test_print_on_paper_through_windows(tmp_path):
    """A real print job into a file (Microsoft Print to PDF), which cannot take a check-sized paper."""
    from PIL import Image
    from finance_app.core import printing
    if "Microsoft Print to PDF" not in printing.list_printers():
        pytest.skip("no Microsoft Print to PDF")
    pic = Image.new("RGB", (2067, 945), "white")
    out = tmp_path / "check.pdf"
    res = printing.print_on_paper(pic, "check", dpi=300, printer="Microsoft Print to PDF", output_file=str(out))
    assert out.exists() and out.stat().st_size > 0
    assert res["paper"] == "80 x 175 mm" and any("did not take the check size" in w for w in res["warnings"])
    res = printing.print_on_paper(pic, "check", dpi=300, printer="Microsoft Print to PDF", paper="Letter",
                                  output_file=str(tmp_path / "letter.pdf"))
    assert res["paper"] == "Letter" and res["warnings"] == []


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
    sent = []
    monkeypatch.setattr(pay, "output_check", lambda ctx, cfg, excel, path, label: sent.append(path.name) or "printed")
    printers = []
    monkeypatch.setattr(pay, "ExcelPrinter", lambda mode: printers.append(FakePrinter()) or printers[-1])
    req = pay.PaymentRequest(pay.CHECK, [one], pay.Steps(imos=False, log_db=False))
    res = pay.process_payments(TaskContext(Answers()), cfg, None, req)
    assert res[0]["skipped"] == ["Print check"] and res[0]["done"] == ["Print PRF"]
    assert [o[0] for o in printers[0].outputs] == ["prf_ACME SARL.xlsx"]

    res = pay.process_payments(TaskContext(HeadlessBridge()), cfg, None, req)
    assert res[0]["done"] == ["Print PRF", "Print check"]
    assert [o[0] for o in printers[1].outputs] == ["prf_ACME SARL.xlsx"]   # the PRF goes through Excel...
    assert sent == ["check_ACME SARL.xlsx"]                                 # ...the check straight to the printer

    cfg.set("printing.mode", "save")                 # nothing to put in when nothing is printed
    assert pay.load_check(TaskContext(Answers()), cfg) is True


def test_test_check_uses_the_check_path(cfg, tmp_path, monkeypatch):
    filled = []
    monkeypatch.setattr(pay, "fill_workbook",
                        lambda t, cells, label, sheet=None, page=None: filled.append(page) or tmp_path / f"{label}.xlsx")
    sent = []
    monkeypatch.setattr(pay, "output_check", lambda ctx, cfg, excel, path, label: sent.append(path.name) or "printed")
    monkeypatch.setattr(pay, "ExcelPrinter", lambda mode: FakePrinter())
    pay.print_test_check(TaskContext(HeadlessBridge()), cfg)
    assert sent == ["check_BENEFICIAIRE TEST.xlsx"] and filled == [{"paper": pay.A4}]


class FakeOptions:
    def __init__(self, texts):
        self.texts = texts

    def all_inner_texts(self):
        return self.texts

    def nth(self, _i):
        return self

    def wait_for(self, **_):
        pass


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
    sel = FakeSelect(["1389 400 5862 Rent", "1389 000 1104 SGBCI Operating Account"])
    pay.choose_account(sel, "1389 000 1104", "1389 000 1104")       # the bank: its number is enough
    assert sel.chosen == "1389 000 1104 SGBCI Operating Account"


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
