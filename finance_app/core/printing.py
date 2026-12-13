"""Silent printing (no preview, no dialog, no visible window) and the 'Printed ...' log line.

* HTML pages: rendered to PDF by a headless Chrome, then printed page by page.
* PDF / images: drawn straight onto the default printer through Windows GDI.
* Every successful print calls ``announce`` -> the app shows it in the activity log.
"""
from __future__ import annotations

import base64
import io
import logging
import time
from pathlib import Path
from typing import Callable

log = logging.getLogger("finance_app")
_sink: Callable[[str], None] | None = None


def set_sink(fn: Callable[[str], None] | None) -> None:
    """The app registers a function that writes to its activity log."""
    global _sink
    _sink = fn


def announce(message: str) -> None:
    log.info(message)
    if _sink:
        try:
            _sink(message)
        except Exception:  # noqa: BLE001
            pass


def default_printer() -> str:
    try:
        import win32print
        return win32print.GetDefaultPrinter()
    except Exception:  # noqa: BLE001
        return "the default printer"


def list_printers() -> list[str]:
    """Names of the printers installed on this computer ([] when they cannot be read)."""
    try:
        import win32print
        flags = win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS
        return sorted({p[2] for p in win32print.EnumPrinters(flags)}, key=str.lower)
    except Exception:  # noqa: BLE001
        return []


def paper_sizes(printer: str = "") -> list[tuple[int, str]]:
    """[(Windows paper code, name)] the printer offers, e.g. (9, 'A4'). [] when it cannot be read."""
    try:
        import win32print
        name = printer or win32print.GetDefaultPrinter()
        h = win32print.OpenPrinter(name)
        try:
            port = win32print.GetPrinter(h, 2)["pPortName"]
        finally:
            win32print.ClosePrinter(h)
        codes = win32print.DeviceCapabilities(name, port, 2)     # DC_PAPERS
        names = win32print.DeviceCapabilities(name, port, 16)    # DC_PAPERNAMES
        return [(int(c), str(n).split("\x00", 1)[0].strip()) for c, n in zip(codes, names)]
    except Exception:  # noqa: BLE001
        return []


def paper_code(printer: str, paper: str) -> int | None:
    """The code of a paper size by its name (or a number typed directly)."""
    paper = (paper or "").strip()
    if not paper:
        return None
    if paper.isdigit():
        return int(paper)
    for code, name in paper_sizes(printer):
        if name.lower() == paper.lower():
            return code
    return None


DM_ORIENTATION, DM_PAPERSIZE, DM_PAPERLENGTH, DM_PAPERWIDTH, DM_DEFAULTSOURCE = 0x1, 0x2, 0x4, 0x8, 0x200
DMPAPER_USER, DMBIN_MANUAL = 256, 4
_HAND_FED = ("manual", "manuel", "bypass", "by-pass", "multi", "mp ", "mpt", "slot", "hand", "priority", "special")


def paper_trays(printer: str = "") -> list[tuple[int, str]]:
    """[(Windows tray code, name)] the printer offers, e.g. (4, 'Manual Feed'). [] when they cannot be read."""
    try:
        import win32print
        name = printer or win32print.GetDefaultPrinter()
        h = win32print.OpenPrinter(name)
        try:
            port = win32print.GetPrinter(h, 2)["pPortName"]
        finally:
            win32print.ClosePrinter(h)
        codes = win32print.DeviceCapabilities(name, port, 6)     # DC_BINS
        names = win32print.DeviceCapabilities(name, port, 12)    # DC_BINNAMES
        return [(int(c), str(n).split("\x00", 1)[0].strip()) for c, n in zip(codes, names)]
    except Exception:  # noqa: BLE001
        return []


