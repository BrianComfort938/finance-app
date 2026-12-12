"""Utility bills: scan Wave for power/water bills, then make PRFs, checks and printouts.

Port of tasks/utility_bill_checker (main.py / test.py / test2.py / PRF.py / payment/*.py).

Pure helpers (cell maps, chunking, optimiser, id formatting, records) are separate from the
parts that need Wave / Excel / a printer so they can be tested on their own.

Data lives in the record store: meters come from the ``apartments`` table, found bills go to
``utility_bills`` (unpaid -> paid / ignored) and every check made goes to ``checks``.
"""
from __future__ import annotations

import csv
import datetime as dt
import os
import re
import textwrap
import time
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Sequence

from .. import DATA_DIR, OUTPUT_DIR, TEMPLATE_DIR
from ..core.office import ExcelPrinter, amount_in_words, render_and_output
from ..core.runner import TaskContext

POWER, WATER = "POWER", "WATER"
VENDORS = {POWER: "COMPAGNIE IVOIRIENNE D'ELECTRICITE", WATER: "SODECI"}   # used when no vendor is set up
VENDOR_KINDS = {POWER: ("CIE", "POWER", "ELECTRICITY"), WATER: ("SODECI", "WATER")}
UTILITY_ACCOUNT = "03"          # journal account for a utility check when the vendor has no default account
BILL_IMAGE_DIR = DATA_DIR / "bill_images"
UTILITY_TEMPLATES = TEMPLATE_DIR / "utility"

WAVE_URL = "https://business.wave.com/"
WAVE_BILLS_URL = "https://business.wave.com/bills"
CHECK_WORDS_WIDTH = 55          # words longer than this are split over two cells on the check


# =============================================================================== data
@dataclass
class Bill:
    apartment: str      # "COCODY/RIVIERA #178"
    amount: int         # XOF
    meter_id: str
    due_date: str       # as shown on the bill, e.g. "12/11/25"
    kind: str = POWER
    apartment_code: str = ""
    record_id: str = ""  # id in the utility_bills table, when it came from / went to the store

    def as_row(self) -> dict:
        return {"apartment": self.apartment, "amount": self.amount, "meter_id": self.meter_id,
                "due_date": self.due_date, "kind": self.kind, "apartment_code": self.apartment_code,
                "record_id": self.record_id}

    @classmethod
    def from_row(cls, row: dict, kind: str | None = None) -> "Bill":
        return cls(apartment=str(row["apartment"]), amount=to_int_amount(row["amount"]),
                   meter_id=str(row["meter_id"]), due_date=str(row.get("due_date", "")),
                   kind=kind or row.get("kind") or POWER, apartment_code=str(row.get("apartment_code") or ""),
                   record_id=str(row.get("record_id") or ""))


@dataclass
class Meter:
    code: str
    name: str
    meter_id: str

    @property
    def label(self) -> str:
        return f"{self.name.upper()} #{self.code}"


def to_int_amount(value: Any) -> int:
    """Amount from a DB value / bill text: 112270, Decimal('112270.00'), '112,270 XOF', '112270.00'."""
    if isinstance(value, bool):
        raise ValueError("Not a valid amount")
    if isinstance(value, int):
        return value
    if isinstance(value, (float, Decimal)):
        return int(round(value))
    text = str(value).strip()
    if re.fullmatch(r"\d+\.\d+", text):
        return int(round(float(text)))
    digits = re.sub(r"\D", "", text)
    if not digits:
        raise ValueError(f"Not a valid amount: {value!r}")
    return int(digits)


def kind_label(kind: str) -> str:
    return "power" if kind == POWER else "water"


# =============================================================================== meters (apartments table)
def meters_from_rows(rows: Iterable[dict], kind: str) -> list[Meter]:
    """Valid, de-duplicated meters from ``apartments`` rows (old ``apartment_utility_information``
    column names are accepted too).

    Power meters must be digits and at least 12 long, water meters digits. Inactive apartments are
    skipped. The legacy code keyed the result by apartment code, so two meters on one code silently
    overwrote each other - here each unique meter is kept.
    """
    cols = ("power_meter", "power_meter_id") if kind == POWER else ("water_meter", "water_meter_id")
    seen: set[str] = set()
    out: list[Meter] = []
    for row in rows:
        if row.get("active") is False:
            continue
        ident = next((row.get(c) for c in cols if row.get(c) not in (None, "")), None)
        if ident is None:
            continue
        ident = str(ident).strip()
        if not ident.isdigit():
            continue
        if kind == POWER and len(ident) < 12:
            continue
        if ident in seen:
            continue
        seen.add(ident)
        name = str(row.get("name") or row.get("appt_name") or "").strip()
        code = str(row.get("code") or row.get("appt_code") or "").strip()
        out.append(Meter(code=code, name=name, meter_id=ident))
    return out


