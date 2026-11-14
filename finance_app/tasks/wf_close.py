"""Cash count, Wave balances, reconciliation and period close.

Ports working-fund ``local/prf_export.py`` (closure PRF), ``templates/period_transactions.html``,
the Review Page's cash count / fund start, and the old ``analyse.py`` balance history.
"""
from __future__ import annotations

import datetime as dt
import html
import os
import shutil
from pathlib import Path
from typing import Any, Iterable

from .. import OUTPUT_DIR, TEMPLATE_DIR
from ..core import accounts
from ..core.office import parse_amount
from ..core.runner import TaskContext
from . import working_fund as wf

PRF_TEMPLATE = TEMPLATE_DIR / "working_fund" / "prf_template.xlsx"
CLOSURE_DIR = OUTPUT_DIR / "closures"
PR_SHEET, WF_SHEET, CC_SHEET = "Payment Request", "Working Fund", "Cash Count"
GL_FIRST_ROW, GL_LAST_ROW = 39, 63
COL_B, COL_C, COL_D, COL_E, COL_L, COL_S = 2, 3, 4, 5, 12, 19

# Cash Count sheet rows: (row, value, kind) - same as the working-fund project
CASH_ROWS = [
    (3, 10000, "note"), (4, 5000, "note"), (5, 2000, "note"), (6, 1000, "note"),
    (7, 500, "note"), (8, 500, "coin"), (9, 200, "coin"), (10, 100, "coin"),
    (11, 50, "coin"), (12, 25, "coin"), (13, 10, "coin"), (14, 5, "coin"),
]
WAVE_ROW, ORANGE_ROW = 16, 17
_MONTHS = ["", "JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY", "AUGUST", "SEPTEMBER",
           "OCTOBER", "NOVEMBER", "DECEMBER"]


def denom_key(row: int) -> str:
    """Counts are stored per Cash Count row ('3' = 10000 note, '7' = 500 note, '8' = 500 coin...)."""
    return str(row)


def denom_label(row: int, value: int, kind: str) -> str:
    return f"{value:,} {'note' if kind == 'note' else 'coin'}"


def _int(v: Any) -> int:
    if v in (None, ""):
        return 0
    try:
        return parse_amount(v)
    except ValueError:
        return 0


# =============================================================================== cash count
def cash_total(counts: dict) -> int:
    return sum(max(0, _int(counts.get(denom_key(r)))) * value for r, value, _k in CASH_ROWS)


def count_summary(counts: dict, wave: dict, orange: Any) -> dict:
    c = cash_total(counts)
    w = sum(_int(v) for v in (wave or {}).values())
    o = _int(orange)
    return {"cash_total": c, "wave_total": w, "orange": o, "total": c + w + o}


def save_cash_count(store, period: Any, counts: dict, wave: dict, orange: Any, notes: str = "") -> dict:
    clean_counts = {denom_key(r): _int(counts.get(denom_key(r))) for r, _v, _k in CASH_ROWS
                    if _int(counts.get(denom_key(r)))}
    clean_wave = {str(k): _int(v) for k, v in (wave or {}).items() if _int(v)}
    s = count_summary(clean_counts, clean_wave, orange)
    return store.insert("cash_counts", {"period": wf.norm_period(period), "counted_at": dt.datetime.now().replace(microsecond=0),
                                        "counts": clean_counts, "cash_total": s["cash_total"], "wave": clean_wave,
                                        "wave_total": s["wave_total"], "orange": s["orange"], "total": s["total"],
                                        "notes": notes})


def latest_cash_count(store, period: Any) -> dict | None:
    rows = store.list("cash_counts", filter=lambda r: wf.same_period(r.get("period"), period),
                      order_by="counted_at", descending=True)
    return rows[0] if rows else None


