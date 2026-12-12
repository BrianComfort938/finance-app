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
