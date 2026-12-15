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
from dataclasses import dataclass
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


_US_DATE = re.compile(r"(?<![a-z])m{1,2}[/.-]d{1,2}[/.-]y{2,4}", re.I)


def day_first_dates(ws) -> int:
    """Show month-first date cells (e.g. =TODAY() formatted mm/dd/yy) as dd/mm/yyyy. Returns how many."""
    n = 0
    for row in ws.iter_rows():
        for c in row:
            fmt = c.number_format or ""
            if _US_DATE.search(fmt.replace("\\", "")):
                c.number_format = "dd/mm/yyyy"
                n += 1
    return n


@dataclass(frozen=True)
class Styled:
    """A cell value with its own look, for ``fill_workbook``: ``{"F1": Styled("N° 12", size=20, bold=True)}``.
    ``row_height`` (points) and ``col_width`` (characters) make room for a big font; text that is still
    too wide shrinks to fit the cell."""
    value: Any
    size: float | None = None
    bold: bool = False
    align: str = "right"
    row_height: float | None = None
    col_width: float | None = None


def _put(ws, ref: str, value: Any) -> None:
    if not isinstance(value, Styled):
        ws[ref] = value
        return
    from copy import copy
    from openpyxl.styles import Alignment

    cell = ws[ref]
    cell.value = value.value
    font = copy(cell.font)
    font.b = value.bold or font.b
    if value.size:
        font.sz = value.size
    cell.font = font
    cell.alignment = Alignment(horizontal=value.align, vertical="center", shrink_to_fit=True)
    if value.row_height:
        dim = ws.row_dimensions[cell.row]
        dim.height = max(float(dim.height or 15), float(value.row_height))
    if value.col_width:
        col = ws.column_dimensions[cell.column_letter]
        col.width = max(float(col.width or 8.43), float(value.col_width))


def apply_page(ws, page: Mapping[str, Any] | None) -> None:
    """Override the template's page setup: paper (Windows paper code), orientation, top/left margin in mm."""
    if not page:
        return
    if page.get("paper"):
        ws.page_setup.paperSize = int(page["paper"])
    if page.get("orientation") in ("portrait", "landscape"):
        ws.page_setup.orientation = page["orientation"]
    if page.get("top") is not None:
        ws.page_margins.top = float(page["top"]) / 25.4
    if page.get("left") is not None:
        ws.page_margins.left = float(page["left"]) / 25.4


def fill_workbook(template: Path, cells: Mapping[str, Any], label: str = "document",
                  sheet: str | None = None, page: Mapping[str, Any] | None = None) -> Path:
    """Copy ``template`` into data/output with ``cells`` ({'B1': value}) filled in. Returns the new path.
    Dates show day first, and ``page`` (see ``apply_page``) changes the paper and margins."""
    from openpyxl import load_workbook

    if not Path(template).exists():
        raise FileNotFoundError(f"Template not found: {template}")
    wb = load_workbook(template)
    ws = wb[sheet] if sheet else wb.active
    for ref, value in cells.items():
        _put(ws, ref, value)
    day_first_dates(ws)
    apply_page(ws, page)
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

    def output(self, path: Path, pages: tuple[int, int] | None = (1, 1), printer: str = "") -> str:
        """Print / open / keep ``path`` according to the mode. Returns a short description.
        ``printer``: send it to this printer instead of the default one."""
        path = Path(path)
        if self.mode == "open":
            os.startfile(str(path))  # noqa: S606 - local file the app just created
            return f"opened {path.name}"
        if self.mode == "save":
            return f"saved {path}"
        try:
            app = self._excel()
            wb = app.books.open(str(path))
            previous = None
            try:
                if printer:
                    previous = app.api.ActivePrinter
                    _set_active_printer(app, printer)
                if pages:
                    wb.api.PrintOut(From=pages[0], To=pages[1])
                else:
                    wb.api.PrintOut()
                time.sleep(0.5)  # let the spooler take the job before Excel closes it
            finally:
                if previous:
                    try:
                        app.api.ActivePrinter = previous
                    except Exception:  # noqa: BLE001
                        pass
                wb.close()
        except Exception as e:
            raise RuntimeError(
                f"Could not print through Excel ({e}). Is Excel installed and a default printer set? "
                f"The filled form was kept at {path}"
            ) from e
        from .printing import announce, default_printer
        label = path.stem.split("_", 3)[-1].replace("_", " ")
        announce(f"Printed {label} on {printer or default_printer()}")
        if self.delete_after_print:
            try:
                path.unlink()
            except OSError:
                pass
        return f"printed {path.name}"


def page_image(printer: "ExcelPrinter", path: Path, dpi: int = 300):
    """The first printed page of a workbook as a picture (Excel lays it out, exactly as it would print it)."""
    import io

    import fitz
    from PIL import Image

    path = Path(path)
    pdf = path.with_suffix(".pdf")
    app = printer._excel()
    wb = app.books.open(str(path))
    try:
        wb.api.ActiveSheet.ExportAsFixedFormat(Type=0, Filename=str(pdf), IgnorePrintAreas=False,
                                               OpenAfterPublish=False)
    finally:
        wb.close()
    try:
        doc = fitz.open(str(pdf))
        try:
            pix = doc[0].get_pixmap(matrix=fitz.Matrix(dpi / 72, dpi / 72), alpha=False)
            return Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        finally:
            doc.close()
    finally:
        for f in (pdf, path) if printer.delete_after_print else (pdf,):
            try:
                f.unlink()
            except OSError:
                pass


def _set_active_printer(app, name: str) -> None:
    """Excel wants 'Printer on NeXX:'; try the plain name first, then the ports."""
    try:
        app.api.ActivePrinter = name
        return
    except Exception:  # noqa: BLE001
        pass
    for i in range(100):
        try:
            app.api.ActivePrinter = f"{name} on Ne{i:02d}:"
            return
        except Exception:  # noqa: BLE001
            continue
    raise RuntimeError(f"Printer '{name}' was not found.")


def render_and_output(cfg, template: Path, cells: Mapping[str, Any], label: str,
                      printer: ExcelPrinter | None = None, pages: tuple[int, int] | None = (1, 1),
                      sheet: str | None = None, page: Mapping[str, Any] | None = None, device: str = "") -> str:
    """Fill ``template`` and print/open/save it per the printing mode setting.
    ``page``: paper/margins override (``apply_page``); ``device``: a printer other than the default one."""
    path = fill_workbook(template, cells, label, sheet, page)
    if printer is not None:
        return printer.output(path, pages, printer=device)
    with ExcelPrinter(cfg.get("printing.mode", "print")) as p:
        return p.output(path, pages, printer=device)
