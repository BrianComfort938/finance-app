"""Working fund logic on the records store: payment requests, period summaries, search.

Ports ``working_fund_cli/main.py`` + ``troubleshoot_missing_payments.py`` and the working-fund
Review Page's fund/dashboard maths. No GUI code - tabs call these (usually through ``BaseTab.run``).
Every record lives in the store's ``transactions`` table (methods are text: cash / wave / orange).
"""
from __future__ import annotations

import datetime as dt
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from .. import TEMPLATE_DIR
from ..core import accounts
from ..core.office import Styled, fmt_amount, parse_amount, parse_dmy, render_and_output
from ..core.runner import TaskContext

METHODS: dict[str, str] = {"cash": "Cash", "wave": "Wave", "orange": "Orange"}
PAPER_METHOD = {"cash": "CASH", "wave": "WAVE", "orange": "ORANGE"}       # paper request form (cell A2)
RECORD_METHOD = {"cash": "ESPÈCES", "wave": "WAVE", "orange": "ORANGE"}   # printed cloud record
LEGACY_METHOD = {"0": "cash", "1": "wave", "2": "orange"}                 # old MySQL / AWS numeric codes
MAX_PAPER_LINES = 5          # rows 5..9 of templates/working_fund/template.xlsx
PAPER_TEMPLATE = TEMPLATE_DIR / "working_fund" / "template.xlsx"

# Presets from the legacy tool: (button label, beneficiary, account code, description)
PRESETS: list[tuple[str, str, str, str]] = [
    ("Sery", "SERY ANGE PACOME", "42", "Car Wash for mission car"),
    ("Doua", "DOUA", "42", "Car Wash for mission car"),
    ("Refill", "", "00", "Travel zone fund refill"),
]


def method_key(value: Any) -> str:
    """'Wave', 'WAVE', '1', 'wave' -> 'wave'. Unknown -> ''."""
    v = str(value if value is not None else "").strip().lower()
    if v in METHODS:
        return v
    if v in LEGACY_METHOD:
        return LEGACY_METHOD[v]
    for k, label in METHODS.items():
        if v in (label.lower(), PAPER_METHOD[k].lower(), RECORD_METHOD[k].lower()):
            return k
    if v.startswith("orange"):
        return "orange"
    return ""


# =============================================================================== periods
def norm_period(p: Any) -> str:
    """'7' -> '007'; non-numeric text is kept as typed."""
    s = str(p if p is not None else "").strip()
    return f"{int(s):03d}" if s.isdigit() else s


def same_period(a: Any, b: Any) -> bool:
    """'7', '07' and '007' are the same period (the old analysis compared them as numbers)."""
    return norm_period(a) != "" and norm_period(a) == norm_period(b)


def next_period(p: Any) -> str:
    s = norm_period(p)
    if not s.isdigit():
        raise ValueError(f"Period '{p}' is not a number.")
    return f"{min(999, int(s) + 1):03d}"


def current_period(cfg) -> str:
    return norm_period(cfg.get("working_fund.period") or "")


def period_transactions(store, period: Any, include_voided: bool = False) -> list[dict]:
    return store.list("transactions", include_voided=include_voided,
                      filter=lambda r: same_period(r.get("period"), period))


def ensure_numbers(store) -> int:
    """Number the transactions recorded before numbers existed: 1, 2, 3... in each period, oldest first,
    after any numbers the period already has. Returns how many."""
    with store._lock:                       # no new transaction can take a number meanwhile
        rows = store.list("transactions", include_voided=True)
        missing = [r for r in rows if not r.get("number")]
        if not missing:
            return 0
        tops: dict[str, int] = {}
        for r in rows:
            if r.get("number"):
                k = norm_period(r.get("period"))
                tops[k] = max(tops.get(k, 0), int(r["number"]))
        missing.sort(key=lambda r: (str(r.get("recorded_at") or r.get("date") or ""), str(r.get("created_at") or "")))
        changes = {}
        for r in missing:
            k = norm_period(r.get("period"))
            tops[k] = tops.get(k, 0) + 1
            changes[r["id"]] = {"number": tops[k]}
        return store.bulk_update("transactions", changes, note="transaction numbers")


def number_text(n: Any) -> str:
    """The transaction's number in its period, as printed ('' when it has none)."""
    try:
        return str(int(n)) if int(n) > 0 else ""
    except (TypeError, ValueError):
        return ""


def known_periods(store, cfg) -> list[str]:
    seen = {current_period(cfg)} if current_period(cfg) else set()
    for r in store.list("fund_periods"):
        if r.get("period"):
            seen.add(norm_period(r["period"]))
    for r in store.list("transactions"):
        if r.get("period"):
            seen.add(norm_period(r["period"]))
    return sorted(seen, reverse=True)


