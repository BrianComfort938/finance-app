"""Excel template filling + printing, and amount formatting helpers.

Printing uses Excel through xlwings (Excel must be installed). The printing mode is a setting:
  print - send page 1 straight to the default printer (what the old scripts did)
  open  - open the filled workbook in Excel so it can be reviewed / adjusted / printed by hand
  save  - only save the filled workbook in data/output (handy for testing with no printer)
"""
from __future__ import annotations

import datetime as dt
import os
import re
import time
from pathlib import Path
from typing import Any, Mapping

from .. import OUTPUT_DIR


# --------------------------------------------------------------------------- numbers / dates
def parse_amount(value: Any) -> int:
    """'12 500', '12,500 XOF', 12500.0 -> 12500. Raises ValueError for junk or negatives."""
    if isinstance(value, (int, float)):
        n = int(round(value))
    else:
        digits = re.sub(r"[^\d]", "", str(value))
        if not digits:
            raise ValueError(f"Not a valid amount: {value!r}")
        n = int(digits)
    if n < 0:
        raise ValueError("Amount cannot be negative")
    return n


def fmt_amount(n: Any) -> str:
    return f"{int(n):,}"


def amount_in_words(n: int, suffix: str = " francs", lang: str = "fr") -> str:
    """Amount in words for a check, e.g. 'Mille deux cent trente-quatre francs'."""
    from num2words import num2words
    return num2words(int(n), lang=lang).capitalize() + suffix


def today_dmy() -> str:
    return dt.date.today().strftime("%d/%m/%Y")


def parse_dmy(text: str) -> dt.date:
    """'25/12/2026' -> date. Also accepts '2026-12-25'."""
    text = text.strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Date '{text}' is not valid. Use dd/mm/yyyy.")


# --------------------------------------------------------------------------- workbooks
def _safe_name(label: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", label).strip("_") or "document"


def fill_workbook(template: Path, cells: Mapping[str, Any], label: str = "document",
                  sheet: str | None = None) -> Path:
    """Copy ``template`` into data/output with ``cells`` ({'B1': value}) filled in. Returns the new path."""
    from openpyxl import load_workbook

    if not Path(template).exists():
        raise FileNotFoundError(f"Template not found: {template}")
    wb = load_workbook(template)
    ws = wb[sheet] if sheet else wb.active
    for ref, value in cells.items():
        ws[ref] = value
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    out = OUTPUT_DIR / f"{stamp}_{_safe_name(label)}.xlsx"
    wb.save(out)
    wb.close()
    return out


class ExcelPrinter:
    """Re-usable Excel instance for printing several workbooks (opening Excel is slow).

    ``with ExcelPrinter(mode) as p: p.output(path)``
    """

    def __init__(self, mode: str = "print", delete_after_print: bool = True):
        self.mode = mode
        self.delete_after_print = delete_after_print
        self._app = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _excel(self):
        if self._app is None:
            import xlwings as xw
            self._app = xw.App(visible=False, add_book=False)
            self._app.display_alerts = False
        return self._app

    def close(self):
        if self._app is not None:
            try:
                self._app.quit()
            except Exception:
                pass
            self._app = None

    def output(self, path: Path, pages: tuple[int, int] | None = (1, 1)) -> str:
        """Print / open / keep ``path`` according to the mode. Returns a short description."""
        path = Path(path)
        if self.mode == "open":
            os.startfile(str(path))  # noqa: S606 - local file the app just created
            return f"opened {path.name}"
        if self.mode == "save":
            return f"saved {path}"
        try:
            app = self._excel()
            wb = app.books.open(str(path))
            try:
                if pages:
                    wb.api.PrintOut(From=pages[0], To=pages[1])
                else:
                    wb.api.PrintOut()
                time.sleep(0.5)  # let the spooler take the job before Excel closes it
            finally:
                wb.close()
        except Exception as e:
            raise RuntimeError(
                f"Could not print through Excel ({e}). Is Excel installed and a default printer set? "
                f"The filled form was kept at {path}"
            ) from e
        from .printing import announce, default_printer
        label = path.stem.split("_", 3)[-1].replace("_", " ")
        announce(f"Printed {label} on {default_printer()}")
        if self.delete_after_print:
            try:
                path.unlink()
            except OSError:
                pass
        return f"printed {path.name}"


def render_and_output(cfg, template: Path, cells: Mapping[str, Any], label: str,
                      printer: ExcelPrinter | None = None, pages: tuple[int, int] | None = (1, 1),
                      sheet: str | None = None) -> str:
    """Fill ``template`` and print/open/save it per the printing mode setting."""
    path = fill_workbook(template, cells, label, sheet)
    if printer is not None:
        return printer.output(path, pages)
    with ExcelPrinter(cfg.get("printing.mode", "print")) as p:
        return p.output(path, pages)