# =============================================================================== Wave accounts
def wave_balances(store, as_of: dt.date | None = None) -> list[dict]:
    """Balance of each Wave account: opening + transfers in - transfers out - fees - Wave spending since
    the opening date. Wave spending with no account chosen is shown on an 'Unassigned' line."""
    accts = [a for a in store.list("wave_accounts") if a.get("active") is not False]
    names = {str(a.get("name")) for a in accts}
    transfers = store.list("wave_transfers")
    txs = [t for t in store.list("transactions") if t.get("method") == "wave"]
    out = []
    for a in accts:
        name = str(a.get("name"))
        since = a.get("opening_date") or ""

        def after(d, since=since):
            return not since or (d or "") >= since

        t_in = sum(int(t.get("amount") or 0) for t in transfers if t.get("to_account") == name and after(t.get("date")))
        t_out = sum(int(t.get("amount") or 0) for t in transfers if t.get("from_account") == name and after(t.get("date")))
        fees = sum(int(t.get("fee") or 0) for t in transfers if t.get("from_account") == name and after(t.get("date")))
        spent = sum(int(t.get("amount") or 0) for t in txs if t.get("wave_account") == name and after(t.get("date")))
        opening = int(a.get("opening_balance") or 0)
        out.append({"name": name, "opening": opening, "in": t_in, "out": t_out, "fees": fees, "spent": spent,
                    "balance": opening + t_in - t_out - fees - spent})
    unassigned = sum(int(t.get("amount") or 0) for t in txs if (t.get("wave_account") or "") not in names)
    if unassigned:
        out.append({"name": "Unassigned", "opening": 0, "in": 0, "out": 0, "fees": 0,
                    "spent": unassigned, "balance": -unassigned})
    return out


def add_transfer(store, cfg, date: Any, from_account: str, to_account: str, amount: Any, fee: Any = 0,
                 description: str = "") -> dict:
    if not from_account or not to_account:
        raise ValueError("Choose From and To.")
    if from_account == to_account:
        raise ValueError("From and To must differ.")
    amt = parse_amount(amount)
    if amt <= 0:
        raise ValueError("Amount must be more than zero.")
    return store.insert("wave_transfers", {"date": date, "period": wf.current_period(cfg), "from_account": from_account,
                                           "to_account": to_account, "amount": amt, "fee": _int(fee),
                                           "description": description.strip()})


def reconciliation(summary: dict, count: dict | None) -> dict:
    """Remaining in the fund (start - spent) against the money counted (cash + Wave + Orange)."""
    remaining = int(summary["remaining"])
    counted = int(count["total"]) if count else None
    return {"start": summary["start"], "spent": summary["spent"], "remaining": remaining, "counted": counted,
            "difference": None if counted is None else counted - remaining}


# =============================================================================== closure PRF
def _series_acct(acc: accounts.Account) -> tuple[str, str]:
    return acc.dept, acc.acct


def date_range_text(rows: Iterable[dict]) -> str:
    stamps = sorted(s for s in ((r.get("date") or "") for r in rows) if s)
    if not stamps:
        return ""
    a, b = dt.date.fromisoformat(stamps[0][:10]), dt.date.fromisoformat(stamps[-1][:10])
    if a == b:
        return f"{a.day} {_MONTHS[a.month]} {a.year}"
    return f"{a.day} {_MONTHS[a.month]} TO {b.day} {_MONTHS[b.month]} {b.year}"


