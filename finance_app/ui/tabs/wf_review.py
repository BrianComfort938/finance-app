"""Review Queue - approve working-fund transactions sent from the phone portal (and the old AWS app)."""
from __future__ import annotations

import datetime as dt
import io
import tkinter as tk
from tkinter import messagebox, ttk

from ...core import accounts
from ...core.office import fmt_amount
from ...tasks import wf_cloud
from ...tasks import working_fund as wf
from .. import theme
from ..base import BaseTab
from ..dialogs import choose
from ..widgets import AccountCombo, DataTable, DateEntry, HoverZoom, MapPanel, StatusLabel, section

METHOD_CHOICES = list(wf.METHODS.values())
THUMB = (140, 140)


def _photo(data: bytes, size: tuple[int, int]):
    """bytes -> ImageTk.PhotoImage scaled to fit ``size`` (None if it is not an image)."""
    try:
        from PIL import Image, ImageTk
        img = Image.open(io.BytesIO(data))
        img.thumbnail(size)
        return ImageTk.PhotoImage(img)
    except Exception:  # noqa: BLE001 - svg / broken image
        return None


class Tab(BaseTab):
    title = "Review"

    def build(self) -> None:
        self.header()
        self.queue: list[wf_cloud.PendingTx] = []
        self.sources: dict[str, object] = {}
        self.cur: wf_cloud.PendingTx | None = None
        self.edits: dict[str, dict] = {}
        self.excluded: dict[str, set] = {}
        self.history: list[dict] = []
        self._images: list = []
        self._loading_fields = False

        bar = ttk.Frame(self)
        bar.pack(fill="x")
        self.refresh_btn = ttk.Button(bar, text="Refresh", style="Accent.TButton", command=self.refresh)
        self.refresh_btn.pack(side="left")
        self.undo_btn = ttk.Button(bar, text="Undo", command=self.undo_last, state="disabled")
        self.undo_btn.pack(side="left", padx=6)
        ttk.Button(bar, text="Purge...", command=self.purge).pack(side="left")
        self.drive_btn = ttk.Button(bar, text="Drive", command=self.download_drive)
        self.drive_btn.pack(side="left", padx=6)
        self.period_lbl = ttk.Label(bar)
        self.period_lbl.pack(side="right")
        self.status = StatusLabel(self)
        self.status.pack(fill="x", pady=(6, 4))

        panes = ttk.PanedWindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True)
        left = ttk.Frame(panes)
        panes.add(left, weight=2)
        self.list = DataTable(left, [("date", "Date", 85), ("beneficiary", "Beneficiary", 160),
                                     ("amount", "Amount", 85, "e"), ("account", "Code", 45),
                                     ("number", "Number", 75), ("acct_name", "Name", 150),
                                     ("method", "Method", 60), ("source", "Source", 60)],
                              height=6, selectmode="browse", money_cols=("amount",), on_select=self._selected)
        for key, width in (("date", 80), ("beneficiary", 120), ("amount", 75), ("account", 40), ("number", 70),
                           ("method", 55), ("source", 50)):
            self.list.tree.column(key, width=width, minwidth=width, stretch=False)
        self.list.tree.column("acct_name", width=150, minwidth=80, stretch=True)
        self.list.pack(fill="both", expand=True)
        self.count_lbl = ttk.Label(left)
        self.count_lbl.pack(anchor="w", pady=(4, 0))
        where = section(left, "Map")
        where.pack(fill="both", pady=(8, 0))
        self.loc_lbl = ttk.Label(where)
        self.loc_lbl.pack(anchor="w", pady=(0, 4))
        self.map = MapPanel(where, height=250)
        self.map.pack(fill="both", expand=True)

        right = ttk.Frame(panes, padding=(10, 0, 0, 0))
        panes.add(right, weight=2)
        self.zoom = HoverZoom(self)
        self._build_detail(right)
        self.shortcut("a", self.approve_btn)
        self.shortcut("s", self.approve_np_btn)
        self.shortcut("o", self.none_btn)
        self.shortcut("n", self.next_btn)
        self.shortcut("r", self.reject_btn)
        self.shortcut("u", self.undo_btn)
        self.shortcut("m", self.move_btn)
        self.on_show()

    # ------------------------------------------------------------------ layout
    def _build_detail(self, parent) -> None:
        f = section(parent, "Transaction")
        f.pack(fill="x")
        f.columnconfigure(1, weight=1)
        f.columnconfigure(3, weight=1)
        self.v_ben, self.v_desc, self.v_amount = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.v_method, self.v_wave = tk.StringVar(), tk.StringVar()
        ttk.Label(f, text="Beneficiary").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(f, textvariable=self.v_ben).grid(row=0, column=1, columnspan=3, sticky="ew", padx=(8, 0))
        ttk.Label(f, text="Date").grid(row=1, column=0, sticky="w", pady=3)
        self.date = DateEntry(f)
        self.date.grid(row=1, column=1, sticky="w", padx=(8, 0))
        ttk.Label(f, text="Amount").grid(row=1, column=2, sticky="e", padx=(12, 6))
        ttk.Entry(f, textvariable=self.v_amount, width=16).grid(row=1, column=3, sticky="w")
        ttk.Label(f, text="Method").grid(row=2, column=0, sticky="w", pady=3)
        ttk.Combobox(f, textvariable=self.v_method, values=METHOD_CHOICES, state="readonly", width=18).grid(
            row=2, column=1, sticky="w", padx=(8, 0))
        ttk.Label(f, text="Wave account").grid(row=2, column=2, sticky="e", padx=(12, 6))
        self.wave_box = ttk.Combobox(f, textvariable=self.v_wave, width=20,
                                     postcommand=lambda: self.wave_box.configure(values=wf.wave_account_names(self.store)))
        self.wave_box.grid(row=2, column=3, sticky="w")
        ttk.Label(f, text="Account").grid(row=3, column=0, sticky="w", pady=3)
        self.acct = AccountCombo(f)
        self.acct.grid(row=3, column=1, columnspan=3, sticky="ew", padx=(8, 0))
        ttk.Label(f, text="Description").grid(row=4, column=0, sticky="w", pady=3)
        ttk.Entry(f, textvariable=self.v_desc).grid(row=4, column=1, columnspan=3, sticky="ew", padx=(8, 0))
        quick = ttk.Menubutton(f, text="Fill")
        menu = tk.Menu(quick, tearoff=False)
        for code, label in wf_cloud.SHORTCUTS.items():
            menu.add_command(label=label, command=lambda c=code: self.apply_shortcut(c))
        quick["menu"] = menu
        quick.grid(row=5, column=1, sticky="w", padx=(8, 0), pady=(4, 0))
        self.move_btn = ttk.Button(f, text="Mission...", command=self.move)
        self.move_btn.grid(row=5, column=3, sticky="w", pady=(4, 0))
        self.origin_lbl = ttk.Label(f, wraplength=560, justify="left")
        self.origin_lbl.grid(row=6, column=0, columnspan=4, sticky="w", pady=(4, 0))
        for var in (self.v_ben, self.v_desc, self.v_amount, self.v_method, self.v_wave, self.date.var):
            var.trace_add("write", lambda *_: self._remember())
        self.acct.bind("<<ComboboxSelected>>", lambda e: self._remember())
        self.v_method.trace_add("write", lambda *_: self._method_changed())

        act = ttk.Frame(parent)
        act.pack(fill="x", pady=(8, 0))
        self.approve_btn = ttk.Button(act, text="Approve", style="Accent.TButton",
                                      command=lambda: self.approve(True))
        self.approve_btn.pack(side="left")
        self.approve_np_btn = ttk.Button(act, text="Save", command=lambda: self.approve(False))
        self.approve_np_btn.pack(side="left", padx=6)
        self.none_btn = ttk.Button(act, text="No receipt", command=lambda: self.approve(False, no_receipt=True))
        self.none_btn.pack(side="left", padx=(0, 6))
        self.next_btn = ttk.Button(act, text="Next", command=self.skip)
        self.next_btn.pack(side="left")
        self.reject_btn = ttk.Button(act, text="Reject", style="Danger.TButton", command=self.reject)
        self.reject_btn.pack(side="right")
        self.detail_status = StatusLabel(parent, wraplength=520)
        self.detail_status.pack(fill="x", pady=(4, 0))
        att = section(parent, "Attachments")
        att.pack(fill="x", pady=(8, 0))
        self.att_frame = ttk.Frame(att)
        self.att_frame.pack(fill="x")


        sim = section(parent, "Duplicates")
        sim.pack(fill="both", expand=True, pady=(8, 0))
        self.similar = DataTable(sim, [("date", "Date", 85), ("beneficiary", "Beneficiary", 170),
                                       ("amount", "Amount", 85, "e"), ("account_code", "Code", 45),
                                       ("number", "Number", 75), ("acct_name", "Name", 150),
                                       ("period", "Period", 55), ("match", "Match", 70)],
                                 height=4, money_cols=("amount",))
        self.similar.pack(fill="both", expand=True)

        self._show_empty()

    def on_show(self) -> None:
        self.period_lbl.configure(text=f"Period {wf.current_period(self.cfg) or '-'}")

    # ------------------------------------------------------------------ queue
    def refresh(self) -> None:
        sources = wf_cloud.make_sources(self.cfg)
        if not sources:
            self.error("No cloud source.", "Review")
            return

        def task(ctx):
            items, problems = wf_cloud.fetch_pending(ctx, sources)
            return items, problems, sources

        def done(res):
            items, problems, srcs = res
            self.sources = {s.name: s for s in srcs}
            self.queue = items
            self._fill_list()
            for p in problems:
                self.status.show(p, "error")
            if items:
                self.select(items[0].id)
            else:
                self._show_empty()

        self.run(task, name="Load review queue", buttons=[self.refresh_btn], on_success=done, quiet_start=True,
                 on_error=lambda e: self.status.show(str(e), "error"))

    def load_items(self, items: list, sources: dict) -> None:
        """Show a given queue (used by tests and after undo)."""
        self.sources = sources
        self.queue = list(items)
        self._fill_list()
        if self.queue:
            self.select(self.queue[0].id)
        else:
            self._show_empty()

    def _fill_list(self) -> None:
        self.list.clear()
        for t in self.queue:
            e = self.edits.get(t.id, {})
            code = e.get("account_code", t.account_code)
            a = accounts.ACCOUNTS.get(code) if code else None
            self.list.add_row({"date": (e.get("date_text") or t.date), "beneficiary": e.get("beneficiary", t.beneficiary),
                               "amount": t.amount, "account": code,
                               "number": a.numbers if a else "", "acct_name": a.name if a else "",
                               "method": e.get("method", t.method), "source": t.source, "_id": t.id})
        total = sum(t.amount for t in self.queue)
        self.count_lbl.configure(text=f"{len(self.queue)} pending     {fmt_amount(total)}")

    def select(self, tx_id: str) -> None:
        for iid in self.list.tree.get_children():
            if self.list.row_data(iid)["_id"] == tx_id:
                self.list.tree.selection_set(iid)
                self.list.tree.see(iid)
                self.list.tree.focus(iid)
                return

    def _selected(self) -> None:
        rows = self.list.selected_rows()
        if not rows:
            return
        tx = next((t for t in self.queue if t.id == rows[0]["_id"]), None)
        if tx is not None and tx is not self.cur:
            self._show(tx)

    # ------------------------------------------------------------------ detail
    def _show_empty(self) -> None:
        self.cur = None
        self._loading_fields = True
        for v in (self.v_ben, self.v_desc, self.v_amount, self.v_wave):
            v.set("")
        self.v_method.set("")
        self.acct.set("")
        self._loading_fields = False
        for w in self.att_frame.winfo_children():
            w.destroy()

        self.loc_lbl.configure(text="")
        self.map.show_points([])
        self.similar.clear()
        for b in (self.approve_btn, self.approve_np_btn, self.none_btn, self.reject_btn, self.next_btn, self.move_btn):
            b.configure(state="disabled")
        self.origin_lbl.configure(text="")

    def _show(self, tx: wf_cloud.PendingTx) -> None:
        self.cur = tx
        e = self.edits.get(tx.id, {})
        self._loading_fields = True
        self.v_ben.set(e.get("beneficiary", tx.beneficiary))
        self.v_desc.set(e.get("description", tx.description))
        self.v_amount.set(e.get("amount", f"{tx.amount:,}"))
        method = e.get("method", tx.method)
        self.v_method.set(wf.METHODS.get(method, ""))
        self.v_wave.set(e.get("wave_account", self._default_wave()))
        self.acct.set_code(e.get("account_code", tx.account_code))
        try:
            when = dt.date.fromisoformat((e.get("date_iso") or tx.date)[:10])
        except ValueError:
            when = dt.date.today()
        self.date.set_date(when)
        self._loading_fields = False
        self._method_changed()
        src = {"portal": "Portal", "aws": "AWS"}.get(tx.source, tx.source)
        extra = f"     Account {tx.account_name}" if tx.account_name and not accounts.is_valid(tx.account_code) else ""
        hint = f"     Period {tx.period_hint}" if tx.period_hint else ""
        moved = f"     Moved from {wf_cloud.MISSIONS.get(tx.moved_from, tx.moved_from)}" if tx.moved_from else ""
        self.origin_lbl.configure(text=f"{src}     {tx.recorded_at.replace('T', ' ')[:16]}{hint}{moved}{extra}")
        for b in (self.approve_btn, self.approve_np_btn, self.none_btn, self.reject_btn, self.next_btn):
            b.configure(state="normal")
        self.move_btn.configure(state="normal" if tx.source == "portal" else "disabled")
        self.detail_status.show("")
        self._show_attachments(tx)
        self._load_similar(tx)

    def _default_wave(self) -> str:
        names = wf.wave_account_names(self.store)
        return names[0] if len(names) == 1 else ""

    def _method_changed(self) -> None:
        is_wave = wf.method_key(self.v_method.get()) == "wave"
        self.wave_box.configure(state="normal" if is_wave else "disabled")

    def _remember(self) -> None:
        if self._loading_fields or self.cur is None:
            return
        e = self.edits.setdefault(self.cur.id, {})
        e.update(beneficiary=self.v_ben.get(), description=self.v_desc.get(), amount=self.v_amount.get(),
                 method=wf.method_key(self.v_method.get()), wave_account=self.v_wave.get(),
                 account_code=self.acct.code, date_text=self.date.var.get())
        try:
            e["date_iso"] = self.date.get_date().isoformat()
        except ValueError:
            pass

    def _show_attachments(self, tx: wf_cloud.PendingTx) -> None:
        for w in self.att_frame.winfo_children():
            w.destroy()
        self._images = []
        excl = self.excluded.setdefault(tx.id, set())
        items = []
        if tx.receipt_main:
            items.append(("main", "Receipt", tx.receipt_main))
        if tx.receipt_second:
            items.append(("second", "Orange" if tx.method == "orange" else "Wave", tx.receipt_second))
        col = 0
        for key, caption, data in items:
            fig = ttk.Frame(self.att_frame)
            fig.grid(row=0, column=col, padx=(0, 10), sticky="n")
            col += 1
            ph = _photo(data, THUMB)
            if ph is not None:
                self._images.append(ph)
                lbl = tk.Label(fig, image=ph, borderwidth=1, relief="solid")
                lbl.pack()
                self.zoom.attach(lbl, data)
            else:
                ttk.Label(fig, text="No preview").pack()
            self._include_box(fig, key, caption, excl)
        if tx.signature:
            fig = ttk.Frame(self.att_frame)
            fig.grid(row=0, column=col, padx=(0, 10), sticky="n")
            col += 1
            cv = tk.Canvas(fig, width=200, height=90, background="#ffffff", highlightthickness=1,
                           highlightbackground=theme.color("border"))
            cv.pack()
            draw_signature(cv, tx.signature, 200, 90)
            self._include_box(fig, "signature", "Signature", excl)
        if tx.zone_fund:
            fig = ttk.Frame(self.att_frame)
            fig.grid(row=0, column=col, padx=(0, 10), sticky="n")
            zf = tx.zone_fund
            label = f"{zf.get('zone') or ''} {'health' if zf.get('type') == 'sante' else 'travel'}".strip()
            self.zone_holder = ttk.Label(fig, text="Loading")
            self.zone_holder.pack()
            self._include_box(fig, "zone", label, excl)
            self._load_zone(tx)
        if not items and not tx.signature and not tx.zone_fund:
            ttk.Label(self.att_frame, text="None").grid(row=0, column=0)
        loc = tx.location or {}
        if isinstance(loc.get("lat"), (int, float)):
            acc = f" ({loc.get('accuracy')} m)" if loc.get("accuracy") else ""
            self.loc_lbl.configure(text=f"{loc['lat']:.5f}, {loc['lon']:.5f}{acc}")
            self.map.show_points([{"lat": loc["lat"], "lon": loc["lon"], "label": tx.beneficiary}])
        else:
            self.loc_lbl.configure(text="")
            self.map.show_points([])

    def _include_box(self, parent, key: str, caption: str, excl: set) -> None:
        var = tk.BooleanVar(value=key not in excl)

        def toggle():
            (excl.discard if var.get() else excl.add)(key)

        ttk.Checkbutton(parent, text=caption, variable=var, command=toggle).pack(anchor="w")

    def _load_zone(self, tx: wf_cloud.PendingTx) -> None:
        store = self.store

        def task(ctx):
            pages = wf_cloud.pdf_to_pngs(wf_cloud.zone_pdf_for(tx, store), zoom=1.2, limit=1)
            return pages[0] if pages else b""

        def done(png):
            if self.cur is not tx or not getattr(self, "zone_holder", None) or not self.zone_holder.winfo_exists():
                return
            ph = _photo(png, THUMB) if png else None
            if ph is None:
                self.zone_holder.configure(text="Unavailable")
                return
            self._images.append(ph)
            self.zone_holder.configure(image=ph, text="")
            self.zone_holder.unbind("<Enter>")
            self.zone_holder.unbind("<Leave>")
            self.zone_holder.unbind("<Destroy>")
            self.zoom.attach(self.zone_holder, png)

        self.run(task, name="Zone fund sheet", on_success=done, quiet_start=True, show_errors=False)

    def _load_similar(self, tx: wf_cloud.PendingTx) -> None:
        store, name, amount, cid = self.store, tx.beneficiary, tx.amount, tx.id

        def task(ctx):
            return wf_cloud.find_similar(store, name, amount, exclude_cloud_id=cid)

        def done(rows):
            if self.cur is not tx:
                return
            for r in rows:
                a = accounts.ACCOUNTS.get(r.get("account_code") or "") if r.get("account_code") else None
                r["number"], r["acct_name"] = (a.numbers, a.name) if a else ("", "")
            self.similar.set_rows(rows, checked=False)
            if any(r["match"] == "both" for r in rows):
                self.detail_status.show(f"Possible duplicate: {tx.label}", "warn")

        self.run(task, name="Duplicate check", on_success=done, quiet_start=True, show_errors=False)

    def apply_shortcut(self, code: str) -> None:
        if self.cur is None:
            return
        fields = self.current_fields()
        zone, travel, ben = "", True, ""
        try:
            if code == "z":
                zone = self.ask_text("Zone") or ""
                travel = messagebox.askyesno("Zone fund", "Travel fund? Choose No for health.", parent=self)
            elif code == "s":
                ben = self.ask_text("Beneficiary") or ""
            out = wf_cloud.apply_shortcut(fields, code, zone_name=zone, travel=travel, beneficiary=ben)
        except ValueError as e:
            self.error(str(e), "Fill")
            return
        self.v_desc.set(out.get("description", ""))
        self.v_ben.set(out.get("beneficiary", ""))
        if out.get("method") in wf.METHODS:
            self.v_method.set(wf.METHODS[out["method"]])
        self.acct.set_code(out.get("account_code", ""))
        self._remember()

    def ask_text(self, prompt: str) -> str | None:
        from ..dialogs import ask_text
        return ask_text(self, prompt)

    def current_fields(self) -> dict:
        try:
            date = self.date.get_date()
        except ValueError:
            date = self.date.var.get()
        return {"beneficiary": self.v_ben.get(), "description": self.v_desc.get(), "amount": self.v_amount.get(),
                "method": wf.method_key(self.v_method.get()), "wave_account": self.v_wave.get(),
                "account_code": self.acct.code, "date": date}

    # ------------------------------------------------------------------ actions
    def approve(self, do_print: bool = True, no_receipt: bool = False) -> None:
        tx = self.cur
        if tx is None:
            return
        fields = self.current_fields()
        try:
            clean = wf_cloud.validate_fields(fields)
        except ValueError as e:
            self.detail_status.show(str(e), "error")
            self.error(str(e), "Approve")
            return
        if not wf.current_period(self.cfg):
            self.error("Set the period first.", "Approve")
            return
        if clean["method"] == "wave" and not clean["wave_account"] and wf.wave_account_names(self.store):
            self.error("Choose the Wave account.", "Approve")
            return
        source = self.sources.get(tx.source)
        exclude = set(self.excluded.get(tx.id, set()))
        user = self.store.user

        def task(ctx):
            return wf_cloud.approve(ctx, self.cfg, self.store, source, tx, fields, print_record=do_print,
                                    exclude=exclude, user=user, no_receipt=no_receipt)

        def done(res):
            self.history.append({"tx": tx, "action": "approved", "record_id": res["record"]["id"], "source": source})
            self.undo_btn.configure(state="normal")
            self._remove_current(tx)
            if not res.get("marked"):
                self.status.show(f"Approved {tx.label}. Cloud not updated.", "warn")

        self.run(task, name="Approve", buttons=[self.approve_btn, self.approve_np_btn, self.none_btn, self.reject_btn, self.move_btn],
                 on_success=done, quiet_start=True,
                 on_error=lambda e: self.detail_status.show(str(e), "error"))

    def reject(self) -> None:
        tx = self.cur
        if tx is None:
            return
        if not self.confirm(f"Reject {tx.label}?", "Reject"):
            return
        source = self.sources.get(tx.source)
        user = self.store.user

        def done(_):
            self.history.append({"tx": tx, "action": "rejected", "record_id": None, "source": source})
            self.undo_btn.configure(state="normal")
            self._remove_current(tx)

        self.run(lambda ctx: wf_cloud.reject(ctx, source, tx, user), name="Reject",
                 buttons=[self.approve_btn, self.approve_np_btn, self.none_btn, self.reject_btn, self.move_btn], on_success=done, quiet_start=True,
                 on_error=lambda e: self.detail_status.show(str(e), "error"))

    def move(self) -> None:
        """The phone was set to the wrong mission: hand the transaction to the right one."""
        tx = self.cur
        if tx is None:
            return
        source, user = self.sources.get(tx.source), self.store.user
        names = {label: key for key, label in wf_cloud.MISSIONS.items() if key != source.mission}
        picked = names.get(choose(self, f"Move {tx.label} to", list(names), "Mission"))
        if not picked:
            return

        def done(_):
            self.history.append({"tx": tx, "action": "moved", "record_id": None, "source": source})
            self.undo_btn.configure(state="normal")
            self._remove_current(tx)
            self.status.show(f"Moved {tx.label} to {wf_cloud.MISSIONS[picked]}", "ok")

        self.run(lambda ctx: wf_cloud.move(ctx, self.store, source, tx, picked, user), name="Mission",
                 buttons=[self.approve_btn, self.approve_np_btn, self.none_btn, self.reject_btn, self.move_btn],
                 on_success=done, quiet_start=True,
                 on_error=lambda e: self.detail_status.show(str(e), "error"))

    def skip(self) -> None:
        if not self.queue or self.cur is None:
            return
        i = next((n for n, t in enumerate(self.queue) if t.id == self.cur.id), 0)
        self.select(self.queue[(i + 1) % len(self.queue)].id)

    def _remove_current(self, tx) -> None:
        idx = next((n for n, t in enumerate(self.queue) if t.id == tx.id), 0)
        self.queue = [t for t in self.queue if t.id != tx.id]
        self.cur = None
        self._fill_list()
        if self.queue:
            self.select(self.queue[min(idx, len(self.queue) - 1)].id)
        else:
            self._show_empty()

    def undo_last(self) -> None:
        if not self.history:
            return
        h = self.history[-1]
        tx = h["tx"]
        what = {"approved": "approval", "rejected": "rejection", "moved": "move"}.get(h["action"], h["action"])
        if not self.confirm(f"Undo {what} of {tx.label}?", "Undo"):
            return

        def done(_):
            self.history.pop()
            self.undo_btn.configure(state="normal" if self.history else "disabled")
            self.queue.insert(0, tx)
            self._fill_list()
            self.select(tx.id)

        self.run(lambda ctx: wf_cloud.undo(ctx, self.store, h["source"], tx, h["action"], h["record_id"]),
                 name="Undo", on_success=done, quiet_start=True)

    def download_drive(self) -> None:
        def done(files):
            self.status.show(f"Downloaded {len(files)} to {wf_cloud.DRIVE_DIR}", "ok")

        self.run(lambda ctx: wf_cloud.download_drive_receipts(ctx, self.cfg), name="Drive",
                 buttons=[self.drive_btn], on_success=done)

    def purge(self) -> None:
        src = self.sources.get("portal")
        if src is None:
            srcs = [s for s in wf_cloud.make_sources(self.cfg) if s.name == "portal"]
            src = srcs[0] if srcs else None
        if src is None:
            self.error("Portal is off.", "Purge")
            return
        days = self.ask_text("Older than (days)")
        if not days or not days.strip().isdigit():
            return
        n_days = int(days.strip())

        def count(ctx):
            return src.count_logged_older_than(n_days)

        def ask(n):
            if not n:
                self.info("Nothing to purge.", "Purge")
                return
            if self.confirm(f"Delete {n} cloud record(s) older than {n_days} days?", "Purge"):
                self.run(lambda ctx: src.purge_logged(n_days), name="Purge",
                         on_success=lambda k: self.status.show(f"Purged {k}", "ok"))

        self.run(count, name="Purge", on_success=ask, quiet_start=True)


def draw_signature(canvas: tk.Canvas, sig: dict, width: int, height: int, pad: int = 6) -> None:
    """Draw portal signature strokes {w, h, s: [[x, y, x, y, ...]]} scaled into the canvas."""
    w, h = float(sig.get("w") or 1), float(sig.get("h") or 1)
    scale = min((width - 2 * pad) / w, (height - 2 * pad) / h)
    ox, oy = (width - w * scale) / 2, (height - h * scale) / 2
    for flat in sig.get("s") or []:
        if not isinstance(flat, list) or len(flat) < 4:
            continue
        pts = []
        for i in range(0, len(flat) - 1, 2):
            pts += [ox + float(flat[i]) * scale, oy + float(flat[i + 1]) * scale]
        canvas.create_line(*pts, fill="#1a2228", width=2, capstyle="round", joinstyle="round", smooth=True)
