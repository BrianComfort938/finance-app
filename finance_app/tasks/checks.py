"""Checks register and IMOS journaling.

Replaces tasks/check_creator (draft.py, journal_entry.py, main.py, manual_journal.py) and
tasks/journal_entry/journal_entry.py.

Every check lives in the ``checks`` table of the record store: one row per check with
``status`` drafted -> receipted -> journaled (or void) and, when the Payment Processor or the
utility-bill tool made it, its ``lines`` (description, amount, account) so a journal entry can be
filled line by line.
"""
from __future__ import annotations

import csv
import datetime as dt
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..core import accounts
from ..core.office import fmt_amount, parse_amount
from ..core.runner import TaskContext
from . import payments as pay

DRAFTED, RECEIPTED, JOURNALED, VOID = "drafted", "receipted", "journaled", "void"
STATUS_TEXT = {DRAFTED: "Drafted", RECEIPTED: "Receipted", JOURNALED: "Journaled", VOID: "Void"}
STATUS_FILTERS = {"All": "all", "Pending": "pending", "Drafted": DRAFTED, "Receipted": RECEIPTED,
                  "Journaled": JOURNALED, "Voided": VOID}
TYPE_TEXT = {"check": "Check", "etransfer": "E-transfer", "apartment": "Apartment", "utility": "Utility",
             "manual": "Manual"}
TYPE_FILTERS = {"All": "all", **{v: k for k, v in TYPE_TEXT.items()}}


# =============================================================================== helpers
def to_int(value: Any) -> int:
    if value is None or value == "":
        return 0
    if isinstance(value, Decimal):
        return int(round(value))
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return 0


def normalise(r: dict) -> dict:
    """A ``checks`` row ready for the register grid (keeps every stored field)."""
    status = VOID if r.get("voided") else (r.get("status") or DRAFTED)
    out = dict(r)
    out.update({
        "check_number": str(r.get("check_number") or ""),
        "vendor": r.get("vendor") or "",
        "description": r.get("description") or "",
        "amount": to_int(r.get("amount")),
        "account": r.get("account_code") or "",
        "status": status,
        "status_text": STATUS_TEXT.get(status, str(status)),
        "type": r.get("payment_type") or "",
        "type_text": TYPE_TEXT.get(r.get("payment_type") or "", r.get("payment_type") or ""),
        "date": r.get("date") or "",
    })
    return out


def filter_rows(rows: Iterable[dict], status_filter: str = "all", search: str = "",
                payment_type: str = "all") -> list[dict]:
    q = search.strip().lower()
    out = []
    for r in rows:
        st = r["status"]
        if status_filter == "pending" and st in (JOURNALED, VOID):
            continue
        if status_filter not in ("all", "pending") and st != status_filter:
            continue
        if payment_type != "all" and r.get("type") != payment_type:
            continue
        if q and not any(q in str(r.get(k) or "").lower() for k in ("vendor", "description", "check_number")):
            continue
        out.append(r)
    return out


def list_checks(store, status_filter: str = "all", search: str = "", payment_type: str = "all") -> list[dict]:
    include_voided = status_filter in ("all", VOID)
    rows = [normalise(r) for r in store.list("checks", include_voided=include_voided)]
    return filter_rows(rows, status_filter, search, payment_type)


# =============================================================================== changes
def set_status(store, ids: Sequence[str], status: str) -> int:
    """Change the status of the given check records. 'void' also voids the record."""
    if status not in STATUS_TEXT:
        raise ValueError("Unknown status.")
    ids = [i for i in ids if i]
    if not ids:
        raise ValueError("No checks selected.")
    for i in ids:
        if status == VOID:
            store.update("checks", i, {"status": VOID})
            store.delete("checks", i)          # financial table: voided, never removed
        else:
            store.update("checks", i, {"status": status, "voided": False})
    return len(ids)


def validate_new_check(vendor: str, description: str, amount: str, check_number: str) -> tuple[dict, list[str]]:
    errors = []
    vendor, description, check_number = vendor.strip(), description.strip(), check_number.strip()
    if not vendor:
        errors.append("Payee is required.")
    if not description:
        errors.append("Description is required.")
    if not check_number:
        errors.append("Check number is required.")
    value = 0
    try:
        value = parse_amount(amount)
        if value <= 0:
            errors.append("Amount must be more than zero.")
    except ValueError:
        errors.append("Amount must be a number.")
    return {"vendor": vendor.upper(), "description": description.upper(), "amount": value,
            "check_number": check_number}, errors