def load_meters(store, kind: str) -> list[Meter]:
    return meters_from_rows(store.list("apartments"), kind)


# =============================================================================== vendors (vendors table)
def vendor_for(store, kind: str) -> tuple[str, str]:
    """(payee name, journal account) for power / water bills, from the ``vendors`` table when set up."""
    name, account = VENDORS[kind], UTILITY_ACCOUNT
    if store is None:
        return name, account
    try:
        wanted = VENDOR_KINDS[kind]
        for v in store.list("vendors"):
            vk = str(v.get("kind") or "").strip().upper()
            if vk in wanted and v.get("name"):
                acct = str(v.get("default_account") or "").strip()
                return str(v["name"]).strip().upper(), (acct.zfill(2) if acct.isdigit() else acct) or account
    except Exception:  # noqa: BLE001 - fall back to the built-in names
        pass
    return name, account


# =============================================================================== stored bills (utility_bills table)
def _kind_key(kind: str) -> str:
    return "power" if kind == POWER else "water"


def _kind_from_key(key: str) -> str:
    return WATER if str(key).lower() == "water" else POWER


def bill_record(b: Bill) -> dict:
    return {"kind": _kind_key(b.kind), "apartment_code": b.apartment_code, "apartment": b.apartment,
            "meter": b.meter_id, "amount": int(b.amount), "due_date": str(b.due_date), "status": "unpaid",
            "found_at": dt.datetime.now().replace(microsecond=0).isoformat()}


def save_bills(store, bills: Sequence[Bill]) -> int:
    """Store bills not seen before (same meter + due date). Returns how many were added.

    An unpaid bill already stored gets its amount refreshed; paid / ignored ones are left alone.
    Each bill gets its ``record_id``."""
    added = 0
    for b in bills:
        hit = store.find_one("utility_bills", meter=b.meter_id, due_date=str(b.due_date))
        if hit:
            b.record_id = hit["id"]
            if hit.get("status") == "unpaid" and int(hit.get("amount") or 0) != int(b.amount):
                store.update("utility_bills", hit["id"], {"amount": int(b.amount)})
            continue
        b.record_id = store.insert("utility_bills", bill_record(b))["id"]
        added += 1
    return added


def load_unpaid_bills(store, kind: str) -> list[Bill]:
    out = []
    for r in store.list("utility_bills", where={"kind": _kind_key(kind), "status": "unpaid"}):
        try:
            out.append(Bill(str(r.get("apartment") or ""), to_int_amount(r.get("amount")), str(r.get("meter") or ""),
                            str(r.get("due_date") or ""), _kind_from_key(r.get("kind")),
                            str(r.get("apartment_code") or ""), r["id"]))
        except ValueError:
            continue
    return out


def _find_record(store, b: Bill) -> dict | None:
    if b.record_id:
        r = store.get("utility_bills", b.record_id)
        if r:
            return r
    return store.find_one("utility_bills", meter=b.meter_id, due_date=str(b.due_date))


def set_bill_status(store, bills: Sequence[Bill], status: str, check_number: str | int | None = None) -> int:
    """Mark stored bills paid / ignored / unpaid (a bill not stored yet is stored first). Returns the count."""
    n = 0
    for b in bills:
        r = _find_record(store, b)
        changes: dict = {"status": status}
        if check_number is not None:
            changes["check_number"] = str(check_number)
        if r is None:
            rec = bill_record(b)
            rec.update(changes)
            b.record_id = store.insert("utility_bills", rec)["id"]
        else:
            store.update("utility_bills", r["id"], changes)
            b.record_id = r["id"]
        n += 1
    return n