def find_period_row(store, period: Any) -> dict | None:
    for r in store.list("fund_periods"):
        if same_period(r.get("period"), period):
            return r
    return None


def fund_start(store, cfg, period: Any) -> int:
    row = find_period_row(store, period)
    if row and row.get("start_amount") is not None:
        return int(row["start_amount"])
    return int(cfg.get("cloud.fund_start_default") or 0)


def set_fund_start(store, cfg, period: Any, amount: Any) -> dict:
    amt = parse_amount(amount)
    row = find_period_row(store, period)
    if row:
        return store.update("fund_periods", row["id"], {"start_amount": amt})
    return store.insert("fund_periods", {"period": norm_period(period), "start_amount": amt,
                                         "opened_on": dt.date.today()})


# =============================================================================== summaries
def _amount(r: Any) -> int:
    v = r.get("amount") if isinstance(r, dict) else getattr(r, "amount", 0)
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def fund_summary(store, cfg, period: Any, pending: Iterable[Any] = (), mode: str = "recorded") -> dict:
    """Start, spent and remaining for a period. ``mode='all'`` also counts the pending review queue."""
    recorded = period_transactions(store, period)
    rec_total = sum(_amount(r) for r in recorded)
    pend = list(pending)
    pend_total = sum(_amount(p) for p in pend)
    start = fund_start(store, cfg, period)
    spent = rec_total + pend_total if mode == "all" else rec_total
    return {"period": norm_period(period), "mode": mode, "start": start, "recorded_total": rec_total,
            "recorded_count": len(recorded), "pending_total": pend_total, "pending_count": len(pend),
            "spent": spent, "remaining": start - spent}


def bucket(rows: Iterable[dict], key_fn: Callable[[dict], Any], label_fn: Callable[[str], str] | None = None,
           sort: str = "total") -> list[dict]:
    """Group rows: [{'key', 'label', 'total', 'count'}], biggest first (or by key)."""
    agg: dict[str, dict] = {}
    for r in rows:
        k = str(key_fn(r) or "").strip()
        b = agg.setdefault(k, {"key": k, "total": 0, "count": 0})
        b["total"] += _amount(r)
        b["count"] += 1
    out = list(agg.values())
    for b in out:
        b["label"] = (label_fn(b["key"]) if label_fn else b["key"]) or "(none)"
    if sort == "key":
        out.sort(key=lambda b: b["key"])
    else:
        out.sort(key=lambda b: abs(b["total"]), reverse=True)
    return out


def account_label(code: str) -> str:
    if not code:
        return ""
    try:
        return accounts.get(code).label
    except KeyError:
        return f"{code} | (unknown account)"


def breakdowns(rows: list[dict]) -> dict[str, list[dict]]:
    return {
        "account": bucket(rows, lambda r: r.get("account_code"), account_label),
        "method": bucket(rows, lambda r: r.get("method"), lambda k: METHODS.get(k, k)),
        "beneficiary": bucket(rows, lambda r: r.get("beneficiary")),
        "date": bucket(rows, lambda r: str(r.get("date") or "")[:10], sort="key"),
    }


def account_totals(rows: Iterable[dict]) -> list[dict]:
    """Per-account totals [{'code', 'name', 'total'}] sorted by code ('4' and '04' merge)."""
    totals: dict[str, int] = {}
    for r in rows:
        raw = str(r.get("account_code") or "").strip()
        code = raw.zfill(2) if raw.isdigit() else raw
        totals[code] = totals.get(code, 0) + _amount(r)
    def name(c: str) -> str:
        if not c:
            return "(no account)"
        try:
            a = accounts.get(c)
            return f"{a.numbers} {a.name}"
        except KeyError:
            return "(unknown account)"
    return [{"code": c, "name": name(c), "total": totals[c]} for c in sorted(totals)]


def compute_difference(float_amount: Any, balance: Any, expenses: Any) -> int:
    """float - (expenses + balance). 0 means the books agree with the money on hand."""
    def n(v):
        return int(round(float(v))) if v not in (None, "") else 0
    return n(float_amount) - (n(expenses) + n(balance))


# =============================================================================== payment request
@dataclass
class Line:
    description: str
    amount: int
    account: str          # two digit code


@dataclass
class PaymentRequest:
    beneficiary: str
    date: dt.date
    method: str = "cash"
    lines: list[Line] = field(default_factory=list)
    period: str = ""
    wave_account: str = ""

    @property
    def total(self) -> int:
        return sum(int(l.amount) for l in self.lines)


def beneficiary_name(kind: str, name: str) -> str:
    """('Elder', 'smith') -> 'Elder Smith'. 'Other' keeps the name as typed."""
    name = " ".join((name or "").split())
    if not name:
        raise ValueError("Enter the name.")
    kind = (kind or "Other").strip().capitalize()
    if kind in ("Elder", "Sister", "Brother"):
        return f"{kind} {name.title()}"
    return name