def choose_tray(printer: str, wanted: str = "", trays: list[tuple[int, str]] | None = None) -> tuple[int | None, str]:
    """The tray for checks: the one named in settings, else the hand-fed slot (manual / bypass /
    multi-purpose), else the second tray. (None, '') = let the printer choose."""
    trays = paper_trays(printer) if trays is None else trays
    wanted = (wanted or "").strip()
    if wanted:
        for code, name in trays:
            if name.lower() == wanted.lower():
                return code, name
        return (int(wanted), wanted) if wanted.isdigit() else (None, "")
    for code, name in trays:
        if any(word in f"{name.lower()} " for word in _HAND_FED):
            return code, name
    for code, name in trays:
        if code == DMBIN_MANUAL:
            return code, name
    if len(trays) >= 2:
        return trays[1]
    return None, ""


def shift(image, right_mm: float, down_mm: float, dpi: int):
    """The same picture moved right/down (negative = left/up) on a white page of the same size."""
    from PIL import Image
    dx, dy = round(right_mm / 25.4 * dpi), round(down_mm / 25.4 * dpi)
    if not dx and not dy:
        return image
    page = Image.new("RGB", image.size, "white")
    page.paste(image, (dx, dy))
    return page


def print_on_paper(image, title: str, *, dpi: int, printer: str = "", size_mm: tuple[float, float] = (175, 80),
                   paper: str = "", tray: str = "", flip: bool = False, output_file: str = "") -> dict:
    """Print a picture at its real size (``dpi``) on a small sheet such as a check, fed short edge first.

    The paper is the check size (``size_mm``), or a paper the printer knows by name (``paper``), taken from
    ``tray`` (see ``choose_tray``). A wide picture is turned to stand on the sheet; ``flip`` turns it 180
    degrees if it comes out upside down. Returns {printer, paper, tray, warnings}."""
    import win32con
    import win32gui
    import win32print
    import win32ui
    from PIL import ImageWin

    name = printer or win32print.GetDefaultPrinter()
    warnings: list[str] = []
    img = image.convert("RGB")
    if img.width > img.height:
        img = img.rotate(90, expand=True)
    if flip:
        img = img.rotate(180)
    short, long_ = sorted(float(v) for v in size_mm)
    h = win32print.OpenPrinter(name)
    try:
        dm = win32print.GetPrinter(h, 2)["pDevMode"]
        if dm is None:
            raise RuntimeError(f"Cannot read the settings of {name}.")
        code = paper_code(name, paper) if paper else None
        if paper and code is None:
            warnings.append(f"{name} has no paper '{paper}'; the check size is used.")
        if code:
            dm.PaperSize = code
            dm.Fields |= DM_PAPERSIZE
        else:
            dm.PaperSize = DMPAPER_USER
            dm.PaperWidth, dm.PaperLength = round(short * 10), round(long_ * 10)
            dm.Fields |= DM_PAPERSIZE | DM_PAPERWIDTH | DM_PAPERLENGTH
        dm.Orientation = 1
        dm.Fields |= DM_ORIENTATION
        bin_code, bin_name = choose_tray(name, tray)
        if tray and bin_code is None:
            warnings.append(f"{name} has no tray '{tray}'; the printer chooses.")
        if bin_code is not None:
            dm.DefaultSource = bin_code
            dm.Fields |= DM_DEFAULTSOURCE
        win32print.DocumentProperties(0, h, name, dm, dm, win32con.DM_IN_BUFFER | win32con.DM_OUT_BUFFER)
    finally:
        win32print.ClosePrinter(h)
    dc = win32ui.CreateDCFromHandle(win32gui.CreateDC("WINSPOOL", name, dm))
    try:
        dpx, dpy = dc.GetDeviceCaps(88), dc.GetDeviceCaps(90)              # LOGPIXELSX / Y
        offx, offy = dc.GetDeviceCaps(112), dc.GetDeviceCaps(113)          # PHYSICALOFFSETX / Y
        sheet = (dc.GetDeviceCaps(110) / dpx * 25.4, dc.GetDeviceCaps(111) / dpy * 25.4)  # PHYSICALWIDTH / HEIGHT
        if not code and (abs(sheet[0] - short) > 3 or abs(sheet[1] - long_) > 3):
            warnings.append(f"{name} did not take the check size ({short:g} x {long_:g} mm) and used "
                            f"{sheet[0]:.0f} x {sheet[1]:.0f} mm. Choose the check's Paper in Settings > Printing.")
        w, ht = round(img.width * dpx / dpi), round(img.height * dpy / dpi)
        dc.StartDoc(title[:120] or "Check", output_file or None)
        dc.StartPage()
        ImageWin.Dib(img).draw(dc.GetHandleOutput(), (-offx, -offy, w - offx, ht - offy))
        dc.EndPage()
        dc.EndDoc()
    finally:
        dc.DeleteDC()
    paper_text = paper if code else f"{short:g} x {long_:g} mm"
    announce(f"Printed {title} on {name} ({paper_text}, {bin_name or 'tray chosen by the printer'})")
    return {"printer": name, "paper": paper_text, "tray": bin_name, "warnings": warnings,
            "sheet_mm": tuple(round(v) for v in sheet)}