def remove_bills(store, bills: Sequence[Bill]) -> int:
    """Stop offering these bills (status 'ignored' - kept for the history, never deleted)."""
    return set_bill_status(store, bills, "ignored")


# =============================================================================== optimiser / quick pay
def closest_subset(bills: Sequence[Bill], target: int) -> tuple[int, list[Bill]]:
    """Pick bills whose total is as close as possible to - but not above - ``target``.

    Subset-sum with a bitset (big int): bit ``s`` of ``reach`` means "total ``s`` is reachable".
    Memory stays small even for a 2 million target (the legacy dict-of-lists copied a list per sum).
    """
    if target <= 0:
        return 0, []
    items = [b for b in bills if 0 < b.amount <= target]
    mask = (1 << (target + 1)) - 1
    reach = 1
    history = []
    for b in items:
        history.append(reach)
        reach |= (reach << b.amount) & mask
    best = reach.bit_length() - 1
    total = best
    chosen: list[Bill] = []
    for i in range(len(items) - 1, -1, -1):
        if (history[i] >> best) & 1:
            continue                      # reachable without item i
        chosen.append(items[i])
        best -= items[i].amount
    chosen.reverse()
    return total, chosen


def format_meter_id(meter_id: str) -> str:
    """9 digits -> 123-456-789, 12 digits -> 123-456-789-012, anything else unchanged."""
    m = str(meter_id).strip()
    if len(m) in (9, 12) and m.isdigit():
        return "-".join(m[i:i + 3] for i in range(0, len(m), 3))
    return m


def quick_pay_lines(bills: Iterable[Bill]) -> list[str]:
    return [f"{format_meter_id(b.meter_id)} | {b.amount}" for b in bills]


def bill_csv_line(bill: Bill) -> str:
    return f"POST-PAID {bill.kind} BILL PAYMENT - {bill.apartment} DATED {bill.due_date}"


def write_bills_csv(path: Path, bills: Iterable[Bill]) -> int:
    """PRF.csv-style export: PRF_LINE, AMOUNT, METER_NUMBER."""
    n = 0
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["PRF_LINE", "AMOUNT", "METER_NUMBER"])
        for b in bills:
            w.writerow([bill_csv_line(b), b.amount, b.meter_id])
            n += 1
    return n


# =============================================================================== documents
def chunk_pairs(bills: Sequence[Bill]) -> list[list[Bill]]:
    """Two bills per PRF / check (the last chunk may hold one)."""
    return [list(bills[i:i + 2]) for i in range(0, len(bills), 2)]


def prf_cells(chunk: Sequence[Bill], kind: str, unit: str, dept: str, account: str,
              vendor: str | None = None, finance_secretary: str = "", president: str = "") -> dict[str, Any]:
    cells: dict[str, Any] = {"I18": vendor or VENDORS[kind]}
    if finance_secretary.strip():
        cells["B70"] = finance_secretary.strip().upper()
    if president.strip():
        cells["H63"] = f"PRESIDENT {president.strip().upper()}"
    for t, b in enumerate(chunk):
        r = 39 + t
        cells[f"B{r}"] = t + 1
        cells[f"C{r}"] = unit
        cells[f"D{r}"] = dept
        cells[f"E{r}"] = account
        cells[f"L{r}"] = f"{kind} BILL PAYMENT FOR {b.apartment}".upper()
        cells[f"S{r}"] = int(b.amount)
    return cells


def info_cells(chunk: Sequence[Bill], kind: str) -> dict[str, Any]:
    cells: dict[str, Any] = {}
    for u, b in enumerate(chunk):
        r = 2 + u
        cells[f"A{r}"] = kind
        cells[f"B{r}"] = b.meter_id
        cells[f"C{r}"] = b.apartment
        cells[f"D{r}"] = b.amount
        cells[f"E{r}"] = b.due_date
    return cells


def check_words(total: int) -> tuple[str, str | None]:
    """Amount in words for the check: one line, or (first, second) when longer than 55 characters."""
    words = amount_in_words(total, suffix="")
    text = words + " francs"
    if len(words) > CHECK_WORDS_WIDTH:
        lines = textwrap.wrap(text, width=CHECK_WORDS_WIDTH)
        return lines[0], " ".join(lines[1:])
    return text, None