def validate_request(req: PaymentRequest, for_paper: bool = False) -> None:
    """Raises ValueError with a message fit for the user."""
    if not req.beneficiary.strip():
        raise ValueError("Enter the beneficiary.")
    if not req.lines:
        raise ValueError("Add a line.")
    if req.method not in METHODS:
        raise ValueError("Choose a method.")
    for i, l in enumerate(req.lines, 1):
        if not l.description.strip():
            raise ValueError(f"Line {i}: enter a description.")
        if int(l.amount) <= 0:
            raise ValueError(f"Line {i}: amount must be more than zero.")
        if not accounts.is_valid(l.account):
            raise ValueError(f"Line {i}: choose an account.")
    if for_paper and len(req.lines) > MAX_PAPER_LINES:
        raise ValueError(f"The form holds {MAX_PAPER_LINES} lines.")


def paper_cells(req: PaymentRequest, numbers: Iterable[Any] = ()) -> dict[str, Any]:
    """Cell map for templates/working_fund/template.xlsx (same cells as the legacy script).
    ``numbers`` = the transaction numbers of the saved lines, printed top right (F1)."""
    date_text = req.date.strftime("%Y-%m-%d")
    cells: dict[str, Any] = {"B1": req.beneficiary, "A2": PAPER_METHOD[req.method], "D2": date_text, "A16": date_text}
    nums = sorted(int(n) for n in numbers if n)
    if nums:
        cells["F1"] = Styled(f"N° {nums[0]}" + (f"-{nums[-1]}" if len(nums) > 1 else ""),
                             size=24, bold=True, row_height=30, col_width=22)
    for i, line in enumerate(req.lines):
        cells[f"A{5 + i}"] = accounts.get(line.account).wf_label
        cells[f"B{5 + i}"] = line.description
        cells[f"D{5 + i}"] = int(line.amount)
    cells["D10"] = f"{req.total} XOF"
    return cells


def transaction_rows(req: PaymentRequest, printed: bool = False, no_receipt: bool = False) -> list[dict]:
    """One store row per line. Printed with the paper form = complete, saved only = waiting (or none expected)."""
    now = dt.datetime.now().replace(microsecond=0)
    return [{
        "date": req.date, "period": norm_period(req.period), "beneficiary": req.beneficiary,
        "description": l.description.strip(), "amount": int(l.amount), "account_code": accounts.get(l.account).code,
        "method": req.method, "wave_account": req.wave_account if req.method == "wave" else "",
        "source": "manual", "recorded_at": now,
        "receipt_status": "complete" if printed else "none" if no_receipt else "waiting", "printed_at": now if printed else None,
    } for l in req.lines]


def submit_request(ctx: TaskContext, cfg, store, req: PaymentRequest, do_print: bool, do_save: bool,
                   no_receipt: bool = False) -> dict:
    """Validate, record every line (first), then print the paper copy."""
    validate_request(req, for_paper=do_print)
    if not (do_print or do_save):
        raise ValueError("Tick Print or Save.")
    req.period = req.period or current_period(cfg)
    result: dict[str, Any] = {"saved": False, "printed": False, "period_total": None, "print_error": None, "ids": []}
    saved_rows: list[dict] = []
    if do_save:
        if not req.period:
            raise ValueError("Set the period first.")
        ctx.log(f"Recording {len(req.lines)} line(s) for {req.beneficiary} ({fmt_amount(req.total)} XOF)...")
        saved_rows = store.insert_many("transactions", transaction_rows(req, printed=do_print,
                                                                              no_receipt=no_receipt))
        result["saved"] = True
        result["ids"] = [r["id"] for r in saved_rows]
        numbers = ", ".join(number_text(r.get("number")) for r in saved_rows if r.get("number"))
        ctx.ok(f"Recorded in period {req.period}" + (f" as No. {numbers}." if numbers else "."))
        result["period_total"] = sum(_amount(r) for r in period_transactions(store, req.period))
        ctx.log(f"Period {req.period} expenses so far: {fmt_amount(result['period_total'])} XOF")
    if do_print:
        ctx.check_cancelled()
        ctx.log("Preparing the payment request form...")
        try:
            msg = render_and_output(cfg, PAPER_TEMPLATE, paper_cells(req, [r.get("number") for r in saved_rows]),
                                    f"wf_request_{req.beneficiary}")
            result["printed"] = True
            ctx.ok(f"Paper copy {msg}.")
        except Exception as e:  # noqa: BLE001 - the record is already saved
            result["print_error"] = str(e)
            ctx.error(f"Paper copy failed: {e}")
            for rid in result["ids"]:
                try:
                    store.update("transactions", rid, {"receipt_status": "waiting", "printed_at": None},
                                 undoable=False)
                except Exception:  # noqa: BLE001
                    pass
    return result