def new_check_record(vendor: str, description: str, amount: int, check_number: str, status: str = DRAFTED,
                     account: str = "", date: dt.date | None = None) -> dict:
    lines = [{"description": description, "amount": int(amount), "account": account}] if account else None
    return {"vendor": vendor, "description": description, "amount": int(amount), "check_number": str(check_number),
            "date": (date or dt.date.today()).isoformat(), "status": status if status in STATUS_TEXT else DRAFTED,
            "account_code": account, "payment_type": "manual", "lines": lines}


def add_check(store, vendor: str, description: str, amount: int, check_number: str, status: str = DRAFTED,
              account: str = "") -> dict:
    return store.insert("checks", new_check_record(vendor, description, amount, check_number, status, account))


def register_has_number(store, check_number: str) -> bool:
    return bool(store.list("checks", where={"check_number": str(check_number)}))


CSV_COLUMNS = [("check_number", "Check"), ("date", "Date"), ("vendor", "Payee"), ("description", "Description"),
               ("amount", "Amount"), ("account", "Account"), ("type_text", "Type"), ("status_text", "Status")]


def export_csv(rows: Iterable[dict], path: str | Path) -> int:
    n = 0
    with open(path, "w", newline="", encoding="utf-8-sig") as f:   # utf-8-sig so Excel opens accents correctly
        w = csv.writer(f)
        w.writerow([h for _k, h in CSV_COLUMNS])
        for r in rows:
            w.writerow([r.get(k, "") for k, _h in CSV_COLUMNS])
            n += 1
    return n


# =============================================================================== journaling
def _norm_account(code: Any) -> str:
    text = str(code or "").strip()
    text = text.zfill(2) if text.isdigit() else text
    return text if accounts.is_valid(text) else ""


def payment_from_row(r: dict) -> pay.Payment:
    """A check record as a Payment. Uses the stored lines (per-line accounts) when there are any;
    otherwise one line for the total (account = the check's account, or picked by hand in IMOS)."""
    lines = []
    for ln in r.get("lines") or []:
        if not isinstance(ln, dict):
            continue
        lines.append(pay.Line(str(ln.get("description") or r.get("description") or r.get("vendor") or ""),
                              to_int(ln.get("amount")), _norm_account(ln.get("account"))))
    if not lines:
        lines = [pay.Line(r.get("description") or r.get("vendor") or "", to_int(r.get("amount")),
                          _norm_account(r.get("account") or r.get("account_code")))]
    date = r.get("date") or ""
    try:
        paid = dt.date.fromisoformat(date).strftime("%d/%m/%Y")
    except ValueError:
        paid = dt.date.today().strftime("%d/%m/%Y")
    return pay.Payment(r.get("vendor") or "", lines, requester=r.get("requester") or "", date=paid)


def journal_items(rows: Sequence[dict]) -> list[tuple[str, pay.Payment, dict]]:
    """[(check_number, Payment, row)] for the selected rows."""
    return [(str(r["check_number"]), payment_from_row(r), r) for r in rows]


def journal_selected(ctx: TaskContext, cfg, svc, rows: Sequence[dict], store=None) -> list[str]:
    """Journal the selected checks on IMOS one by one and mark each as journaled. Returns the check numbers done."""
    if svc is None or not svc.alive:
        raise RuntimeError("Sign in first.")
    items = journal_items(rows)
    if not items:
        raise ValueError("Select checks first.")
    done: list[str] = []
    for n, (number, p, row) in enumerate(items, 1):
        ctx.check_cancelled()
        ctx.progress(n - 1, len(items), f"Check {number} ({n} of {len(items)})")
        ctx.log(f"Journaling check {number}: {p.beneficiary} - {fmt_amount(p.total)} XOF")
        spec = pay.journal_spec(p, number)
        svc.call(lambda page, spec=spec, number=number: pay.fill_journal(ctx, page, cfg, spec,
                                                                         pay.check_label(number)))
        # fill_journal only returns after the user pressed Continue (= submitted it in IMOS)
        ref = pay.read_journal_ref(ctx, svc, number)
        if store is not None and row.get("id"):
            try:
                store.update("checks", row["id"], {"status": JOURNALED, **({"journal_ref": ref} if ref else {})})
            except Exception as e:  # noqa: BLE001 - the IMOS work is done; do not fail the whole task
                ctx.warn(f"Check {number} was journaled but its status could not be saved: {e}")
        done.append(number)
        ctx.ok(f"Check {number} marked as journaled" + (f" ({ref})." if ref else "."))
    ctx.progress(len(items), len(items), "Done")
    return done