def fill_close(cfg, period: Any, totals: dict[str, int], cash_counts: dict, wave: Any, orange: Any,
               date_range: str = "", template: Path | None = None, out_dir: Path | None = None) -> dict:
    """Fill the working-fund closure PRF: account lines (Payment Request), cash count, mission + dates.

    Rows already in the template are matched on (dept, account); other accounts use spare rows.
    The GLBU comes from each account (or the mission default) and replaces the template's prefix.
    """
    from openpyxl import load_workbook

    template = Path(template or PRF_TEMPLATE)
    if not template.exists():
        raise FileNotFoundError(f"PRF template not found: {template}")
    out_dir = Path(out_dir or CLOSURE_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    mission_key = cfg.get("mission.cloud_key") or "mission"
    out_path = out_dir / f"PRF_{mission_key}_WF{wf.norm_period(period)}_{dt.datetime.now():%Y%m%d-%H%M%S}.xlsx"
    shutil.copyfile(template, out_path)

    default_glbu = str(cfg.get("finance.ledger_prefix") or "")
    unit = cfg.get("finance.unit_code") or ""
    wb = load_workbook(out_path)
    pr, cc, wfs = wb[PR_SHEET], wb[CC_SHEET], wb[WF_SHEET]

    row_by_key: dict[tuple[str, str], int] = {}
    spare: list[int] = []
    last_line = 0
    for r in range(GL_FIRST_ROW, GL_LAST_ROW + 1):
        d, e = pr.cell(r, COL_D).value, pr.cell(r, COL_E).value
        if d and e:
            row_by_key[(str(d)[-3:], str(e).strip())] = r
            try:
                last_line = max(last_line, int(pr.cell(r, COL_B).value))
            except (TypeError, ValueError):
                pass
        else:
            spare.append(r)
        pr.cell(r, COL_S).value = None

    written, unmapped = [], []
    for code, total in sorted(totals.items()):
        if not total:
            continue
        try:
            acc = accounts.get(code)
        except KeyError:
            unmapped.append({"code": code, "name": "(unknown account)", "total": int(total)})
            continue
        series, acct = _series_acct(acc)
        glbu = acc.ledger(default_glbu)
        want_d = f"{glbu}{series}"
        row = row_by_key.get((series, acct))
        if row is None:
            if not spare:
                unmapped.append({"code": code, "name": acc.name, "total": int(total)})
                continue
            row = spare.pop(0)
            last_line += 1
            pr.cell(row, COL_B).value = last_line
            pr.cell(row, COL_C).value = unit
            pr.cell(row, COL_D).value = int(want_d) if want_d.isdigit() else want_d
            pr.cell(row, COL_E).value = int(acct) if acct.isdigit() else acct
            pr.cell(row, COL_L).value = acc.name.upper()
            row_by_key[(series, acct)] = row
        elif str(pr.cell(row, COL_D).value or "") != want_d:
            # the template may belong to another mission: fix its GL prefix and wording
            pr.cell(row, COL_D).value = int(want_d) if want_d.isdigit() else want_d
            pr.cell(row, COL_L).value = acc.name.upper()
        pr.cell(row, COL_S).value = int(total)
        written.append({"code": code, "name": acc.name, "row": row, "total": int(total)})

    counted_cash = 0
    for r, value, _kind in CASH_ROWS:
        qty = max(0, _int((cash_counts or {}).get(denom_key(r))))
        cc.cell(r, COL_B).value = qty
        counted_cash += qty * value
    wave_total = sum(_int(v) for v in wave.values()) if isinstance(wave, dict) else _int(wave)
    orange_total = _int(orange)
    cc.cell(WAVE_ROW, COL_C).value = wave_total
    cc.cell(ORANGE_ROW, COL_C).value = orange_total
    if cfg.get("mission.name"):
        wfs["A3"] = cfg.get("mission.name")
    secretary = (cfg.get("mission.finance_secretary") or "").strip().upper()
    president = (cfg.get("mission.president") or "").strip().upper()
    if cfg.get("working_fund.account_line"):
        wfs["A4"] = cfg.get("working_fund.account_line")
    wfs["D4"] = f"Fund Custodian: {secretary}".strip()
    if cfg.get("working_fund.float"):
        wfs["J4"] = int(cfg.get("working_fund.float"))
    if secretary:
        pr["B67"] = secretary
        pr["B74"] = secretary
    if president:
        pr["H67"] = f"PRESIDENT {president}"
    if date_range:
        wfs["D3"] = date_range
    wb.active = wb.sheetnames.index(PR_SHEET)
    wb.save(out_path)
    wb.close()
    return {"path": out_path, "written": written, "unmapped": unmapped,
            "spent_total": sum(w["total"] for w in written), "counted_cash": counted_cash, "wave": wave_total,
            "orange": orange_total, "counted_total": counted_cash + wave_total + orange_total}


def make_closure(ctx: TaskContext, cfg, store, period: Any, open_file: bool = True) -> dict:
    rows = wf.period_transactions(store, period)
    totals = {a["code"]: a["total"] for a in wf.account_totals(rows) if a["code"]}
    count = latest_cash_count(store, period)
    if count is None:
        ctx.warn("No cash count saved for this period - the Cash Count sheet is left at zero.")
    res = fill_close(cfg, period, totals, (count or {}).get("counts") or {}, (count or {}).get("wave") or {},
                     (count or {}).get("orange") or 0, date_range_text(rows))
    for u in res["unmapped"]:
        ctx.warn(f"Not on the form (no free row / unknown account): {u['code']} {u['name']} {u['total']:,}")
    ctx.ok(f"Closure PRF written: {res['path'].name} ({len(res['written'])} account line(s), "
           f"{res['spent_total']:,} XOF).")
    if open_file and cfg.get("printing.mode") != "save":
        os.startfile(str(res["path"]))  # noqa: S606 - file we just wrote
    return res


# =============================================================================== period list / close
def period_html(cfg, period: Any, rows: list[dict], printed_at: dt.datetime | None = None) -> str:
    """Port of working-fund templates/period_transactions.html."""
    esc = html.escape
    total = sum(int(r.get("amount") or 0) for r in rows)
    body = []
    for i, r in enumerate(rows, 1):
        amt = int(r.get("amount") or 0)
        try:
            acct = accounts.get(r.get("account_code")).wf_label
        except KeyError:
            acct = r.get("account_code") or ""
        when = str(r.get("recorded_at") or r.get("date") or "")[:16].replace("T", " ")
        body.append(f"<tr><td>{i}</td><td>{esc(when)}</td><td>{esc(str(r.get('beneficiary') or ''))}</td>"
                    f"<td>{esc(acct)}</td><td>{esc(str(r.get('description') or ''))}</td>"
                    f"<td>{esc(str(r.get('method') or ''))}</td>"
                    f"<td class=\"amt{' neg' if amt < 0 else ''}\">{amt:,} XOF</td></tr>")
    printed = (printed_at or dt.datetime.now()).strftime("%Y-%m-%d %H:%M")
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<title>WF {esc(wf.norm_period(period))} - Transactions</title>
<style>@page {{ size: A4; margin: 0; }} * {{ box-sizing: border-box; }} html, body {{ margin: 0; }}
body {{ width: 788px; padding: 30px; font-family: Calibri, Arial, sans-serif; color: #1a2228;
  -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
.hd {{ display: flex; justify-content: space-between; align-items: flex-end; border-bottom: 2px solid #2d3c45;
  padding-bottom: 6px; margin-bottom: 8px; }}
.hd h1 {{ font-size: 15px; margin: 0; color: #2d3c45; }} .hd .meta {{ text-align: right; font-size: 9px; color: #555; line-height: 1.45; }}
.range {{ font-size: 11px; margin: 0 0 8px; }} .range b {{ color: #00618a; }}
table {{ width: 100%; border-collapse: collapse; table-layout: fixed; }}
th, td {{ border: 1px solid #b9c0c8; padding: 1px 4px; font-size: 8.5px; line-height: 1.15; text-align: left;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
th {{ background: #e9edf0; font-size: 7.5px; color: #2d3c45; text-transform: uppercase; }}
td.amt, th.amt {{ text-align: right; }} td.neg {{ color: #b3261e; }}
tbody tr:nth-child(even) td {{ background: #f6f8f9; }}
tfoot td {{ font-weight: bold; border-top: 2px solid #2d3c45; background: #eef2f4; }}</style></head>
<body><div class="hd"><h1>Working Fund - Closed Period Transactions</h1>
<div class="meta">{esc(cfg.get('mission.name') or '')}<br>WF period {esc(wf.norm_period(period))} &middot; printed {printed}</div></div>
<p class="range"><b>{len(rows)}</b> recorded transaction{'' if len(rows) == 1 else 's'} &nbsp;|&nbsp; {esc(date_range_text(rows) or '-')}</p>
<table><colgroup><col style="width:22px"><col style="width:96px"><col style="width:150px"><col style="width:150px">
<col><col style="width:52px"><col style="width:86px"></colgroup>
<thead><tr><th>#</th><th>Recorded</th><th>Beneficiary</th><th>Account</th><th>Description</th><th>Method</th>
<th class="amt">Amount</th></tr></thead><tbody>{''.join(body)}</tbody>
<tfoot><tr><td colspan="6" class="amt">TOTAL</td><td class="amt{' neg' if total < 0 else ''}">{total:,} XOF</td></tr></tfoot>
</table></body></html>"""


def log_balance(store, cfg, period: Any, note: str = "") -> dict:
    """Balance history line: money counted vs recorded expenses, difference = start - (expenses + counted)."""
    summary = wf.fund_summary(store, cfg, period)
    count = latest_cash_count(store, period)
    balance = int(count["total"]) if count else 0
    diff = wf.compute_difference(summary["start"], balance, summary["recorded_total"])
    return store.insert("balance_log", {"date": dt.date.today(), "period": wf.norm_period(period), "balance": balance,
                                        "expenses": summary["recorded_total"], "difference": diff, "notes": note})


def close_period(store, cfg, period: Any, prf_file: str = "", new_start: Any = None) -> str:
    """Mark ``period`` closed, open the next one (with its starting amount) and make it current."""
    period = wf.norm_period(period)
    nxt = wf.next_period(period)
    today = dt.date.today()
    row = wf.find_period_row(store, period)
    changes = {"closed_on": today}
    if prf_file:
        changes["prf_file"] = prf_file
    if row:
        store.update("fund_periods", row["id"], changes)
    else:
        store.insert("fund_periods", {"period": period, "start_amount": wf.fund_start(store, cfg, period),
                                      "opened_on": None, **changes})
    start = parse_amount(new_start) if new_start not in (None, "") else int(cfg.get("cloud.fund_start_default") or 0)
    if not wf.find_period_row(store, nxt):
        store.insert("fund_periods", {"period": nxt, "start_amount": start, "opened_on": today})
    cfg.set("working_fund.period", nxt)
    cfg.save()
    return nxt
