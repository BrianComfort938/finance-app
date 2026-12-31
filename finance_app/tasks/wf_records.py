"""Recorded working-fund transactions on paper: their receipt files, printing (and reprinting) the record,
and the receipt status.

A transaction saved without printing (Review > Save, or a receipt that comes later) is "waiting". When its
receipts are in, add them here and print it: it becomes "complete" with the time it was printed. A tiny one
(bank rounding, change that could not be given) is "none": nothing is expected and nothing is printed.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Iterable

from ..core import accounts
from ..core.runner import TaskContext
from . import working_fund as wf
from . import wf_cloud
from .wf_cloud import _safe_id, record_page
from .wf_print import output_html

RECEIPT_TYPES = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".pdf")
SLOTS = ("main", "second")


def attachments(row: dict) -> dict:
    """The record's ``receipts`` column: {main, second, extra: [...], signature, zone_pdf} (file names)."""
    att = row.get("receipts")
    if isinstance(att, str):
        try:
            att = json.loads(att)
        except ValueError:
            att = None
    return dict(att) if isinstance(att, dict) else {}


def receipt_items(row: dict) -> list[tuple[str, str]]:
    """[(key, file name)] of the receipts in print order: main, second, then the extra ones (extra:0, ...)."""
    att = attachments(row)
    out = [(k, str(att[k])) for k in SLOTS if att.get(k)]
    extra = att.get("extra") if isinstance(att.get("extra"), list) else []
    out += [(f"extra:{i}", str(n)) for i, n in enumerate(extra) if n]
    return out


def read_file(name: str, folder: Path | None = None) -> bytes:
    if not name:
        return b""
    path = Path(folder or wf_cloud.RECEIPT_DIR) / Path(str(name)).name      # never trust a stored path
    try:
        return path.read_bytes()
    except OSError:
        return b""


def add_receipt(store, row: dict, src: str | Path, folder: Path | None = None) -> dict:
    """Copy a photo or PDF into the receipts folder and attach it to the transaction. Returns the updated row."""
    src = Path(src)
    ext = src.suffix.lower()
    if ext not in RECEIPT_TYPES:
        raise ValueError("Choose a photo or a PDF.")
    data = src.read_bytes()
    if not data:
        raise ValueError(f"{src.name} is empty.")
    folder = Path(folder or wf_cloud.RECEIPT_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    att = attachments(store.get("transactions", row["id"]) or row)
    slot = next((k for k in SLOTS if not att.get(k)), "extra")
    base = f"{row.get('source') or 'manual'}_{_safe_id(str(row.get('cloud_id') or row['id']))}_{slot}"
    name, n = f"{base}{ext}", 1
    while (folder / name).exists():
        n += 1
        name = f"{base}{n}{ext}"
    (folder / name).write_bytes(data)
    if slot == "extra":
        att["extra"] = [x for x in (att.get("extra") or []) if x] + [name]
    else:
        att[slot] = name
    return store.update("transactions", row["id"], {"receipts": att})


def remove_receipt(store, row: dict, key: str) -> dict:
    """Detach a receipt (the file stays in the receipts folder). Returns the updated row."""
    att = attachments(store.get("transactions", row["id"]) or row)
    if key.startswith("extra:"):
        extra = list(att.get("extra") or [])
        i = int(key.split(":", 1)[1])
        if 0 <= i < len(extra):
            extra.pop(i)
        att["extra"] = extra
    else:
        att.pop(key, None)
    return store.update("transactions", row["id"], {"receipts": att or None})


def _date(row: dict) -> dt.date:
    for v in (row.get("date"), str(row.get("recorded_at") or "")[:10]):
        try:
            return dt.date.fromisoformat(str(v)[:10])
        except ValueError:
            continue
    return dt.date.today()


def record_html_for(row: dict, folder: Path | None = None, printed_at: dt.datetime | None = None) -> str:
    """The printed record of a stored transaction, with every receipt attached to it."""
    att = attachments(row)
    signature = None
    if att.get("signature"):
        try:
            signature = json.loads(read_file(att["signature"], folder) or b"null")
        except ValueError:
            signature = None
    receipts = [read_file(name, folder) for _k, name in receipt_items(row)]
    zone_pages = []
    if att.get("zone_pdf"):
        zone_pages = wf_cloud.pdf_to_pngs(read_file(att["zone_pdf"], folder))
    code = row.get("account_code") or ""
    try:
        acct = accounts.get(code).wf_label
    except KeyError:
        acct = code
    return record_page(beneficiary=str(row.get("beneficiary") or ""), method=str(row.get("method") or ""),
                       date=_date(row), account_label=acct, description=str(row.get("description") or ""),
                       amount=int(row.get("amount") or 0), period=wf.norm_period(row.get("period")),
                       record_id=str(row.get("id") or ""), number=row.get("number"),
                       source=str(row.get("source") or ""), signature=signature,
                       receipts=[r for r in receipts if r], zone_pages=zone_pages, printed_at=printed_at)


def print_records(ctx: TaskContext, cfg, store, rows: Iterable[dict]) -> list[dict]:
    """Print (or reprint) stored transactions; each one printed becomes complete. Returns the updated rows."""
    rows = list(rows)
    if not rows:
        raise ValueError("Select transactions first.")
    done = []
    for i, r in enumerate(rows, 1):
        ctx.check_cancelled()
        fresh = store.get("transactions", r["id"]) or r
        no = wf.number_text(fresh.get("number"))
        ctx.progress(i - 1, len(rows), f"No. {no}" if no else str(fresh.get("beneficiary") or ""))
        msg = output_html(ctx, cfg, record_html_for(fresh), f"record_{fresh.get('beneficiary') or 'transaction'}")
        updated = store.update("transactions", fresh["id"],
                               {"printed_at": dt.datetime.now().replace(microsecond=0), "receipt_status": "complete"},
                               undoable=False)
        ctx.ok(f"{f'No. {no} ' if no else ''}{fresh.get('beneficiary') or ''}: record {msg}.")
        done.append(updated)
    ctx.progress(len(rows), len(rows))
    return done


def set_receipt_status(store, rows: Iterable[dict], status: str) -> int:
    if status not in ("waiting", "complete", "none", ""):
        raise ValueError("Unknown receipt status.")
    n = 0
    for r in rows:
        store.update("transactions", r["id"], {"receipt_status": status or None})
        n += 1
    return n