# =============================================================================== search / add
def detect_mode(text: str) -> str:
    """Legacy rules: 'n<digits>' or 'nn<digits>' = phone, anything with digits = amount, else name."""
    t = text.strip()
    if re.fullmatch(r"n{1,2}\d+", t, re.I):
        return "phone"
    if re.search(r"\d", t):
        return "amount"
    return "name"


NAME_STOPWORDS = {
    "elder", "elders", "soeur", "soeurs", "sister", "sisters", "frere", "freres", "brother", "brothers",
    "president", "pres", "pdt", "mr", "mrs", "ms", "mme", "m", "dr",
}


def name_tokens(name: Any) -> list[str]:
    """Lower-case, accent-free word tokens without titles (Elder, Soeur, President...)."""
    s = unicodedata.normalize("NFKD", str(name or "").lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    toks = "".join(c if c.isalnum() else " " for c in s).split()
    return [t for t in toks if t not in NAME_STOPWORDS]


def _contains(hay: Any, needle: str) -> bool:
    return needle in " ".join(name_tokens(hay)) or needle in str(hay or "").lower()


def search_transactions(store, cfg, mode: str, text: str, *, all_periods: bool = False,
                        add_prefix: bool = True, period: Any = None) -> list[dict]:
    """Search by amount, beneficiary name or the teaching-area phone of a missionary."""
    text = text.strip()
    if not text:
        raise ValueError("Enter a search.")
    if mode == "auto":
        mode = detect_mode(text)
        if mode == "phone":                       # legacy shortcut: n123 = contains, nn12 = prefix + digits
            add_prefix = text.lower().startswith("nn")
            text = re.sub(r"^n+", "", text, flags=re.I)
    period = current_period(cfg) if period is None else period
    rows = store.list("transactions") if all_periods else period_transactions(store, period)

    if mode == "amount":
        amount = parse_amount(text)
        hits = [r for r in rows if abs(_amount(r)) == amount]
    elif mode == "name":
        needle = " ".join(name_tokens(text)) or text.lower()
        hits = [r for r in rows if _contains(r.get("beneficiary"), needle)]
    elif mode == "phone":
        digits = re.sub(r"\D", "", text)
        if not digits:
            raise ValueError("Enter a phone number.")
        prefix = str(cfg.get("working_fund.phone_prefix") or "") if add_prefix else ""
        want = f"{prefix}{digits}"
        people = [m for m in store.list("missionaries") if want in re.sub(r"\D", "", str(m.get("area_phone") or ""))]
        names: set[str] = set()
        for m in people:
            for part in (m.get("first_name"), m.get("last_name")):
                names.update(t for t in name_tokens(part) if len(t) > 1)
        hits = [r for r in rows if names & set(name_tokens(r.get("beneficiary")))]
    else:
        raise ValueError(f"Unknown search mode '{mode}'.")
    hits.sort(key=lambda r: abs(_amount(r)), reverse=True)
    return hits


def validate_new_transaction(f: dict) -> dict:
    """Clean the 'Add transaction' form. Raises ValueError with a user-facing message."""
    beneficiary = (f.get("beneficiary") or "").strip()
    description = (f.get("description") or "").strip()
    if not beneficiary:
        raise ValueError("Enter the beneficiary.")
    if not description:
        raise ValueError("Enter a description.")
    amount = parse_amount(f.get("amount"))
    if amount <= 0:
        raise ValueError("Amount must be more than zero.")
    code = str(f.get("account") or "").strip()
    if not accounts.is_valid(code):
        raise ValueError("Choose an account.")
    method = method_key(f.get("method"))
    if not method:
        raise ValueError("Choose a method.")
    date = f.get("date")
    if not isinstance(date, dt.date):
        date = parse_dmy(str(date))
    return {"beneficiary": beneficiary, "description": description, "amount": amount,
            "account_code": accounts.get(code).code, "method": method,
            "wave_account": (f.get("wave_account") or "").strip() if method == "wave" else "",
            "notes": (f.get("notes") or "").strip(), "date": date}


def add_transaction(store, cfg, fields: dict) -> dict:
    """Insert one transaction into the current period (the legacy 'y' option of the troubleshooting tool)."""
    f = validate_new_transaction(fields)
    period = current_period(cfg)
    if not period:
        raise ValueError("Set the period first.")
    return store.insert("transactions", {**f, "period": period, "source": "manual",
                                         "recorded_at": dt.datetime.now().replace(microsecond=0)})


def wave_account_names(store) -> list[str]:
    return [str(r["name"]) for r in store.list("wave_accounts") if r.get("active") is not False and r.get("name")]
