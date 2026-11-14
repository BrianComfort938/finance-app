"""Utility Bills: check Wave for power / water bills, then print PRFs and checks."""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, ttk

from ...core.office import fmt_amount, parse_amount
from ...tasks import utilities as U
from ..base import BaseTab
from ..widgets import DataTable, StatusLabel, section


class Tab(BaseTab):
    title = "Bills"

    # ------------------------------------------------------------------ build
    def build(self) -> None:
        self.header()
        self.kind = tk.StringVar(value=U.POWER)
        self.save_db = tk.BooleanVar(value=True)
        self.target = tk.StringVar(value=str(self.cfg.get("finance.optimizer_target") or 1990000))
        self.first_check = tk.StringVar()

        # ---- step 1: get the bills
        s1 = section(self, "Source")
        s1.pack(fill="x")
        row = ttk.Frame(s1)
        row.pack(fill="x")
        ttk.Radiobutton(row, text="Power", variable=self.kind, value=U.POWER).pack(side="left")
        ttk.Radiobutton(row, text="Water", variable=self.kind, value=U.WATER).pack(side="left", padx=(10, 20))
        self.scan_btn = ttk.Button(row, text="Check", style="Accent.TButton", command=self.scan)
        self.scan_btn.pack(side="left")
        self.load_btn = ttk.Button(row, text="Load", command=self.load_from_db)
        self.load_btn.pack(side="left", padx=8)
        ttk.Checkbutton(row, text="Save", variable=self.save_db).pack(side="left", padx=12)
        self.status = StatusLabel(s1)
        self.status.pack(anchor="w")

        # ---- step 2: the bills
        s2 = section(self, "Bills")
        s2.pack(fill="both", expand=True, pady=(10, 0))
        self.table = DataTable(
            s2, [("apartment", "Apartment", 300), ("amount", "Amount", 110, "e"),
                 ("meter_id", "Meter", 140), ("due_date", "Due", 100), ("kind", "Type", 70)],
            checkable=True, height=9, editable=("amount",), on_edit=self._validate_edit, money_cols=("amount",),
            on_check_change=self._selection_changed)
        self.table.pack(fill="both", expand=True)
        foot = ttk.Frame(s2)
        foot.pack(fill="x", pady=(6, 0))
        self.sel_label = ttk.Label(foot, text="", style="TLabelframe.Label")
        self.sel_label.pack(side="left")
        ttk.Button(foot, text="Export...", command=self.export_csv).pack(side="right")
        self.remove_btn = ttk.Button(foot, text="Ignore", command=self.remove_from_db)
        self.remove_btn.pack(side="right", padx=8)
        ttk.Button(foot, text="Remove", command=self._drop_rows).pack(side="right")

        # ---- step 3: optimiser + create
        bottom = ttk.Frame(self)
        bottom.pack(fill="x", pady=(10, 0))
        bottom.columnconfigure(0, weight=1)
        bottom.columnconfigure(1, weight=1)

        opt = section(bottom, "Optimizer")
        opt.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        r = ttk.Frame(opt)
        r.pack(fill="x")
        ttk.Label(r, text="Limit").pack(side="left")
        ttk.Entry(r, textvariable=self.target, width=14).pack(side="left", padx=6)
        ttk.Button(r, text="Optimize", command=self.optimise).pack(side="left")
        self.opt_label = ttk.Label(opt, text="")
        self.opt_label.pack(anchor="w", pady=(4, 2))
        self.quick = tk.Text(opt, height=5, width=44, font=("Consolas", 9), state="disabled")
        self.quick.pack(fill="x")
        ttk.Button(opt, text="Copy", command=self.copy_quick).pack(anchor="w", pady=(4, 0))

        mk = section(bottom, "Print")
        mk.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        r2 = ttk.Frame(mk)
        r2.pack(fill="x")
        ttk.Label(r2, text="First check").pack(side="left")
        ttk.Entry(r2, textvariable=self.first_check, width=12).pack(side="left", padx=6)
        self.create_btn = ttk.Button(mk, text="Print", style="Accent.TButton", command=self.create)
        self.create_btn.pack(anchor="w", pady=(8, 0))

    def on_show(self) -> None:
        if not self.target.get().strip():
            self.target.set(str(self.cfg.get("finance.optimizer_target") or 1990000))

    # ------------------------------------------------------------------ helpers
    def _validate_edit(self, iid: str, key: str, text: str):
        try:
            n = parse_amount(text)
            if n <= 0:
                raise ValueError
            return n
        except ValueError:
            self.error("Enter a whole number above zero.")
            return self.table.row_data(iid)["amount"]

    def _bills(self, ticked_only: bool = True) -> list[tuple[str, U.Bill]]:
        iids = self.table.checked_iids() if ticked_only else list(self.table.tree.get_children())
        return [(i, U.Bill.from_row(self.table.row_data(i))) for i in iids]

    def _selection_changed(self) -> None:
        rows = self._bills()
        total = sum(b.amount for _, b in rows)
        n_all = len(self.table)
        self.sel_label.configure(
            text=f"{len(rows)} of {n_all} ticked  {fmt_amount(total)}" if n_all else "")
        lines = U.quick_pay_lines(b for _, b in rows)
        self.quick.configure(state="normal")
        self.quick.delete("1.0", "end")
        self.quick.insert("1.0", "\n".join(lines))
        self.quick.configure(state="disabled")

    def _show_bills(self, bills: list[U.Bill]) -> None:
        self.table.set_rows([b.as_row() for b in bills], checked=True)
        self._selection_changed()

    # ------------------------------------------------------------------ step 1
    def scan(self) -> None:
        kind = self.kind.get()
        if not self.confirm(f"Check all {U.kind_label(kind)} meters on Wave?\n\nHave your phone ready for the SMS code."):
            return
        save = self.save_db.get()

        def done(res: U.ScanResult):
            self._show_bills(res.bills)
            msg = f"{len(res.bills)} to pay. {len(res.paid)} paid."
            if res.failed:
                msg += f" {len(res.failed)} failed: " + "; ".join(res.failed)
            self.status.show(msg, "warn" if res.failed else "ok")

        self.run(U.scan_bills, self.cfg, kind, save, store=self.store, name=f"Check {U.kind_label(kind)} bills",
                 buttons=[self.scan_btn, self.load_btn], on_success=done)

    def load_from_db(self) -> None:
        kind = self.kind.get()
        store = self.store

        def task(ctx):
            return U.load_unpaid_bills(store, kind)

        def done(bills):
            self._show_bills(bills)
            self.status.show(f"{len(bills)} bill(s) loaded." if bills else "No stored bills.",
                             "ok" if bills else "warn")

        self.run(task, name="Load bills", buttons=[self.scan_btn, self.load_btn], on_success=done)

    # ------------------------------------------------------------------ list management
    def _remove_iids(self, iids: list[str]) -> None:
        """Remove rows through the table's public selection API."""
        iids = [i for i in iids if i in self.table.tree.get_children()]
        if iids:
            self.table.tree.selection_set(iids)
            self.table.delete_selected()
        self._selection_changed()

    def _drop_rows(self) -> None:
        self._remove_iids(self.table.checked_iids())

    def remove_from_db(self) -> None:
        bills = [b for _, b in self._bills()]
        if not bills:
            self.warn("Tick bills first.")
            return
        if not self.confirm(f"Ignore {len(bills)} bill(s)?"):
            return
        store = self.store

        def task(ctx):
            return U.remove_bills(store, bills)

        def done(n):
            self.status.show(f"{n} bill(s) ignored.", "ok")
            self._drop_rows()

        self.run(task, name="Ignore bills", buttons=[self.remove_btn], on_success=done)

    def export_csv(self) -> None:
        bills = [b for _, b in self._bills()]
        if not bills:
            self.warn("Tick bills first.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", initialfile="PRF.csv",
                                            filetypes=[("CSV", "*.csv")], parent=self)
        if path:
            n = U.write_bills_csv(path, bills)
            self.status.show(f"Exported {path}", "ok")

    # ------------------------------------------------------------------ optimiser
    def optimise(self) -> None:
        try:
            target = parse_amount(self.target.get())
        except ValueError:
            self.error("Limit must be a whole number.")
            return
        pairs = self._bills(ticked_only=False)
        if not pairs:
            self.warn("No bills.")
            return
        total, chosen = U.closest_subset([b for _, b in pairs], target)
        chosen_ids = {id(b) for b in chosen}
        for iid, b in pairs:
            self.table.set_checked(iid, id(b) in chosen_ids)
        self._selection_changed()
        self.opt_label.configure(
            text=f"Best {fmt_amount(total)} of {fmt_amount(target)}  {len(chosen)} of {len(pairs)} bills")

    def copy_quick(self) -> None:
        text = self.quick.get("1.0", "end").strip()
        if not text:
            self.warn("Tick bills first.")
            return
        self.clipboard_clear()
        self.clipboard_append(text)
        self.status.show("Copied.", "ok")

    # ------------------------------------------------------------------ step 3
    def create(self) -> None:
        pairs = self._bills()
        if not pairs:
            self.warn("Tick bills first.")
            return
        bills = [b for _, b in pairs]
        kinds = {b.kind for b in bills}
        if len(kinds) != 1:
            self.error("Tick power or water bills, not both.")
            return
        kind = kinds.pop()
        text = self.first_check.get().strip()
        if not text.isdigit():
            self.error("First check must be digits.")
            return
        n_checks = len(U.chunk_pairs(bills))
        total = sum(b.amount for b in bills)
        if not self.confirm(f"Print {n_checks} check(s) for {len(bills)} {U.kind_label(kind)} bill(s), "
                            f"total {fmt_amount(total)}?\n\nLoad the check stock first."):
            return

        def done(results):
            self.status.show(f"{len(results)} check(s) printed.", "ok")
            if results:
                self._remove_iids([iid for iid, _ in pairs])

        self.run(U.create_prf_and_checks, self.cfg, bills, kind, int(text), store=self.store,
                 name="Print bills",
                 buttons=[self.create_btn, self.scan_btn, self.load_btn], on_success=done)
