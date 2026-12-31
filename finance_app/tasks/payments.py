"""Payment processor: checks, e-transfers and new-apartment payments.

Port of tasks/payment_processer/attain_check_information.py.

Everything here is GUI-free. Task functions take a ``TaskContext`` first; pure helpers
(cell mappings, validation, records) are unit-tested in tests/test_payments.py.
Checks are recorded in the ``checks`` table of the record store (one row per check, lines as json).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

import datetime as dt

from .. import TEMPLATE_DIR
from ..core import accounts
from ..core.office import (ExcelPrinter, amount_in_words, fmt_amount, fill_workbook, parse_dmy,
                           today_dmy)
from ..core.runner import TaskCancelled, TaskContext
from . import imos

PAYMENT_URL = "https://imos.churchofjesuschrist.org/payment-creation/one-time/"
JOURNAL_URL = imos.JOURNAL_URL
JOURNAL_LIST_URL = imos.JOURNAL_LIST_URL

PRF_TEMPLATE = TEMPLATE_DIR / "payment" / "prf_template.xlsx"
CHECK_TEMPLATE = TEMPLATE_DIR / "payment" / "check_template.xlsx"

PRF_FIRST_ROW = 39
MAX_LINES = 20            # rows 39..58 on the PRF template
DB_TEXT_LIMIT = 45        # legacy truncated beneficiary / description to 45 characters
ETRANSFER_DESC_LIMIT = imos.LINE_TEXT_LIMIT  # maxlength of an IMOS line description (journal and e-payment)

CHECK, ETRANSFER, APARTMENT = "check", "etransfer", "apartment"
PRF_METHODS = {CHECK: "Check", ETRANSFER: "EFT"}       # the Payment Method box of the PRF
KIND_LABELS = {CHECK: "Check", ETRANSFER: "E-transfer", APARTMENT: "Apartment"}


# =============================================================================== data model
@dataclass
class Line:
    description: str
    amount: int
    account: str  # two digit code from core.accounts; "" = pick it by hand in IMOS


@dataclass
class Payment:
    beneficiary: str
    lines: list[Line]
    invoice_date: str = ""    # dd/mm/yyyy, the date on the vendor's invoice; "" leaves the box on the PRF empty
    requester: str = ""
    method: str = CHECK       # check | etransfer: printed in the Payment Method box of the PRF
    date: str = field(default_factory=today_dmy)   # dd/mm/yyyy, the day of the payment (check record)

    @property
    def total(self) -> int:
        return sum(int(l.amount) for l in self.lines)


@dataclass
class Steps:
    print_prf: bool = True
    print_check: bool = True
    log_db: bool = True
    imos: bool = False        # journal entry (checks) / e-transfer form (e-transfers) on IMOS


@dataclass
class PaymentRequest:
    kind: str
    payments: list[Payment]
    steps: Steps


# =============================================================================== builders
def build_apartment_payments(landlord: str, apartment: str, monthly_rent: int, months_rent: int,
                             months_deposit: int, invoice_date: str, requester: str,
                             agency: str | None = None, include_agency: bool = True) -> list[Payment]:
    """First check: rent + security deposit to the landlord. Second check: one month agency fee."""
    if monthly_rent <= 0:
        raise ValueError("Rent must be more than zero.")
    if months_rent < 1:
        raise ValueError("Rent months must be at least 1.")
    if months_deposit < 0:
        raise ValueError("Deposit months cannot be negative.")
    apt = apartment.strip().upper()
    lines = [Line(f"{months_rent} MONTHS RENT NEW {apt} APT", int(monthly_rent) * int(months_rent), "04")]
    if months_deposit > 0:
        lines.append(Line(f"SECURITY DEPOSIT NEW {apt} APT", int(monthly_rent) * int(months_deposit), "52"))
    payments = [Payment(landlord.strip().upper(), lines, invoice_date, requester)]
    if include_agency:
        payee = (agency or "").strip().upper() or landlord.strip().upper()
        payments.append(Payment(payee, [Line(f"AGENCY FEES NEW {apt} APT", int(monthly_rent), "04")],
                                invoice_date, requester))
    return payments


# =============================================================================== validation
def validate_payment(p: Payment, *, kind: str, steps: Steps) -> tuple[list[str], list[str]]:
    """Returns (errors, warnings). Errors block the run."""
    errors: list[str] = []
    warns: list[str] = []
    who = p.beneficiary or "(no beneficiary)"
    if not p.beneficiary.strip():
        errors.append("Beneficiary is required.")
    if not p.lines:
        errors.append(f"{who}: no lines.")
    if len(p.lines) > MAX_LINES:
        errors.append(f"{who}: at most {MAX_LINES} lines.")
    for i, l in enumerate(p.lines, 1):
        if not l.description.strip():
            errors.append(f"{who}, line {i}: description is required.")
        if int(l.amount) <= 0:
            errors.append(f"{who}, line {i}: amount must be more than zero.")
        if not accounts.is_valid(l.account):
            errors.append(f"{who}, line {i}: account is required.")
        if steps.imos and len(l.description) > ETRANSFER_DESC_LIMIT:
            warns.append(f"{who}, line {i}: description is over {ETRANSFER_DESC_LIMIT} characters "
                         f"(IMOS keeps the first {ETRANSFER_DESC_LIMIT}).")
    for date in filter(None, (p.date, p.invoice_date)):
        try:
            parse_dmy(date)
        except ValueError as e:
            errors.append(str(e))
    if not p.invoice_date:
        if kind == ETRANSFER and steps.imos:
            errors.append("Invoice date is required for the e-transfer form.")
        elif steps.print_prf:
            warns.append(f"{who}: the invoice date will be empty on the PRF.")
    if steps.print_prf and not p.requester.strip():
        errors.append("Requester is required.")
    if kind != ETRANSFER and steps.print_check and p.total > 0:
        try:
            if len(amount_in_words(p.total)) > 75:
                warns.append(f"{who}: amount in words may not fit on the check.")
        except Exception:  # noqa: BLE001
            errors.append("Cannot write the amount in words.")
    return errors, warns


def validate_request(req: PaymentRequest, cfg, browser_alive: bool) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warns: list[str] = []
    if req.kind not in KIND_LABELS:
        errors.append("Type is required.")
    if req.kind == ETRANSFER and (req.steps.print_check or req.steps.log_db):
        # these steps simply do not apply to e-transfers
        pass
    for p in req.payments:
        e, w = validate_payment(p, kind=req.kind, steps=req.steps)
        errors += e
        warns += w
    if req.steps.imos and not browser_alive:
        errors.append("Sign in first.")
    if req.steps.print_prf and not (cfg.get("mission.finance_secretary") or "").strip():
        warns.append("Finance secretary is not set.")
    return errors, warns


def request_summary(req: PaymentRequest) -> str:
    out = [f"Type: {KIND_LABELS.get(req.kind, req.kind)}"]
    for n, p in enumerate(req.payments, 1):
        prefix = f"Payment {n}: " if len(req.payments) > 1 else ""
        out.append(f"\n{prefix}{p.beneficiary}   ({p.date}, invoice {p.invoice_date or '-'}, requester {p.requester or '-'})")
        for l in p.lines:
            acct = accounts.get(l.account).label if accounts.is_valid(l.account) else "(no account)"
            out.append(f"   {l.description}  |  {fmt_amount(l.amount)} XOF  |  {acct}")
        out.append(f"   Total {fmt_amount(p.total)}")
    s = req.steps
    todo = []
    if s.print_prf:
        todo.append(f"print PRF ({PRF_METHODS[req.payments[0].method] if req.payments else '-'})")
    if s.print_check and req.kind != ETRANSFER:
        todo.append("print check")
    if s.log_db and req.kind != ETRANSFER:
        todo.append("record check")
    if s.imos:
        todo.append("fill e-transfer" if req.kind == ETRANSFER else "fill journal")
    out.append("\nSteps: " + (", ".join(todo) if todo else "none"))
    return "\n".join(out)


# =============================================================================== Excel cell mappings
def prf_cells(p: Payment, cfg) -> dict[str, Any]:
    """Cells of templates/payment/prf_template.xlsx (same mapping as the legacy script)."""
    try:
        invoice = parse_dmy(p.invoice_date).strftime("%d/%m/%Y") if p.invoice_date else None    # always day first on paper
    except ValueError:
        invoice = p.invoice_date
    cells: dict[str, Any] = {"B13": PRF_METHODS[p.method], "I18": p.beneficiary, "F33": invoice,
                             "B63": p.requester}
    officer = (cfg.get("mission.finance_secretary") or "").strip()
    if officer:
        cells["B70"] = officer.upper()
    president = (cfg.get("mission.president") or "").strip()
    if president:
        cells["H63"] = f"PRESIDENT {president.upper()}"
    unit = cfg.get("finance.unit_code") or "IVC01"
    prefix = str(cfg.get("finance.ledger_prefix") or "1389")
    for i, l in enumerate(p.lines):
        acct = accounts.get(l.account)
        r = PRF_FIRST_ROW + i
        cells[f"B{r}"] = i + 1
        cells[f"C{r}"] = unit
        cells[f"D{r}"] = acct.ledger(prefix) + acct.dept
        cells[f"E{r}"] = acct.acct
        cells[f"L{r}"] = l.description
        cells[f"S{r}"] = int(l.amount)
    return cells


def check_cells(p: Payment) -> dict[str, Any]:
    """Cells of templates/payment/check_template.xlsx."""
    return {
        "U1": f"#{int(p.total):,}#",
        "H3": amount_in_words(p.total),
        "D5": p.beneficiary.upper(),
        "V6": today_dmy(),
    }


# =============================================================================== journal / database text
def check_label(check_number: str) -> str:
    """'CHQ#3886230', as the mission writes check numbers in IMOS journal descriptions."""
    return f"CHQ#{check_number}"


def journal_description(p: Payment, check_number: str) -> str:
    first = p.lines[0].description if p.lines else ""
    return f"{p.beneficiary} - {first} - {check_label(check_number)}"[:254]


def bank_line_description(p: Payment, check_number: str) -> str:
    return f"{check_label(check_number)} {p.beneficiary}"[:imos.LINE_TEXT_LIMIT]


def check_record(p: Payment, check_number: str, kind: str = CHECK) -> dict[str, Any]:
    """One ``checks`` row for a check (all its lines kept in ``lines``)."""
    first = p.lines[0] if p.lines else None
    try:
        date = parse_dmy(p.date).isoformat()
    except ValueError:
        date = dt.date.today().isoformat()
    return {
        "check_number": str(check_number),
        "date": date,
        "vendor": p.beneficiary,
        "description": "; ".join(l.description for l in p.lines),
        "amount": int(p.total),
        "account_code": first.account if first else "",
        "payment_type": kind if kind in (CHECK, ETRANSFER, APARTMENT) else CHECK,
        "status": "drafted",
        "lines": [{"description": l.description, "amount": int(l.amount), "account": l.account} for l in p.lines],
        "requester": p.requester,
    }


def next_check_number(previous: str | None) -> str:
    """'0123' -> '0124'; anything non-numeric -> ''."""
    if previous and str(previous).strip().isdigit():
        s = str(previous).strip()
        return str(int(s) + 1).zfill(len(s))
    return ""


def log_check(store, p: Payment, check_number: str, kind: str = CHECK) -> dict:
    """Record the check in the ``checks`` table (one row, lines in json). Returns the stored row."""
    return store.insert("checks", check_record(p, check_number, kind))


def check_number_exists(store, check_number: str) -> bool:
    return bool(store.list("checks", where={"check_number": str(check_number)}))


# =============================================================================== printing
def print_prf(ctx: TaskContext, cfg, p: Payment, printer: ExcelPrinter) -> None:
    ctx.log("Creating the Payment Request Form...")
    msg = _render(cfg, PRF_TEMPLATE, prf_cells(p, cfg), f"prf_{p.beneficiary}", printer)
    ctx.log(f"PRF {msg}")


def print_check(ctx: TaskContext, cfg, p: Payment, printer: ExcelPrinter) -> None:
    if not load_check(ctx, cfg, p.beneficiary):
        raise _Skipped("the check was not printed")
    ctx.log("Creating the check...")
    msg = print_check_template(ctx, cfg, printer, CHECK_TEMPLATE, check_cells(p), f"check_{p.beneficiary}")
    ctx.log(f"Check {msg}")


def _render(cfg, template, cells, label, printer: ExcelPrinter) -> str:
    path = fill_workbook(template, cells, label)
    return printer.output(path, (1, 1))


# =============================================================================== check paper
CHECK_DPI = 300
A4 = 9            # Excel only draws the check; any sheet size will do, the check is cut out of its corner


def check_printer(cfg) -> str:
    return str(cfg.get("printing.check_printer") or "").strip()


def _mm(cfg, key: str, label: str, signed: bool = False) -> float | None:
    raw = str(cfg.get(key) if cfg.get(key) is not None else "").strip().replace(",", ".")
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"Settings > Printing > {label}: enter a number of millimetres.") from None
    if value < 0 and not signed:
        raise ValueError(f"Settings > Printing > {label}: cannot be negative.")
    return value


def check_settings(cfg) -> dict:
    """Settings > Printing > Checks: printer, tray, check size, paper, position and flip."""
    width = _mm(cfg, "printing.check_width", "Width") or 173.0
    height = _mm(cfg, "printing.check_height", "Height") or 84.0
    return {"printer": check_printer(cfg), "tray": str(cfg.get("printing.check_tray") or "").strip(),
            "size": (max(width, height), min(width, height)),
            "paper": str(cfg.get("printing.check_paper") or "").strip(),
            "right": _mm(cfg, "printing.check_left", "Left", signed=True) or 0.0,
            "down": _mm(cfg, "printing.check_top", "Top", signed=True) or 0.0,
            "flip": bool(cfg.get("printing.check_flip"))}


def cut_check(image, size_mm: tuple[float, float], dpi: int = CHECK_DPI):
    """The check out of the top left corner of the page Excel drew (the template's margins are measured from
    the check's own edges), wide or tall like the template."""
    long_, short = max(size_mm), min(size_mm)
    w_mm, h_mm = (long_, short) if image.width >= image.height else (short, long_)
    w, h = round(w_mm / 25.4 * dpi), round(h_mm / 25.4 * dpi)
    return image.crop((0, 0, min(w, image.width), min(h, image.height)))


def output_check(ctx: TaskContext, cfg, excel: ExcelPrinter, path, label: str) -> str:
    """Print a filled check workbook on the check: Excel draws it, then it goes to the check printer at the
    check's real size, from the check tray (Excel itself cannot choose a tray or a check-sized paper)."""
    from ..core.office import page_image
    from ..core.printing import print_on_paper, shift
    s = check_settings(cfg)
    picture = cut_check(page_image(excel, path, CHECK_DPI), s["size"])
    if picture.width >= picture.height:
        picture = shift(picture, s["right"], s["down"], CHECK_DPI)
    else:                       # a tall template (utility checks): Left/Top still mean left/top of the check
        picture = shift(picture.rotate(-90, expand=True), s["right"], s["down"], CHECK_DPI).rotate(90, expand=True)
    res = print_on_paper(picture, label.replace("_", " "), dpi=CHECK_DPI, printer=s["printer"], size_mm=s["size"],
                         paper=s["paper"], tray=s["tray"], flip=s["flip"])
    for w in res["warnings"]:
        ctx.warn(w)
    return f"printed on {res['printer']} ({res['paper']}, {res['tray'] or 'tray chosen by the printer'})"


def print_check_template(ctx: TaskContext, cfg, excel: ExcelPrinter, template, cells: dict, label: str) -> str:
    """Fill a check template and print it on the check (print mode), or open/save the workbook (other modes)."""
    if cfg.get("printing.mode", "print") != "print":
        return excel.output(fill_workbook(template, cells, label), (1, 1))
    return output_check(ctx, cfg, excel, fill_workbook(template, cells, label, page={"paper": A4}), label)


def load_check(ctx: TaskContext, cfg, who: str = "", prompt: str = "") -> bool:
    """Ask for the check to be put in the printer (so nothing else prints on it). False = do not print it."""
    if cfg.get("printing.mode", "print") != "print" or not cfg.get("printing.check_pause", True):
        return True
    from ..core.printing import choose_tray
    tray = choose_tray(check_printer(cfg), str(cfg.get("printing.check_tray") or ""))[1]
    where = (check_printer(cfg) or "the printer") + (f" ({tray})" if tray else "")
    text = prompt.format(where=where) if prompt else (
        f"Put the check{(' for ' + who) if who else ''} in {where}, then press Yes to print it.")
    return ctx.confirm(text + "\n\nNo skips it.", "Check")


def print_test_check(ctx: TaskContext, cfg) -> None:
    """A sample check (on a check or on plain paper) to line up the check settings."""
    sample = Payment("BENEFICIAIRE TEST", [Line("TEST", 123456, "")], today_dmy(), "")
    with ExcelPrinter(cfg.get("printing.mode", "print")) as printer:
        try:
            print_check(ctx, cfg, sample, printer)
        except _Skipped:
            ctx.log("Test check not printed.")


# =============================================================================== Playwright (IMOS)
def choose_account(select, label: str = "", numbers: str = "", loose: str = "", name: str = "") -> None:
    """Pick an account in an IMOS dropdown (see ``imos.pick_option``): its exact label, else its numbers,
    so the account names in Settings do not have to match IMOS word for word, or can be left blank."""
    options = select.locator("option")
    options.nth(1).wait_for(state="attached", timeout=15000)      # the account list has loaded
    i = imos.pick_option(options.all_inner_texts(), label=label, numbers=numbers, loose=loose, name=name)
    if i is None:
        raise ValueError(f"No account {numbers or loose or name or label} in the IMOS list.")
    select.select_option(index=i)


def _short(e: BaseException) -> str:
    text = (str(e) or e.__class__.__name__).strip().splitlines()
    return (text[0] if text else e.__class__.__name__)[:200]


class Stepper:
    """Runs browser steps; a failed step asks the user to do it by hand instead of aborting."""

    def __init__(self, ctx: TaskContext, max_failures: int = 2):
        self.ctx = ctx
        self.failures = 0
        self.max_failures = max_failures
        self.manual = False   # user chose to finish the form by hand

    def run(self, label: str, fn: Callable[[], Any]) -> bool:
        if self.manual:
            return False
        self.ctx.check_cancelled()
        try:
            fn()
            return True
        except TaskCancelled:
            raise
        except Exception as e:  # noqa: BLE001 - any browser problem falls back to manual
            self.failures += 1
            reason = _short(e)
            self.ctx.warn(f"Could not {label} automatically: {reason}")
            self.ctx.pause(f"Could not {label}. Do it in the browser, then Continue.\n\n{reason}",
                           title="Manual step")
            if self.failures >= self.max_failures:
                if self.ctx.confirm("Several steps failed. Finish the form by hand?", "Manual"):
                    self.manual = True
            return False


def open_browser(ctx: TaskContext, svc, cfg) -> bool:
    """Start the shared Playwright browser and sign in to IMOS."""
    ctx.log("Starting the browser...")
    svc.start()
    username = cfg.get("imos.username") or ctx.ask("Username", title="Sign in")
    password = cfg.get("imos.password") or ctx.ask("Password", title="Sign in", secret=True)
    signed_in = False
    if username and password:
        ctx.log("Signing in to IMOS...")
        signed_in = bool(svc.call(lambda page: _login(page, username, password)))
    if not signed_in:
        ctx.pause("Finish signing in, then Continue.", title="Sign in")
    ctx.ok("Browser ready.")
    return True


def _login(page, username: str, password: str) -> bool:
    """Legacy perform_login. True when we end up on an IMOS page."""
    page.set_default_timeout(20000)
    page.goto(PAYMENT_URL)
    try:
        box = page.get_by_role("textbox", name="Username")
        box.wait_for(state="visible", timeout=15000)
    except Exception:  # noqa: BLE001 - no login box: already signed in (or page did not load)
        return "imos.churchofjesuschrist.org" in (page.url or "")
    box.fill(username)
    page.get_by_role("button", name="Next").click()
    page.get_by_role("textbox", name="Password").fill(password)
    page.get_by_role("button", name="Verify").click()
    try:
        page.wait_for_url(re.compile(r"imos\.churchofjesuschrist\.org"), timeout=45000)
        return True
    except Exception:  # noqa: BLE001
        return False


@dataclass
class JournalSpec:
    description: str
    lines: list[Line]
    bank_description: str
    bank_amount: int   # negative: the credit to the bank account


def journal_spec(p: Payment, check_number: str) -> JournalSpec:
    return JournalSpec(journal_description(p, check_number), p.lines,
                       bank_line_description(p, check_number), -int(p.total))


def journal_field(page, kind: str, n: int):
    """A field of journal line ``n`` (from 1): kind = account / description / amount."""
    label = {"account": "Account", "description": "Line Description", "amount": "Amount"}[kind]
    return page.locator(f'[data-testid="journal-{kind}-line-{n}"], [aria-label="{label} {n}"]').first


def journal_line_count(page) -> int:
    return page.locator('[data-testid^="journal-account-line-"]').count()


def add_journal_lines(page, wanted: int) -> None:
    """The form opens with two lines; the 'Add' button adds one at a time until there are ``wanted``."""
    have = journal_line_count(page)
    add = page.get_by_role("button", name="Add", exact=True)
    for _ in range(max(wanted - have, 0)):
        add.click()
    if wanted > have:
        journal_field(page, "account", wanted).wait_for(state="attached", timeout=5000)


def fill_journal_line(page, n: int, description: str, amount: int, account: dict | None = None) -> None:
    if account:
        choose_account(journal_field(page, "account", n), **account)
    journal_field(page, "description", n).fill(str(description)[:imos.LINE_TEXT_LIMIT])
    journal_field(page, "amount", n).press_sequentially(str(int(amount)))


def fill_journal(ctx: TaskContext, page, cfg, spec: JournalSpec, check_label: str = "") -> int:
    """Fill the IMOS 'Add a Journal Entry' form and wait while the user reviews and submits it.

    Runs on the browser thread (call through ``svc.call``). Returns the number of steps done by hand.
    The lines are the payment lines, then the bank line (the credit) - the total must be zero."""
    st = Stepper(ctx)
    page.set_default_timeout(15000)
    prefix = str(cfg.get("finance.ledger_prefix") or "1389")
    bank = imos.bank_choice(cfg.get("finance.mission_bank_account") or "")

    def open_form():
        page.goto(JOURNAL_URL)
        journal_field(page, "account", 1).wait_for(state="attached", timeout=30000)
    st.run("open the journal entry page", open_form)
    st.run("fill the journal description",
           lambda: page.locator('[maxlength="254"]').first.fill(spec.description[:254]))
    st.run("add the journal lines", lambda: add_journal_lines(page, len(spec.lines) + 1))

    for i, ln in enumerate(spec.lines, 1):
        def fill_line(i=i, ln=ln):
            account = imos.account_choice(accounts.get(ln.account), prefix) if ln.account else None
            fill_journal_line(page, i, ln.description, ln.amount, account)
        st.run(f"fill journal line {i}", fill_line)

    st.run("fill the bank line", lambda: fill_journal_line(page, len(spec.lines) + 1, spec.bank_description,
                                                            spec.bank_amount, bank))

    manual_accounts = [i + 1 for i, l in enumerate(spec.lines) if not l.account]
    extra = (f"\n\nPick the account for lines {manual_accounts}." if manual_accounts else "")
    ctx.pause(f"Review and submit the journal{(' ' + check_label) if check_label else ''}, then Continue.{extra}",
              title="Review")
    return st.failures


def journal_reference(page, check_number: str, timeout: float = 15000) -> str:
    """Open the IMOS journal list and read the Reference # ('1388J 1454') of the check's journal ('' if none)."""
    page.goto(JOURNAL_LIST_URL)
    page.locator('a[href*="/view/"]').first.wait_for(state="attached", timeout=timeout)
    return imos.find_journal_ref(page.content(), check_number)


def read_journal_ref(ctx: TaskContext, svc, check_number: str) -> str:
    """The IMOS reference of a check's journal, read from the journal list. Never fails: '' when not found."""
    try:
        ref = svc.call(lambda page: journal_reference(page, check_number)) or ""
    except TaskCancelled:
        raise
    except Exception as e:  # noqa: BLE001 - the journal itself is done; the reference is a bonus
        ctx.warn(f"Could not read the IMOS journal number of check {check_number}: {_short(e)}")
        return ""
    if ref:
        ctx.ok(f"Check {check_number} is journal {ref} in IMOS.")
    else:
        ctx.log(f"No journal for check {check_number} in the IMOS list yet.")
    return ref


def _select_payee_type(page) -> None:
    try:  # React generated id - changes between IMOS releases
        page.locator('[id="_r_8_"]').select_option(value="ALL", timeout=4000)
    except Exception:  # noqa: BLE001
        page.locator("select:has(option[value='ALL'])").first.select_option(value="ALL")


def _select_vendor(page, name: str, imos_name: str = "") -> None:
    """Choose the payee in whichever dropdown lists it (see ``imos.vendor_choice``)."""
    selects = page.locator("select")
    selects.first.wait_for(state="attached", timeout=15000)
    for _ in range(12):                                   # the vendor list loads after the page
        for k in range(selects.count()):
            box = selects.nth(k)
            i = imos.vendor_choice(box.locator("option").all_inner_texts(), name, imos_name)
            if i is not None:
                box.select_option(index=i)
                return
        page.wait_for_timeout(500)
    raise ValueError(f"No vendor '{imos_name or name}' in the IMOS list. Add it in IMOS (or Settings > Vendors).")


def _fill_date(page, date_text: str) -> None:
    d = parse_dmy(date_text)
    field_ = page.locator('[type="date"]').first
    try:
        field_.fill(d.isoformat())
    except Exception:  # noqa: BLE001 - legacy keystroke method
        field_.clear()
        field_.press_sequentially(f"{d.day:02d}")
        field_.press_sequentially(f"{d.month:02d}")
        page.keyboard.press("ArrowRight")
        field_.press_sequentially(str(d.year))


def fill_etransfer(ctx: TaskContext, page, cfg, p: Payment, imos_name: str = "") -> int:
    """Fill the IMOS one-time e-payment form, then wait while the user reviews/submits it.
    ``imos_name`` = the payee's name on IMOS, from the vendors table (Settings > Vendors > Get from IMOS)."""
    st = Stepper(ctx)
    page.set_default_timeout(15000)
    st.run("open the e-payment page", lambda: page.goto(PAYMENT_URL))
    st.run("choose 'All my vendors'", lambda: _select_payee_type(page))
    st.run(f"select the vendor '{p.beneficiary}'", lambda: _select_vendor(page, p.beneficiary, imos_name))
    st.run("set the invoice date", lambda: _fill_date(page, p.invoice_date))

    def add_rows():
        add_button = page.locator('[class="eden-button eden-button--secondary"]').first
        for _ in range(max(len(p.lines) - 1, 0)):
            add_button.click()
    st.run("add the payment lines", add_rows)

    for i, l in enumerate(p.lines):
        def fill_line(i=i, l=l):
            a = accounts.get(l.account)
            choose_account(page.locator(f"//table/tbody/tr[{i + 1}]//select"), a.etransfer_label, a.numbers,
                           a.numbers)
            page.locator('[maxlength="30"]').nth(i + 1).fill(l.description[:ETRANSFER_DESC_LIMIT])
            page.locator('//div[text()="XOF"]/preceding-sibling::span/input').nth(i).fill(str(int(l.amount)))
        st.run(f"fill payment line {i + 1}", fill_line)

    ctx.pause("Review and submit the e-transfer, then Continue.", title="Review")
    return st.failures


# =============================================================================== the whole payment
class _Skipped(Exception):
    """A step the user chose to skip (not a failure)."""


def _run_step(ctx: TaskContext, res: dict, name: str, fn: Callable[[], Any]) -> bool:
    try:
        fn()
    except TaskCancelled:
        raise
    except _Skipped as e:
        ctx.warn(f"{name} skipped: {e}")
        res.setdefault("skipped", []).append(name)
        return False
    except Exception as e:  # noqa: BLE001
        ctx.error(f"{name} failed: {e}")
        res["failed"].append(name)
        if not ctx.confirm(f"{name} failed.\n\n{e}\n\nContinue?", "Failed"):
            raise TaskCancelled()
        return False
    res["done"].append(name)
    return True


def _ask_check_number(ctx: TaskContext, p: Payment, suggestion: str) -> str:
    while True:
        value = ctx.ask(f"Check number for {p.beneficiary} ({fmt_amount(p.total)})", default=suggestion,
                        title="Check").strip()
        if value:
            return value
        ctx.warn("Check number is required.")


def process_payments(ctx: TaskContext, cfg, svc, req: PaymentRequest, store=None) -> list[dict]:
    """Run every step the user ticked for each payment of the request. Returns one result dict per payment.

    ``store`` is the record store (``app.store``) - needed only for the 'record the check' step."""
    steps = req.steps
    if steps.log_db and req.kind != ETRANSFER and store is None:
        raise RuntimeError("Storage is not available.")
    is_etransfer = req.kind == ETRANSFER
    if steps.imos and (svc is None or not svc.alive):
        raise RuntimeError("Sign in first.")
    mode = cfg.get("printing.mode", "print")
    results: list[dict] = []
    last_number: str | None = None
    with ExcelPrinter(mode) as printer:
        for n, p in enumerate(req.payments, 1):
            ctx.check_cancelled()
            ctx.progress(n - 1, len(req.payments), f"Payment {n} of {len(req.payments)}")
            ctx.log(f"--- {p.beneficiary}: {fmt_amount(p.total)} XOF"
                    + (f" (payment {n}/{len(req.payments)})" if len(req.payments) > 1 else ""))
            res: dict = {"beneficiary": p.beneficiary, "total": p.total, "check_number": None,
                         "done": [], "failed": []}
            results.append(res)

            if steps.print_prf:
                _run_step(ctx, res, "Print PRF", lambda p=p: print_prf(ctx, cfg, p, printer))
            if steps.print_check and not is_etransfer:
                _run_step(ctx, res, "Print check", lambda p=p: print_check(ctx, cfg, p, printer))

            number = None
            if not is_etransfer and (steps.log_db or steps.imos):
                number = _ask_check_number(ctx, p, next_check_number(last_number))
                res["check_number"] = number
                last_number = number

            if number and steps.log_db:
                def log_it(p=p, number=number):
                    try:
                        duplicate = check_number_exists(store, number)
                    except TaskCancelled:
                        raise
                    except Exception:  # noqa: BLE001 - the duplicate test is advisory only
                        duplicate = False
                    if duplicate and not ctx.confirm(
                            f"Check {number} is already recorded. Record again?", "Duplicate"):
                        raise _Skipped(f"check {number} is already recorded")
                    res["check_id"] = log_check(store, p, number, req.kind).get("id")
                    ctx.log(f"Recorded check {number} ({len(p.lines)} line(s)) in the checks register.")
                _run_step(ctx, res, "Record check", log_it)

            if steps.imos:
                if is_etransfer:
                    payee = imos.imos_name_for(store, p.beneficiary)
                    _run_step(ctx, res, "Fill e-transfer",
                              lambda p=p, payee=payee: svc.call(
                                  lambda page: fill_etransfer(ctx, page, cfg, p, payee)))
                else:
                    spec = journal_spec(p, number)
                    if _run_step(ctx, res, "Fill journal",
                                 lambda spec=spec, number=number: svc.call(
                                     lambda page: fill_journal(ctx, page, cfg, spec, check_label(number)))):
                        res["journal_ref"] = read_journal_ref(ctx, svc, number)
                        if res["journal_ref"] and res.get("check_id"):
                            try:
                                store.update("checks", res["check_id"], {"journal_ref": res["journal_ref"]})
                            except Exception as e:  # noqa: BLE001 - shown, the check itself is recorded
                                ctx.warn(f"The journal number of check {number} could not be saved: {e}")
            if not res["failed"]:
                ctx.ok(f"{p.beneficiary}: all steps completed.")
    ctx.progress(len(req.payments), len(req.payments), "Done")
    return results


def results_text(results: list[dict]) -> str:
    out = []
    for r in results:
        line = f"{r['beneficiary']}  {fmt_amount(r['total'])}"
        if r.get("check_number"):
            line += f" (check {r['check_number']})"
        if r.get("journal_ref"):
            line += f", journal {r['journal_ref']}"
        out.append(line)
        out.append("   done: " + (", ".join(r["done"]) or "-"))
        if r.get("skipped"):
            out.append("   skipped: " + ", ".join(r["skipped"]))
        if r["failed"]:
            out.append("   failed: " + ", ".join(r["failed"]))
    return "\n".join(out)
