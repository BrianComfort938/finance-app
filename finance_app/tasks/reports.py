"""Reports. Pure functions take plain rows (lists of dicts as returned by ``store.list``) and return a
``Report``; ``run_report(store, key, params)`` fetches the rows and calls the right function.

Report keys (must match REPORTS in ui/app.py):
  expenses_by_account, monthly_expenses, check_register, wave_cash, utility_history,
  sacred_history, period_summary
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

# (key, heading, width, anchor, kind)   kind: text | money | int
ColSpec = tuple[str, str, int, str, str]

DEPT_CATEGORY = {"400": "Support", "000": "Admin", "480": "Couples", "600": "Vehicles", "900": "Other"}

REPORT_TITLES = {
    "expenses_by_account": "Accounts",
    "monthly_expenses": "Months",
    "check_register": "Checks",
    "wave_cash": "Balances",
    "utility_history": "Bills",
    "sacred_history": "Allotments",
    "period_summary": "Periods",
}

# parameters each report accepts (the tab shows only these)
REPORT_PARAMS = {
    "expenses_by_account": ("period", "date_from", "date_to"),
    "monthly_expenses": ("year",),
    "check_register": ("status", "date_from", "date_to"),
    "wave_cash": (),
    "utility_history": ("kind", "date_from", "date_to"),
    "sacred_history": ("date_from", "date_to"),
    "period_summary": (),
}


@dataclass
class Report:
    key: str
    title: str
    columns: list[ColSpec]
    rows: list[dict] = field(default_factory=list)
    totals: dict | None = None
    chart: list[tuple[str, int]] = field(default_factory=list)
    chart_title: str = ""
    subtitle: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def money_keys(self) -> list[str]:
        return [c[0] for c in self.columns if c[4] == "money"]


# ---------------------------------------------------------------------------- helpers
def period_key(p: Any) -> str:
    """'7', '07', '007' -> '007'. Non-numeric periods are kept as typed."""
    s = str(p if p is not None else "").strip()
    return f"{int(s):03d}" if s.isdigit() else s


def _iso(d: Any) -> str:
    """Date-ish value -> 'YYYY-MM-DD' ('' if empty/unknown)."""
    if d is None or d == "":
        return ""
    if isinstance(d, dt.datetime):
        return d.date().isoformat()
    if isinstance(d, dt.date):
        return d.isoformat()
    s = str(d).strip()
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[:10]
    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def parse_param_date(text: str | None) -> str:
    """User input dd/mm/yyyy (or ISO) -> ISO; '' when blank. Raises ValueError for junk."""
    if text is None or not str(text).strip():
        return ""
    iso = _iso(text)
    if not iso:
        raise ValueError(f"'{text}' is not a date (use dd/mm/yyyy)")
    return iso


def _in_range(d: str, date_from: str = "", date_to: str = "") -> bool:
    if date_from and (not d or d < date_from):
        return False
    if date_to and (not d or d > date_to):
        return False
    return True


def _amt(v: Any) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        try:
            return int(round(float(str(v).replace(",", "").replace(" ", ""))))
        except (TypeError, ValueError):
            return 0


def _accounts_map(accounts: Iterable[dict]) -> dict[str, dict]:
    out = {}
    for a in accounts or []:
        code = str(a.get("code") or "").strip()
        if code:
            out[code.zfill(2) if code.isdigit() else code] = a
    return out


def _norm_code(code: Any) -> str:
    s = str(code or "").strip()
    return s.zfill(2) if s.isdigit() else s


def _category(acct: dict | None) -> str:
    if not acct:
        return "(no account)"
    return acct.get("category") or DEPT_CATEGORY.get(str(acct.get("dept_id") or ""), "Other")


def _range_text(date_from: str, date_to: str) -> str:
    if date_from and date_to:
        return f"{date_from} to {date_to}"
    if date_from:
        return f"from {date_from}"
    if date_to:
        return f"up to {date_to}"
    return ""


# ---------------------------------------------------------------------------- reports
def expenses_by_account(transactions: list[dict], accounts: list[dict], period: str = "",
                        date_from: str = "", date_to: str = "") -> Report:
    amap = _accounts_map(accounts)
    want = period_key(period) if period else ""
    groups: dict[str, dict] = {}
    for t in transactions:
        if want and period_key(t.get("period")) != want:
            continue
        if not _in_range(_iso(t.get("date")), date_from, date_to):
            continue
        code = _norm_code(t.get("account_code"))
        a = amap.get(code)
        g = groups.setdefault(code, {
            "code": code or "-", "numbers": f"{a.get('dept_id', '')}-{a.get('account', '')}" if a else "",
            "name": (a or {}).get("name") or ("(no account)" if not code else "(unknown code)"),
            "count": 0, "total": 0})
        g["count"] += 1
        g["total"] += _amt(t.get("amount"))
    rows = sorted(groups.values(), key=lambda r: -abs(r["total"]))
    total = sum(r["total"] for r in rows)
    sub = " | ".join(x for x in (f"Period {want}" if want else "", _range_text(date_from, date_to)) if x)
    return Report(
        "expenses_by_account", REPORT_TITLES["expenses_by_account"],
        [("code", "Code", 60, "w", "text"), ("numbers", "Number", 90, "w", "text"),
         ("name", "Name", 320, "w", "text"), ("count", "Lines", 60, "e", "int"),
         ("total", "Total", 120, "e", "money")],
        rows, {"code": "Total", "count": sum(r["count"] for r in rows), "total": total},
        [(f"{r['code']} {r['name']}", r["total"]) for r in rows], "Accounts", sub or "All")


def monthly_expenses(transactions: list[dict], accounts: list[dict], year: str = "") -> Report:
    amap = _accounts_map(accounts)
    months: dict[str, dict[str, int]] = {}
    cats: set[str] = set()
    for t in transactions:
        d = _iso(t.get("date"))
        if not d or (year and not d.startswith(str(year).strip())):
            continue
        m = d[:7]
        cat = _category(amap.get(_norm_code(t.get("account_code"))))
        cats.add(cat)
        months.setdefault(m, {})
        months[m][cat] = months[m].get(cat, 0) + _amt(t.get("amount"))
    order = sorted(cats)
    keys = {c: "c_" + "".join(ch for ch in c.lower() if ch.isalnum()) for c in order}
    rows = []
    for m in sorted(months):
        r = {"month": m}
        for c in order:
            r[keys[c]] = months[m].get(c, 0)
        r["total"] = sum(months[m].values())
        rows.append(r)
    totals = {"month": "Total", "total": sum(r["total"] for r in rows)}
    for c in order:
        totals[keys[c]] = sum(r[keys[c]] for r in rows)
    cols: list[ColSpec] = [("month", "Month", 90, "w", "text")]
    cols += [(keys[c], c, 110, "e", "money") for c in order]
    cols.append(("total", "Total", 120, "e", "money"))
    return Report("monthly_expenses", REPORT_TITLES["monthly_expenses"], cols, rows, totals,
                  [(r["month"], r["total"]) for r in rows], "Months",
                  f"Year {year}" if year else "All")


def check_register(checks: list[dict], status: str = "", date_from: str = "", date_to: str = "",
                   accounts_list: list[dict] | None = None) -> Report:
    rows = []
    by_status: dict[str, int] = {}
    for c in checks:
        if status and (c.get("status") or "") != status:
            continue
        d = _iso(c.get("date"))
        if not _in_range(d, date_from, date_to):
            continue
        rows.append({"date": d, "check_number": c.get("check_number") or "", "vendor": c.get("vendor") or "",
                     "description": c.get("description") or "", "amount": _amt(c.get("amount")),
                     "account_code": c.get("account_code") or "", "payment_type": c.get("payment_type") or "",
                     "status": c.get("status") or "", "journal_ref": c.get("journal_ref") or ""})
        st = c.get("status") or "(none)"
        by_status[st] = by_status.get(st, 0) + _amt(c.get("amount"))
    for r in rows:
        a = _accounts_map(accounts_list).get(_norm_code(r.get("account_code"))) if accounts_list else None
        r["account_number"] = f"{a.get('dept_id', '')}-{a.get('account', '')}" if a else ""
        r["account_name"] = (a or {}).get("name", "")
    rows.sort(key=lambda r: (r["date"], str(r["check_number"])))
    sub = " | ".join(x for x in (f"Status: {status}" if status else "", _range_text(date_from, date_to)) if x)
    return Report(
        "check_register", REPORT_TITLES["check_register"],
        [("date", "Date", 90, "w", "text"), ("check_number", "Check", 80, "w", "text"),
         ("vendor", "Payee", 200, "w", "text"), ("description", "Description", 240, "w", "text"),
         ("amount", "Amount", 110, "e", "money"), ("account_code", "Code", 60, "w", "text"),
         ("account_number", "Number", 90, "w", "text"), ("account_name", "Name", 200, "w", "text"),
         ("payment_type", "Type", 80, "w", "text"), ("status", "Status", 80, "w", "text"),
         ("journal_ref", "Journal", 90, "w", "text")],
        rows, {"date": "Total", "check_number": f"{len(rows)} checks", "amount": sum(r["amount"] for r in rows)},
        sorted(by_status.items(), key=lambda kv: -kv[1]), "Status", sub or "All")


def wave_cash(cash_counts: list[dict], wave_accounts: list[dict], transfers: list[dict],
              transactions: list[dict]) -> Report:
    """Expected balance per Wave account vs the latest count, plus cash and Orange from the latest count."""
    latest = None
    for c in cash_counts:
        if latest is None or str(c.get("counted_at") or "") > str(latest.get("counted_at") or ""):
            latest = c
    counted_wave = (latest or {}).get("wave") or {}
    if not isinstance(counted_wave, dict):
        counted_wave = {}
    counted_wave_l = {str(k).strip().lower(): _amt(v) for k, v in counted_wave.items()}
    actives = [w for w in wave_accounts if w.get("active") is not False]
    names_l = {str(w.get("name") or "").strip().lower(): w for w in actives}
    rows = []
    notes = []
    for w in actives:
        name = str(w.get("name") or "")
        key = name.strip().lower()
        since = _iso(w.get("opening_date"))
        t_in = t_out = fees = 0
        for tr in transfers:
            if since and _iso(tr.get("date")) and _iso(tr.get("date")) < since:
                continue
            frm = str(tr.get("from_account") or "").strip().lower()
            to = str(tr.get("to_account") or "").strip().lower()
            if to == key:
                t_in += _amt(tr.get("amount"))
            if frm == key:
                t_out += _amt(tr.get("amount"))
                fees += _amt(tr.get("fee"))
        paid = 0
        for t in transactions:
            if (t.get("method") or "") != "wave":
                continue
            wa = str(t.get("wave_account") or "").strip().lower()
            if wa != key and not (not wa and len(actives) == 1):
                continue
            if since and _iso(t.get("date")) and _iso(t.get("date")) < since:
                continue
            paid += _amt(t.get("amount"))
        expected = _amt(w.get("opening_balance")) + t_in - t_out - fees - paid
        counted = counted_wave_l.get(key)
        rows.append({"name": name, "kind": "Wave", "opening": _amt(w.get("opening_balance")), "transfers_in": t_in,
                     "transfers_out": t_out, "fees": fees, "payments": paid, "expected": expected,
                     "counted": counted, "difference": (counted - expected) if counted is not None else None})
    if len(actives) != 1:
        unassigned = sum(_amt(t.get("amount")) for t in transactions
                         if (t.get("method") or "") == "wave"
                         and str(t.get("wave_account") or "").strip().lower() not in names_l)
        if unassigned:
            notes.append(f"Unassigned Wave payments {unassigned:,}")
            rows.append({"name": "Unassigned", "kind": "Wave", "payments": unassigned,
                         "expected": -unassigned})
    if latest:
        rows.append({"name": "Cash", "kind": "Cash", "counted": _amt(latest.get("cash_total"))})
        rows.append({"name": "Orange", "kind": "Orange", "counted": _amt(latest.get("orange"))})
        notes.append(f"Counted {str(latest.get('counted_at') or '').replace('T', ' ')[:16]}"
                     f", period {latest.get('period') or '-'}")
    else:
        notes.append("No count")
    totals = {"name": "Total",
              "expected": sum(_amt(r.get("expected")) for r in rows),
              "counted": sum(_amt(r.get("counted")) for r in rows if r.get("counted") is not None)}
    chart = [(r["name"], _amt(r.get("counted") if r.get("counted") is not None else r.get("expected")))
             for r in rows]
    return Report(
        "wave_cash", REPORT_TITLES["wave_cash"],
        [("name", "Account", 220, "w", "text"), ("kind", "Kind", 60, "w", "text"),
         ("opening", "Opening", 100, "e", "money"), ("transfers_in", "In", 100, "e", "money"),
         ("transfers_out", "Out", 100, "e", "money"), ("fees", "Fees", 80, "e", "money"),
         ("payments", "Payments", 100, "e", "money"), ("expected", "Expected", 110, "e", "money"),
         ("counted", "Counted", 110, "e", "money"), ("difference", "Difference", 100, "e", "money")],
        rows, totals, chart, "Balances", "", notes)


def utility_history(bills: list[dict], kind: str = "", date_from: str = "", date_to: str = "") -> Report:
    groups: dict[tuple, dict] = {}
    by_apt: dict[str, int] = {}
    for b in bills:
        if kind and (b.get("kind") or "") != kind:
            continue
        d = _iso(b.get("found_at")) or _iso(b.get("due_date"))
        if not _in_range(d, date_from, date_to):
            continue
        apt = b.get("apartment") or b.get("apartment_code") or b.get("meter") or "(unknown)"
        month = d[:7] if d else "(no date)"
        g = groups.setdefault((apt, b.get("kind") or "", month), {
            "apartment": apt, "kind": b.get("kind") or "", "month": month, "count": 0, "total": 0,
            "paid": 0, "unpaid": 0})
        a = _amt(b.get("amount"))
        g["count"] += 1
        g["total"] += a
        if (b.get("status") or "unpaid") == "paid":
            g["paid"] += a
        elif (b.get("status") or "unpaid") == "unpaid":
            g["unpaid"] += a
        by_apt[apt] = by_apt.get(apt, 0) + a
    rows = sorted(groups.values(), key=lambda r: (r["apartment"], r["kind"], r["month"]))
    totals = {"apartment": "Total", "count": sum(r["count"] for r in rows),
              "total": sum(r["total"] for r in rows), "paid": sum(r["paid"] for r in rows),
              "unpaid": sum(r["unpaid"] for r in rows)}
    sub = " | ".join(x for x in (kind.capitalize() if kind else "", _range_text(date_from, date_to)) if x)
    return Report(
        "utility_history", REPORT_TITLES["utility_history"],
        [("apartment", "Apartment", 240, "w", "text"), ("kind", "Kind", 60, "w", "text"),
         ("month", "Month", 80, "w", "text"), ("count", "Bills", 60, "e", "int"),
         ("total", "Total", 110, "e", "money"), ("paid", "Paid", 110, "e", "money"),
         ("unpaid", "Unpaid", 110, "e", "money")],
        rows, totals, sorted(by_apt.items(), key=lambda kv: -kv[1]), "Apartments", sub or "All")


def sacred_history(payments: list[dict], date_from: str = "", date_to: str = "") -> Report:
    groups: dict[tuple, dict] = {}
    by_date: dict[str, int] = {}
    for p in payments:
        d = _iso(p.get("date"))
        if not _in_range(d, date_from, date_to):
            continue
        cat = p.get("category") or "(none)"
        g = groups.setdefault((d, cat), {"date": d or "(no date)", "category": cat, "count": 0, "total": 0,
                                         "paid": 0, "failed": 0})
        a = _amt(p.get("amount"))
        g["count"] += 1
        g["total"] += a
        st = p.get("status") or ""
        if st == "paid":
            g["paid"] += a
        elif st == "failed":
            g["failed"] += a
        by_date[d or "(no date)"] = by_date.get(d or "(no date)", 0) + a
    rows = sorted(groups.values(), key=lambda r: (r["date"], r["category"]))
    totals = {"date": "Total", "count": sum(r["count"] for r in rows), "total": sum(r["total"] for r in rows),
              "paid": sum(r["paid"] for r in rows), "failed": sum(r["failed"] for r in rows)}
    return Report(
        "sacred_history", REPORT_TITLES["sacred_history"],
        [("date", "Date", 100, "w", "text"), ("category", "Category", 140, "w", "text"),
         ("count", "Missionaries", 90, "e", "int"), ("total", "Total", 120, "e", "money"),
         ("paid", "Paid", 120, "e", "money"), ("failed", "Failed", 110, "e", "money")],
        rows, totals, sorted(by_date.items()), "Dates", _range_text(date_from, date_to) or "All")


def period_summary(transactions: list[dict], fund_periods: list[dict], default_start: int = 0) -> Report:
    starts = {period_key(f.get("period")): f for f in fund_periods if f.get("period") not in (None, "")}
    groups: dict[str, dict] = {}
    for t in transactions:
        p = period_key(t.get("period"))
        g = groups.setdefault(p, {"spent": 0, "count": 0, "first": "", "last": ""})
        g["spent"] += _amt(t.get("amount"))
        g["count"] += 1
        d = _iso(t.get("date"))
        if d:
            g["first"] = min(g["first"], d) if g["first"] else d
            g["last"] = max(g["last"], d)
    rows = []
    for p in sorted(set(groups) | set(starts)):
        g = groups.get(p, {"spent": 0, "count": 0, "first": "", "last": ""})
        f = starts.get(p) or {}
        start = _amt(f.get("start_amount")) if f.get("start_amount") is not None else int(default_start or 0)
        rows.append({"period": p, "start": start, "spent": g["spent"], "remaining": start - g["spent"],
                     "count": g["count"], "first": g["first"], "last": g["last"],
                     "closed_on": _iso(f.get("closed_on"))})
    rows.sort(key=lambda r: r["period"], reverse=True)
    totals = {"period": "Total", "spent": sum(r["spent"] for r in rows), "count": sum(r["count"] for r in rows)}
    return Report(
        "period_summary", REPORT_TITLES["period_summary"],
        [("period", "Period", 70, "w", "text"), ("start", "Start", 120, "e", "money"),
         ("spent", "Spent", 120, "e", "money"), ("remaining", "Remaining", 120, "e", "money"),
         ("count", "Lines", 60, "e", "int"), ("first", "First", 90, "w", "text"),
         ("last", "Last", 90, "w", "text"), ("closed_on", "Closed", 90, "w", "text")],
        rows, totals, [(r["period"], r["spent"]) for r in sorted(rows, key=lambda r: r["period"])],
        "Periods", "")


# ---------------------------------------------------------------------------- store wrapper
def run_report(store, key: str, params: dict | None = None, default_start: int = 0) -> Report:
    p = dict(params or {})
    df, dto = p.get("date_from", ""), p.get("date_to", "")
    if key == "expenses_by_account":
        return expenses_by_account(store.list("transactions"), store.list("accounts", include_voided=True),
                                   p.get("period", ""), df, dto)
    if key == "monthly_expenses":
        return monthly_expenses(store.list("transactions"), store.list("accounts"), p.get("year", ""))
    if key == "check_register":
        return check_register(store.list("checks"), p.get("status", ""), df, dto, store.list("accounts"))
    if key == "wave_cash":
        return wave_cash(store.list("cash_counts"), store.list("wave_accounts"), store.list("wave_transfers"),
                         store.list("transactions"))
    if key == "utility_history":
        return utility_history(store.list("utility_bills"), p.get("kind", ""), df, dto)
    if key == "sacred_history":
        return sacred_history(store.list("sacred_fund_payments"), df, dto)
    if key == "period_summary":
        return period_summary(store.list("transactions"), store.list("fund_periods"), default_start)
    raise KeyError(f"Unknown report '{key}'")


def export_report(report: Report, path: Path) -> Path:
    """Write the report to an Excel workbook (title, header, rows, totals, number formats)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = report.title[:31]
    ws.append([report.title])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([report.subtitle or ""])
    ws.append([f"Generated {dt.datetime.now():%d/%m/%Y %H:%M}"])
    ws.append([])
    ws.append([c[1] for c in report.columns])
    header_row = ws.max_row
    for cell in ws[header_row]:
        cell.font = Font(bold=True)
    for r in report.rows:
        ws.append([r.get(c[0]) for c in report.columns])
    if report.totals:
        ws.append([report.totals.get(c[0]) for c in report.columns])
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=True)
    for i, c in enumerate(report.columns, 1):
        letter = ws.cell(header_row, i).column_letter
        ws.column_dimensions[letter].width = max(9, min(60, c[2] // 7))
        if c[4] in ("money", "int"):
            for row in ws.iter_rows(min_row=header_row + 1, min_col=i, max_col=i):
                row[0].number_format = "#,##0"
    for n in report.notes:
        ws.append([])
        ws.append([n])
    ws.freeze_panes = ws.cell(header_row + 1, 1)
    path = Path(path)
    wb.save(path)
    return path