def check_cells(total: int, kind: str, date: dt.date | None = None, vendor: str | None = None) -> dict[str, Any]:
    first, second = check_words(total)
    cells: dict[str, Any] = {
        "A1": f"#{int(total):,}#",
        "C1": first,
        "E1": vendor or VENDORS[kind],
        "F1": (date or dt.date.today()).strftime("%d/%m/%Y"),
    }
    if second:
        cells["D1"] = second
    return cells


def _print_check_side(ctx: TaskContext, cfg, printer: ExcelPrinter, template: str, cells: dict, label: str,
                      prompt: str) -> None:
    """Print one side of a utility check on the check printer, after the check is put in (Settings > Printing)."""
    from ..core.printing import paper_code
    from .payments import check_printer
    where = check_printer(cfg) or "the printer"
    if (cfg.get("printing.mode", "print") == "print" and cfg.get("printing.check_pause", True)
            and not ctx.confirm(prompt.format(where=where) + "\n\nNo skips it.", "Check")):
        ctx.warn(f"{label.replace('_', ' ')} not printed.")
        return
    code = paper_code(check_printer(cfg), str(cfg.get("printing.check_paper") or ""))
    render_and_output(cfg, UTILITY_TEMPLATES / template, cells, label, printer,
                      page={"paper": code} if code else None, device=check_printer(cfg))


def check_back_cells(chunk: Sequence[Bill], note: str = "") -> dict[str, Any]:
    cells: dict[str, Any] = {"A3": chunk[0].meter_id}
    if note.strip():
        cells["A1"] = note.strip()
    if len(chunk) > 1:
        cells["A5"] = chunk[1].meter_id
    return cells


def check_description(chunk: Sequence[Bill]) -> str:
    return "POST PAID BILL PAYMENT FOR " + " & ".join(b.apartment for b in chunk)


def check_record(chunk: Sequence[Bill], vendor: str, number: int | str, account: str = UTILITY_ACCOUNT,
                 date: dt.date | None = None) -> dict:
    """The ``checks`` row for one utility check (one line per bill)."""
    return {"check_number": str(number), "date": (date or dt.date.today()).isoformat(), "vendor": vendor,
            "description": check_description(chunk), "amount": sum(int(b.amount) for b in chunk),
            "account_code": account, "payment_type": "utility", "status": "drafted",
            "lines": [{"description": f"{_kind_key(b.kind).upper()} BILL {b.apartment} {b.due_date}".strip(),
                       "amount": int(b.amount), "account": account} for b in chunk]}


# =============================================================================== bill images
def apply_watermark(base_image, text: str, opacity: int = 70):
    """Centre ``text`` in transparent grey over the image (so a pair of bills is labelled)."""
    from PIL import Image, ImageDraw, ImageFont

    img = base_image.convert("RGBA")
    layer = Image.new("RGBA", img.size, (255, 255, 255, 0))
    draw = ImageDraw.Draw(layer)
    try:
        font = ImageFont.truetype("arial.ttf", max(int(img.width / 8), 8))
    except OSError:
        font = ImageFont.load_default()
    bbox = draw.multiline_textbbox((0, 0), text, font=font)
    x = (img.width - (bbox[2] - bbox[0])) / 2
    y = (img.height - (bbox[3] - bbox[1])) / 2
    draw.multiline_text((x, y), text, font=font, fill=(128, 128, 128, opacity), align="center")
    return Image.alpha_composite(img, layer).convert("RGB")


