"""Checks tab: check register, status tracking and IMOS journal entries."""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, ttk

from ...tasks import checks as chk
from ...tasks import payments as pay
from ..base import BaseTab
from ..widgets import AccountCombo, DataTable, entry, form_row, section


class Tab(BaseTab):
    title = "Checks"

    def build(self) -> None:
        self.header()
        self._loaded = False
        self._busy_loading = False

        # ------------------------------------------------------------------ filters
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 8))
        self.status = tk.StringVar(value="Pending")
        ttk.Label(bar, text="Status").pack(side="left")
        st = ttk.Combobox(bar, textvariable=self.status, values=list(chk.STATUS_FILTERS), state="readonly", width=18)
        st.pack(side="left", padx=(6, 14))
        st.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        self.ptype = tk.StringVar(value="All")
        ttk.Label(bar, text="Type").pack(side="left")
        ty = ttk.Combobox(bar, textvariable=self.ptype, values=list(chk.TYPE_FILTERS), state="readonly", width=12)
        ty.pack(side="left", padx=(6, 14))
        ty.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        self.search = tk.StringVar()
        ttk.Label(bar, text="Search").pack(side="left")
        se = ttk.Entry(bar, textvariable=self.search, width=24)
        se.pack(side="left", padx=(6, 8))
        se.bind("<Return>", lambda e: self.refresh())
        self.refresh_btn = ttk.Button(bar, text="Refresh", style="Accent.TButton", command=self.refresh)
        self.refresh_btn.pack(side="left")
        self.count_label = ttk.Label(bar, text="")
        self.count_label.pack(side="right")

        # ------------------------------------------------------------------ table
        self.table = DataTable(self, [
            ("check_number", "Check", 80), ("date", "Date", 90), ("vendor", "Payee", 220),
            ("description", "Description", 300), ("amount", "Amount", 100, "e"),
            ("account", "Code", 50, "center"), ("type_text", "Type", 80), ("status_text", "Status", 90),
        ], height=12, money_cols=("amount",), on_select=self._selection_changed, account_cols=("account",))
        self.table.pack(fill="both", expand=True)

        # ------------------------------------------------------------------ actions
        acts = ttk.Frame(self)
        acts.pack(fill="x", pady=8)
        self.btn_drafted = ttk.Button(acts, text="Drafted", command=lambda: self.mark(chk.DRAFTED))
        self.btn_receipted = ttk.Button(acts, text="Receipted", command=lambda: self.mark(chk.RECEIPTED))
        self.btn_journaled = ttk.Button(acts, text="Journaled", command=lambda: self.mark(chk.JOURNALED))
        self.btn_void = ttk.Button(acts, text="Void", command=lambda: self.mark(chk.VOID))
        for b in (self.btn_drafted, self.btn_receipted, self.btn_journaled, self.btn_void):
            b.pack(side="left", padx=(0, 6))
        ttk.Button(acts, text="Export...", command=self.export).pack(side="left", padx=(10, 0))
        self.selection_label = ttk.Label(acts, text="")
        self.selection_label.pack(side="right")

        lower = ttk.Frame(self)
        lower.pack(fill="x")
        lower.columnconfigure(0, weight=3)
        lower.columnconfigure(1, weight=2)

        # add a check
        add = section(lower, "Add")
        add.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        add.columnconfigure(1, weight=1)
        add.columnconfigure(3, weight=1)
        self.n_vendor, self.n_desc = tk.StringVar(), tk.StringVar()
        self.n_amount, self.n_number = tk.StringVar(), tk.StringVar()
        self.n_status = tk.StringVar(value=chk.STATUS_TEXT[chk.DRAFTED])
        form_row(add, 0, "Payee", entry(add, self.n_vendor, width=30))
        form_row(add, 0, "Check", entry(add, self.n_number, width=14), col=2, sticky="w")
        form_row(add, 1, "Description", entry(add, self.n_desc, width=30))
        form_row(add, 1, "Amount", entry(add, self.n_amount, width=14), col=2, sticky="w")
        self.n_account = AccountCombo(add)
        form_row(add, 2, "Account", self.n_account)
        form_row(add, 2, "Status", ttk.Combobox(
            add, textvariable=self.n_status, values=[chk.STATUS_TEXT[s] for s in (chk.DRAFTED, chk.RECEIPTED,
                                                                                 chk.JOURNALED)],
            state="readonly", width=14), col=2, sticky="w")
        self.add_btn = ttk.Button(add, text="Add", command=self.add_check)
        self.add_btn.grid(row=3, column=3, sticky="e", pady=3)

        # IMOS journaling
        jr = section(lower, "IMOS")
        jr.grid(row=0, column=1, sticky="nsew")
        row = ttk.Frame(jr)
        row.pack(fill="x", pady=(0, 6))
        self.open_btn = ttk.Button(row, text="Sign in", command=self.open_browser)
        self.open_btn.pack(side="left")
        self.close_btn = ttk.Button(row, text="Close", command=self.close_browser)
        self.close_btn.pack(side="left", padx=8)
        self.journal_btn = ttk.Button(jr, text="Journal", style="Accent.TButton", command=self.journal)
        self.journal_btn.pack(anchor="w")
        self._browser_changed()
        self.store.subscribe(self._store_changed)
        self.bind("<Destroy>", lambda e: self.store.unsubscribe(self._store_changed) if e.widget is self else None)

    # ------------------------------------------------------------------ helpers
    def _store_changed(self, table: str) -> None:
        if table == "checks" and self._loaded:
            self.app.bridge.post(lambda: self.refresh(quiet=True))

    def _selection_changed(self) -> None:
        rows = self.table.selected_rows()
        total = sum(r["amount"] for r in rows)
        self.selection_label.configure(text=f"{len(rows)} selected  {total:,}" if rows else "")

    # ------------------------------------------------------------------ loading
    def on_show(self) -> None:
        self._browser_changed()
        if not self._loaded:
            self._loaded = True
            self.refresh(quiet=True)

    def refresh(self, quiet: bool = False) -> None:
        if self._busy_loading:
            return
        status = chk.STATUS_FILTERS[self.status.get()]
        ptype = chk.TYPE_FILTERS.get(self.ptype.get(), "all")
        search = self.search.get()
        store = self.store
        self._busy_loading = True

        def task(ctx):
            return chk.list_checks(store, status, search, ptype)

        def done(rows):
            self.table.clear()
            for r in rows:
                tag = {"void": ("muted",), "journaled": ("good",)}.get(r["status"], ())
                self.table.add_row(r, checked=False, tags=tag)
            self.count_label.configure(text=f"{len(rows)} checks")
            self._selection_changed()

        self.run(task, name="Load checks", buttons=[self.refresh_btn], on_success=done,
                 on_finish=lambda: setattr(self, "_busy_loading", False), show_errors=not quiet, quiet_start=True)

    # ------------------------------------------------------------------ status changes
    def mark(self, status: str) -> None:
        rows = self.table.selected_rows()
        if not rows:
            self.info("Select checks first.")
            return
        label = chk.STATUS_TEXT[status]
        if not self.confirm(f"Mark {len(rows)} check(s) as {label}?"):
            return
        ids = [r["id"] for r in rows]
        store = self.store

        def task(ctx):
            n = chk.set_status(store, ids, status)
            ctx.log(f"{n} check(s) marked as {label}.")

        self.run(task, name=f"Mark {label}", on_success=lambda _r: self.refresh(quiet=True))

    # ------------------------------------------------------------------ add / export
    def add_check(self) -> None:
        values, errors = chk.validate_new_check(self.n_vendor.get(), self.n_desc.get(), self.n_amount.get(),
                                                self.n_number.get())
        if errors:
            self.error("\n".join(errors), "Add")
            return
        status = next(k for k, v in chk.STATUS_TEXT.items() if v == self.n_status.get())
        account = self.n_account.code
        store = self.store

        def task(ctx):
            if chk.register_has_number(store, values["check_number"]) and not ctx.confirm(
                    f"Check {values['check_number']} is already recorded. Add anyway?", "Duplicate"):
                return None
            row = chk.add_check(store, values["vendor"], values["description"], values["amount"],
                                values["check_number"], status, account)
            ctx.ok(f"Check {values['check_number']} added.")
            return row

        def done(row):
            if row is not None:
                for v in (self.n_vendor, self.n_desc, self.n_amount, self.n_number):
                    v.set("")
                self.n_account.set("")
                self.refresh(quiet=True)

        self.run(task, name="Add check", buttons=[self.add_btn], on_success=done)

    def export(self) -> None:
        rows = self.table.selected_rows() or self.table.all_rows()
        if not rows:
            self.info("Nothing to export.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", initialfile="checks.csv",
                                            filetypes=[("CSV (Excel)", "*.csv")], parent=self)
        if not path:
            return
        try:
            n = chk.export_csv(rows, path)
        except OSError as e:
            self.error(str(e))
            return
        self.log(f"Exported {path}", "ok")

    # ------------------------------------------------------------------ IMOS
    def journal(self) -> None:
        rows = self.table.selected_rows()
        if not rows:
            self.info("Select checks first.")
            return
        if not self.app.playwright.alive:
            self.error("Sign in first.")
            return
        rows = [r for r in rows if r["status"] != chk.VOID]
        done_already = [r for r in rows if r["status"] == chk.JOURNALED]
        if done_already:
            if self.confirm(f"{len(done_already)} already journaled. Skip them?", "Journaled"):
                rows = [r for r in rows if r["status"] != chk.JOURNALED]
        if not rows:
            return
        items = chk.journal_items(rows)
        if not self.confirm("Journal these checks?\n\n" + "\n".join(
                f"{n}  {p.beneficiary}  {p.total:,}" for n, p, _r in items)):
            return
        self.run(chk.journal_selected, self.cfg, self.app.playwright, rows, store=self.store, name="Journal checks",
                 buttons=[self.journal_btn, self.open_btn, self.close_btn],
                 on_success=lambda _r: self.refresh(quiet=True), on_finish=self._browser_changed)

    def open_browser(self) -> None:
        self.run(pay.open_browser, self.app.playwright, self.cfg, name="Sign in",
                 buttons=[self.open_btn, self.close_btn, self.journal_btn], on_finish=self._browser_changed)

    def close_browser(self) -> None:
        svc = self.app.playwright

        def task(ctx):
            svc.stop()
            ctx.log("Browser closed.")

        self.run(task, name="Close browser", buttons=[self.open_btn, self.close_btn],
                 on_finish=self._browser_changed)

    def _browser_changed(self) -> None:
        alive = self.app.playwright.alive
        self.open_btn.configure(state="disabled" if alive else "normal")
        self.close_btn.configure(state="normal" if alive else "disabled")