def _gdi_print(images, title: str, rotate: bool = False) -> str:
    """Draw PIL images (one per page) on the default printer, fitted and centred."""
    import win32print
    import win32ui
    from PIL import ImageWin

    printer = win32print.GetDefaultPrinter()
    dc = win32ui.CreateDC()
    dc.CreatePrinterDC(printer)
    try:
        dc.StartDoc(title[:120] or "Finance App")
        page_w, page_h = dc.GetDeviceCaps(110), dc.GetDeviceCaps(111)   # HORZRES, VERTRES
        for img in images:
            if rotate:
                img = img.rotate(90, expand=True)
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            dc.StartPage()
            ratio = min(page_w / img.width, page_h / img.height)
            w, h = int(img.width * ratio), int(img.height * ratio)
            x, y = (page_w - w) // 2, (page_h - h) // 2
            ImageWin.Dib(img).draw(dc.GetHandleOutput(), (x, y, x + w, y + h))
            dc.EndPage()
        dc.EndDoc()
    finally:
        dc.DeleteDC()
    return printer


def print_image(path: Path, title: str = "", rotate: bool = False) -> str:
    from PIL import Image
    with Image.open(path) as img:
        printer = _gdi_print([img.copy()], title or Path(path).stem, rotate=rotate)
    announce(f"Printed {title or Path(path).stem} on {printer}")
    return printer


def print_pdf(pdf: bytes, title: str, dpi: int = 200) -> str:
    """Print every page of a PDF silently."""
    import fitz
    from PIL import Image

    pages = []
    doc = fitz.open(stream=pdf, filetype="pdf")
    try:
        zoom = dpi / 72
        for page in doc:
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            pages.append(Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB"))
    finally:
        doc.close()
    if not pages:
        raise RuntimeError("Nothing to print.")
    printer = _gdi_print(pages, title)
    announce(f"Printed {title} on {printer} ({len(pages)} page{'s' if len(pages) > 1 else ''})")
    return printer


def html_to_pdf(cfg, html_path: Path) -> bytes:
    """Render a local HTML file to PDF with a headless Chrome (nothing is shown on screen)."""
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.chrome.service import Service
    from selenium.webdriver.common.print_page_options import PrintOptions

    opts = Options()
    opts.add_argument("--headless=new")
    opts.add_argument("--log-level=3")
    opts.add_experimental_option("excludeSwitches", ["enable-logging"])
    exe = cfg.get("browser.chromedriver") if cfg is not None else ""
    service = Service(exe, log_output="NUL") if exe and Path(exe).exists() else Service(log_output="NUL")
    driver = webdriver.Chrome(service=service, options=opts)
    try:
        driver.get(Path(html_path).resolve().as_uri())
        time.sleep(0.8)
        po = PrintOptions()
        po.background = True
        po.page_width, po.page_height = 21.0, 29.7      # A4, cm
        po.margin_top = po.margin_bottom = po.margin_left = po.margin_right = 0
        return base64.b64decode(driver.print_page(po))
    finally:
        try:
            driver.quit()
        except Exception:  # noqa: BLE001
            pass


def print_html(cfg, html_path: Path, title: str) -> str:
    return print_pdf(html_to_pdf(cfg, html_path), title)