def combine_bill_images(meter_ids: Sequence[str], out_path: Path, orientation: str = "horizontal",
                        image_dir: Path = BILL_IMAGE_DIR) -> Path:
    """One image to print: a single bill as is, or two bills side by side / stacked, each watermarked.

    Legacy bug fixed: in 'horizontal' mode the combined image was never saved, so a stale temp.jpg
    from an earlier run was printed.
    """
    from PIL import Image

    paths = [Path(image_dir) / f"{m}.jpg" for m in meter_ids]
    missing = [p.name for p in paths if not p.exists()]
    if missing:
        raise FileNotFoundError("Bill screenshot not found: " + ", ".join(missing)
                                + ". Run 'Check bills' first so the screenshots exist.")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img1 = Image.open(paths[0])
    if len(paths) == 1:
        img1.convert("RGB").save(out_path)
        return out_path

    img2 = Image.open(paths[1])
    text = f"ID {meter_ids[0]} \n ID {meter_ids[1]}"
    img1, img2 = apply_watermark(img1, text), apply_watermark(img2, text)
    gap = 20
    if orientation == "horizontal":      # side by side, matched height
        ratio = img1.height / img2.height
        img2 = img2.resize((max(int(img2.width * ratio), 1), img1.height))
        canvas = Image.new("RGB", (img1.width + img2.width + gap, max(img1.height, img2.height)), "white")
        canvas.paste(img1, (0, 0))
        canvas.paste(img2, (img1.width + gap, 0))
    else:                                # stacked, matched width
        ratio = img1.width / img2.width
        img2 = img2.resize((img1.width, max(int(img2.height * ratio), 1)))
        canvas = Image.new("RGB", (max(img1.width, img2.width), img1.height + img2.height + gap), "white")
        canvas.paste(img1, (0, 0))
        canvas.paste(img2, (0, img1.height + gap))
    canvas.save(out_path)
    return out_path


def print_image_silently(image_path: Path) -> None:
    """Send an image to the default printer without a dialog (rotated 90 degrees, fitted to the page)."""
    from ..core.printing import print_image
    print_image(image_path, "Bill images", rotate=True)


def _unused_print_image_silently(image_path: Path) -> None:  # pragma: no cover - kept for reference
    import win32print
    import win32ui
    from PIL import Image, ImageWin

    printer = win32print.GetDefaultPrinter()
    dc = win32ui.CreateDC()
    dc.CreatePrinterDC(printer)
    try:
        dc.StartDoc(str(image_path))
        dc.StartPage()
        page_w = dc.GetDeviceCaps(110)   # HORZRES
        page_h = dc.GetDeviceCaps(111)   # VERTRES
        bmp = Image.open(image_path).rotate(90, expand=True)
        ratio = min(page_w / bmp.width, page_h / bmp.height)
        w, h = int(bmp.width * ratio), int(bmp.height * ratio)
        x, y = (page_w - w) // 2, (page_h - h) // 2
        ImageWin.Dib(bmp).draw(dc.GetHandleOutput(), (x, y, x + w, y + h))
        dc.EndPage()
        dc.EndDoc()
    finally:
        dc.DeleteDC()


def print_bill_images(cfg, meter_ids: Sequence[str]) -> str:
    """Build the (combined) bill image and print / open / save it per the printing mode."""
    out = combine_bill_images(meter_ids, OUTPUT_DIR / f"bills_{int(time.time() * 1000)}.jpg")
    mode = cfg.get("printing.mode", "print")
    if mode == "open":
        os.startfile(str(out))  # noqa: S606 - file we just created
        return f"opened {out.name}"
    if mode == "save":
        return f"saved {out}"
    try:
        print_image_silently(out)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"Bill image not printed ({e}): {out}") from e
    try:
        out.unlink()
    except OSError:
        pass
    return "printed bill screenshots"


# =============================================================================== create PRFs, checks
def _ask_check_number(ctx: TaskContext, expected: int, label: str) -> int:
    while True:
        text = ctx.ask(f"Check number for {label}", default=str(expected), title="Check").strip()
        if text.isdigit():
            return int(text)
        ctx.warn("Check number must be digits.")


