"""Receipts of a recorded transaction (add, remove, print) and printing records from a list.

Used by the Data Editor and the Transactions tab.
"""
from __future__ import annotations

import io
import tkinter as tk
from tkinter import filedialog, ttk
from typing import Callable

from ..core.office import fmt_amount
from ..tasks import wf_records as wr
from ..tasks import working_fund as wf
from . import dialogs, theme
from .widgets import HoverZoom, StatusLabel

THUMB = (170, 210)
CAPTIONS = {"main": "Receipt", "second": "Wave or Orange"}


def _preview(data: bytes) -> bytes:
    """Image bytes for a thumbnail (first page of a PDF)."""
    if data[:4] == b"%PDF":
        from ..tasks.wf_cloud import pdf_to_pngs
        pages = pdf_to_pngs(data, zoom=1.0, limit=1)
        return pages[0] if pages else b""
    return data


def _photo(data: bytes, size: tuple[int, int]):
    try:
        from PIL import Image, ImageTk
        img = Image.open(io.BytesIO(data))
        img.thumbnail(size)
        return ImageTk.PhotoImage(img)
    except Exception:  # noqa: BLE001
        return None


def print_rows(widget, app, rows: list[dict], on_done: Callable[[list[dict]], None] | None = None,
               ask: bool = True) -> None:
    """Print (or reprint) the records of the given transactions in the background."""
    rows = [r for r in rows if r.get("id")]
    if not rows:
        dialogs.error(widget, "Select transactions first.", "Print")
        return
    if len(rows) > 1:                   # chosen one by one, a record is always printed
        wanted = [r for r in rows if r.get("receipt_status") != "none"]
        skipped, rows = len(rows) - len(wanted), wanted
        if not rows:
            dialogs.error(widget, "None of these need a receipt.", "Print")
            return
    else:
        skipped = 0
    waiting = [r for r in rows if not wr.receipt_items(r)]
    if ask:
        msg = f"Print {len(rows)} record(s)?"
        if waiting:
            msg += f"\n\n{len(waiting)} of them have no receipt attached."
        if skipped:
            msg += f"\n\n{skipped} more need no receipt and are skipped."
        if not dialogs.confirm(widget, msg, "Print"):
            return
    cfg, store = app.cfg, app.store
    app.runner.run(lambda ctx: wr.print_records(ctx, cfg, store, rows), name="Print records",
                   on_success=lambda done: on_done(done) if on_done else None,
                   on_error=lambda e: dialogs.error(widget, str(e), "Print"))


def print_cover(widget, app, rows: list[dict]) -> None:
    """Print a signed cover sheet listing the given transactions."""
    from ..tasks import wf_close
    from ..tasks.wf_print import output_html
    rows = [r for r in rows if r.get("id")]
    if not rows:
        dialogs.error(widget, "No transactions.", "Cover")
        return
    if not dialogs.confirm(widget, f"Print a cover sheet for {len(rows)} transaction(s)?", "Cover"):
        return
    cfg = app.cfg
    page = wf_close.cover_html(cfg, rows)
    app.runner.run(lambda ctx: ctx.ok(f"Cover sheet {output_html(ctx, cfg, page, 'cover', keep=True)}."),
                   name="Cover sheet", on_error=lambda e: dialogs.error(widget, str(e), "Cover"))


