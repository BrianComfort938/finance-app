"""Names and constants printed on forms come from settings (the templates carry none)."""
import openpyxl

from finance_app.core.config import Config
from finance_app.tasks import payments as pay
from finance_app.tasks import utilities as U


def _cfg(tmp_path):
    c = Config(path=tmp_path / "c.json", use_keyring=False)
    c.set("mission.president", "Jean Kouassi")
    c.set("mission.finance_secretary", "Elder Test")
    return c


def test_payment_prf_names(tmp_path):
    c = _cfg(tmp_path)
    p = pay.Payment(beneficiary="SODECI", invoice_date="01/01/2026", requester="X",
                    lines=[pay.Line("WATER", 1000, "03")])
    cells = pay.prf_cells(p, c)
    assert cells["H63"] == "PRESIDENT JEAN KOUASSI" and cells["B70"] == "ELDER TEST"


def test_utility_prf_and_check_back(tmp_path):
    bills = [U.Bill(apartment="A #1", amount=1000, meter_id="123456789012", due_date="01/01/26")]
    cells = U.prf_cells(bills, U.POWER, "IVC01", "1389400", "5868", None, "Elder Test", "Jean Kouassi")
    assert cells["B70"] == "ELDER TEST" and cells["H63"] == "PRESIDENT JEAN KOUASSI"
    assert U.check_back_cells(bills, "0500000000")["A1"] == "0500000000"
    assert "A1" not in U.check_back_cells(bills)


def test_templates_carry_no_names():
    for path, sheet, refs in (
        ("templates/payment/prf_template.xlsx", "Payment Request", ["H63", "B70", "I18"]),
        ("templates/utility/prf_template.xlsx", "Payment Request", ["H63", "B70", "B63", "I18"]),
        ("templates/working_fund/prf_template.xlsx", "Payment Request", ["H67", "B67", "B74", "I18"]),
    ):
        ws = openpyxl.load_workbook(path)[sheet]
        assert all(ws[r].value in (None, "") for r in refs), path