def create_prf_and_checks(ctx: TaskContext, cfg, bills: Sequence[Bill], kind: str, first_check: int,
                          store=None, printer: ExcelPrinter | None = None) -> list[dict]:
    """For each pair of bills: PRF, bill info sheet, bill screenshots, check, check back - then record the
    check in ``checks`` and mark its bills paid in ``utility_bills``.

    ``first_check`` is the number of the FIRST check that will be printed. Returns one dict per check
    (check number, bills, total).
    """
    if not bills:
        raise ValueError("No bills selected.")
    if kind not in VENDORS:
        raise ValueError(f"Unknown bill kind {kind!r}")
    if store is None:
        raise RuntimeError("Storage is not available.")
    unit = cfg.get("finance.unit_code")
    dept = cfg.get("finance.utility_prf_dept")
    account = cfg.get("finance.utility_prf_account")
    vendor, journal_account = vendor_for(store, kind)

    chunks = chunk_pairs(list(bills))
    results: list[dict] = []
    own_printer = printer is None
    printer = printer or ExcelPrinter(cfg.get("printing.mode", "print"))
    expected = int(first_check)
    try:
        for i, chunk in enumerate(chunks, 1):
            ctx.check_cancelled()
            total = sum(b.amount for b in chunk)
            label = ", ".join(b.apartment for b in chunk)
            ctx.progress(i - 1, len(chunks), f"Check {i} of {len(chunks)}")
            ctx.log(f"[{i}/{len(chunks)}] {label} - {total:,} XOF")

            render_and_output(cfg, UTILITY_TEMPLATES / "prf_template.xlsx",
                              prf_cells(chunk, kind, unit, dept, account, vendor,
                                        cfg.get("mission.finance_secretary") or "",
                                        cfg.get("mission.president") or ""), f"prf_{i}", printer)
            render_and_output(cfg, UTILITY_TEMPLATES / "info.xlsx", info_cells(chunk, kind), f"info_{i}", printer)
            try:
                print_bill_images(cfg, [b.meter_id for b in chunk])
            except FileNotFoundError as e:   # no screenshot (bills loaded from the database) - not fatal
                ctx.warn(str(e))
            _print_check_side(ctx, cfg, printer, "check_template.xlsx", check_cells(total, kind, vendor=vendor),
                              f"check_{i}", f"Put check {i} ({total:,} XOF) in {{where}}, then press Yes to print it.")
            _print_check_side(ctx, cfg, printer, "check-back-template.xlsx",
                              check_back_cells(chunk, cfg.get("finance.check_back_note") or ""), f"checkback_{i}",
                              f"Turn check {i} over and put it back in {{where}}, then press Yes to print the back.")

            number = _ask_check_number(ctx, expected, label)
            expected = number + 1
            try:
                store.insert("checks", check_record(chunk, vendor, number, journal_account))
                set_bill_status(store, chunk, "paid", number)
                ctx.ok(f"Check {number} recorded ({total:,} XOF); its bill(s) are marked paid.")
            except Exception as e:  # noqa: BLE001 - paperwork is already printed; do not abort the run
                ctx.error(f"Check {number} was printed but could NOT be recorded: {e}")
            results.append({"check_number": number, "bills": list(chunk), "total": total})
        ctx.progress(len(chunks), len(chunks), "Done")
    finally:
        if own_printer:
            printer.close()
    return results


# =============================================================================== Wave scanning
@dataclass
class ScanResult:
    bills: list[Bill] = field(default_factory=list)
    paid: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def _wave_type(element, text: str) -> None:
    """Clear (backspace/delete x15) then type - the Wave inputs ignore select-all."""
    from selenium.webdriver.common.keys import Keys
    for _ in range(15):
        element.send_keys(Keys.BACKSPACE)
        element.send_keys(Keys.DELETE)
    element.send_keys(text)


def wave_login(ctx: TaskContext, cfg, driver, kind: str) -> None:
    from ..core.browser import wait_for

    driver.get(WAVE_URL)
    try:
        toggle = wait_for(driver, "/html/body/div/main/form/div/div[1]/div/div", timeout=12)
    except Exception:  # noqa: BLE001 - login form missing: the saved Chrome profile is still signed in
        ctx.log("Wave: already signed in.")
        toggle = None

    if toggle is not None:
        phone = cfg.get("wave.phone") or ctx.ask("Phone", title="Wave")
        pin = cfg.get("wave.pin") or ctx.ask("PIN", title="Wave", secret=True)
        toggle.click()
        wait_for(driver, "/html/body/div[2]/div[3]/ul/li[2]").click()            # Ivory Coast (+225)
        _wave_type(wait_for(driver, "mobile", "id"), phone)
        wait_for(driver, "/html/body/div/main/form/button").click()
        _wave_type(wait_for(driver, "password", "id"), pin)
        wait_for(driver, "/html/body/div/main/form/button").click()
        code = ctx.ask("SMS code", title="Wave")
        _wave_type(wait_for(driver, "mobile", "id"), code.strip())
        wait_for(driver, "/html/body/div/main/form/button").click()
        wait_for(driver, "/html/body/div/div/main/div/div[2]/div/div/table/thead/tr/th[2]", timeout=30)
        ctx.log("Wave: signed in.")

    driver.get(WAVE_BILLS_URL)
    tab = 5 if kind == POWER else 6      # CIE (power) / SODECI (water) bill tab
    wait_for(driver, f"/html/body/div/div/main/div/ul/li[{tab}]/button", timeout=20).click()