class ReceiptsDialog(tk.Toplevel):
    """The receipts attached to one transaction: add photos or PDFs, remove, set the receipt status, print."""

    def __init__(self, parent, app, row: dict, on_change: Callable[[dict], None] | None = None):
        super().__init__(parent)
        self.app, self.store, self.on_change = app, app.store, on_change
        self.row = self.store.get("transactions", row["id"]) or row
        self.title("Receipts")
        self.transient(parent.winfo_toplevel())
        self.geometry("900x620")
        self.minsize(640, 460)
        theme.track(self)
        self._images: list = []
        outer = ttk.Frame(self, padding=14)
        outer.pack(fill="both", expand=True)
        self.head = ttk.Label(outer, font=("Segoe UI", 11, "bold"))
        self.head.pack(anchor="w")
        self.sub = ttk.Label(outer)
        self.sub.pack(anchor="w", pady=(2, 8))
        self.grid_box = ttk.Frame(outer)
        self.grid_box.pack(fill="both", expand=True)
        self.zoom = HoverZoom(self)
        bar = ttk.Frame(outer)
        bar.pack(fill="x", pady=(10, 0))
        self.add_btn = ttk.Button(bar, text="Add...", style="Accent.TButton", command=self.add)
        self.add_btn.pack(side="left")
        self.print_btn = ttk.Button(bar, text="Print", command=self.print_record)
        self.print_btn.pack(side="left", padx=6)
        self.receipt_status = tk.StringVar()
        for value, label in (("waiting", "Waiting"), ("complete", "Complete"), ("none", "None")):
            ttk.Radiobutton(bar, text=label, value=value, variable=self.receipt_status,
                            command=self.set_status).pack(side="left", padx=(12, 0))
        ttk.Button(bar, text="Close", command=self.destroy).pack(side="right")
        self.status = StatusLabel(outer, wraplength=760)
        self.status.pack(fill="x", pady=(6, 0))
        self.bind("<Escape>", lambda e: self.destroy())
        self._fill()
        self.grab_set()

    def _fill(self) -> None:
        r = self.row
        no = wf.number_text(r.get("number"))
        self.head.configure(text=f"{f'No. {no}     ' if no else ''}{r.get('beneficiary') or ''}")
        printed = str(r.get("printed_at") or "").replace("T", " ")[:16]
        self.sub.configure(text=f"{fmt_amount(r.get('amount') or 0)}     {r.get('description') or ''}"
                                + (f"     Printed {printed}" if printed else ""))
        self.receipt_status.set(r.get("receipt_status") or "")
        for w in self.grid_box.winfo_children():
            w.destroy()
        self._images = []
        items = wr.receipt_items(r)
        if not items:
            ttk.Label(self.grid_box, text="No receipts").grid(row=0, column=0, sticky="w")
        per_row = 4
        for i, (key, name) in enumerate(items):
            cell = ttk.Frame(self.grid_box, padding=(0, 0, 12, 12))
            cell.grid(row=i // per_row, column=i % per_row, sticky="n")
            data = wr.read_file(name)
            shown = _preview(data) if data else b""
            ph = _photo(shown, THUMB) if shown else None
            if ph is not None:
                self._images.append(ph)
                lbl = tk.Label(cell, image=ph, borderwidth=1, relief="solid")
                lbl.pack()
                self.zoom.attach(lbl, shown)
            else:
                ttk.Label(cell, text="Missing" if not data else "No preview", width=22).pack()
            caption = CAPTIONS.get(key, "Receipt")
            ttk.Label(cell, text=caption).pack(anchor="w", pady=(3, 0))
            ttk.Button(cell, text="Remove", command=lambda k=key: self.remove(k)).pack(anchor="w", pady=(2, 0))

    def _changed(self, row: dict) -> None:
        self.row = row
        self._fill()
        if self.on_change:
            self.on_change(row)

    def add(self) -> None:
        paths = filedialog.askopenfilenames(parent=self, title="Add receipts", filetypes=[
            ("Photos or PDF", " ".join(f"*{e}" for e in wr.RECEIPT_TYPES)), ("All files", "*.*")])
        if not paths:
            return
        row, added = self.row, 0
        for p in paths:
            try:
                row = wr.add_receipt(self.store, row, p)
                added += 1
            except (OSError, ValueError) as e:
                self.status.show(str(e), "error")
        if added:
            self._changed(row)
            self.status.show(f"Added {added}")

    def remove(self, key: str) -> None:
        if not dialogs.confirm(self, "Remove this receipt from the transaction?", "Remove"):
            return
        try:
            self._changed(wr.remove_receipt(self.store, self.row, key))
        except Exception as e:  # noqa: BLE001
            self.status.show(str(e), "error")

    def set_status(self) -> None:
        try:
            wr.set_receipt_status(self.store, [self.row], self.receipt_status.get())
            self._changed(self.store.get("transactions", self.row["id"]) or self.row)
        except Exception as e:  # noqa: BLE001
            self.status.show(str(e), "error")

    def print_record(self) -> None:
        def done(rows):
            if rows and self.winfo_exists():
                self._changed(rows[0])
        print_rows(self, self.app, [self.row], on_done=done, ask=False)