def query_meter(driver, meter_id: str, image_path: Path) -> tuple[int, str] | None:
    """Look one meter up. Returns (amount, due date), or None if there is nothing to pay."""
    from selenium.common.exceptions import TimeoutException
    from ..core.browser import wait_for

    ref = wait_for(driver, "client_reference", "id", timeout=15)
    ref.click()
    _wave_type(ref, meter_id)
    wait_for(driver, "/html/body/div/div/main/div/div/div/form/div[2]/button").click()

    try:
        wait_for(driver, "/html/body/div[2]/div[3]/div/div[1]/div/p", timeout=5)
        paid = True                                   # Wave shows a single message when nothing is due
    except TimeoutException:
        paid = False
    if paid:
        try:
            wait_for(driver, "/html/body/div[2]/div[3]/div/div[2]/button").click()
        except Exception:  # noqa: BLE001
            pass
        return None

    panel = wait_for(driver, "/html/body/div[2]/div[3]/div")
    _save_screenshot(panel, image_path)
    due = wait_for(driver, "/html/body/div[2]/div[3]/div/div[1]/div[1]/div/p").text
    amount_text = wait_for(driver, "/html/body/div[2]/div[3]/div/div[1]/div[2]/div/p").text
    wait_for(driver, "/html/body/div[2]/div[3]/div/div[2]/button[1]").click()
    return to_int_amount(amount_text), due


def _save_screenshot(element, path: Path) -> None:
    """Element screenshot saved as a real JPEG (Selenium returns PNG bytes whatever the extension)."""
    import io
    from PIL import Image

    path.parent.mkdir(parents=True, exist_ok=True)
    Image.open(io.BytesIO(element.screenshot_as_png)).convert("RGB").save(path, "JPEG", quality=92)


def scan_bills(ctx: TaskContext, cfg, kind: str, save_to_db: bool = True, store=None) -> ScanResult:
    """Check every apartment's meter on Wave and collect what is owed."""
    from ..core.browser import chrome_driver, safe_quit

    if store is None:
        raise RuntimeError("Storage is not available.")
    meters = load_meters(store, kind)
    if not meters:
        raise RuntimeError(f"No {kind_label(kind)} meters in Apartments.")
    ctx.log(f"{len(meters)} {kind_label(kind)} meters to check.")

    result = ScanResult()
    driver = chrome_driver(cfg, use_profile=True)
    try:
        wave_login(ctx, cfg, driver, kind)
        for i, m in enumerate(meters):
            ctx.check_cancelled()
            ctx.progress(i, len(meters), f"{m.label}")
            try:
                found = query_meter(driver, m.meter_id, BILL_IMAGE_DIR / f"{m.meter_id}.jpg")
                if found is None:
                    result.paid.append(m.label)
                    ctx.log(f"{m.label}: nothing due")
                else:
                    amount, due = found
                    result.bills.append(Bill(m.label, amount, m.meter_id, due, kind, m.code))
                    ctx.log(f"{m.label}: {amount:,} XOF due {due}")
            except Exception as e:  # noqa: BLE001 - keep going with the other apartments
                if ctx.cancelled:
                    raise
                result.failed.append(m.label)
                ctx.error(f"{m.label}: {e}")
                try:
                    driver.get(WAVE_BILLS_URL)
                    from ..core.browser import wait_for
                    wait_for(driver, f"/html/body/div/div/main/div/ul/li[{5 if kind == POWER else 6}]/button",
                             timeout=15).click()
                except Exception:  # noqa: BLE001
                    pass
        ctx.progress(len(meters), len(meters), "Done")
    finally:
        safe_quit(driver)

    if save_to_db and result.bills:
        try:
            added = save_bills(store, result.bills)
            ctx.log(f"{added} new bill(s) stored in Utility bills.")
        except Exception as e:  # noqa: BLE001
            ctx.warn(f"Could not store the bills: {e}")
    ctx.ok(f"{len(result.bills)} bill(s) to pay, {len(result.paid)} up to date, {len(result.failed)} failed.")
    return result
