"""Find a working-fund transaction (or add a missing one)."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ...core.office import fmt_amount
from ...store.schema import table as get_table
from ...tasks import working_fund as wf
from ..base import BaseTab
from ..receipts import ReceiptsDialog, print_rows
from ..table_editor import RecordForm
from ..widgets import AccountCombo, DataTable, DateEntry, StatusLabel, section

MODES = {"Auto": "auto", "Amount": "amount", "Name": "name", "Phone": "phone"}
METHOD_LABELS = list(wf.METHODS.values())


class Tab(BaseTab):
    title = "Transactions"

    def build(self) -> None:
        self.header()

        s = section(self, "Search")
        s.pack(fill="x")
        self.query = tk.StringVar()
        entry = ttk.Entry(s, textvariable=self.query, width=36)
        entry.grid(row=0, column=0, sticky="w")
        entry.bind("<Return>", lambda e: self.search())
        self.mode = tk.StringVar(value="Auto")
        ttk.Combobox(s, textvariable=self.mode, values=list(MODES), state="readonly", width=9).grid(
            row=0, column=1, sticky="w", padx=8)
        self.all_periods = tk.BooleanVar(value=False)
        ttk.Checkbutton(s, text="All periods", variable=self.all_periods).grid(row=0, column=2, padx=6)
        self.add_prefix = tk.BooleanVar(value=True)
        ttk.Checkbutton(s, text="Prefix", variable=self.add_prefix).grid(row=0, column=3, padx=6)
        self.search_btn = ttk.Button(s, text="Search", style="Accent.TButton", command=self.search)
        self.search_btn.grid(row=0, column=4, padx=8)

        self.status = StatusLabel(self)
        self.status.pack(anchor="w", pady=(6, 0))
        self.table = DataTable(self, [("number", "No.", 55, "e"), ("date", "Date", 90), ("period", "Period", 55),
                                      ("beneficiary", "Beneficiary", 180), ("description", "Description", 260),
                                      ("amount", "Amount", 90, "e"), ("account_code", "Code", 50),
                                      ("method", "Method", 65), ("receipt_status", "Receipt", 75),
                                      ("source", "Source", 65)],
                               height=9, money_cols=("amount",), on_double_click=self._open,
                               account_cols=("account_code",))
        self.table.pack(fill="both", expand=True, pady=(4, 4))
        act = ttk.Frame(self)
        act.pack(fill="x", pady=(0, 8))
        self.receipts_btn = ttk.Button(act, text="Receipts...", command=self.edit_receipts)
        self.receipts_btn.pack(side="left")
        self.print_btn = ttk.Button(act, text="Print", command=self.print_selected)
        self.print_btn.pack(side="left", padx=6)
        self._last: tuple | None = None

        a = section(self, "Add")
        a.pack(fill="x")
        self.f_amount, self.f_ben, self.f_desc, self.f_notes, self.f_wave = (tk.StringVar() for _ in range(5))
        self.f_method = tk.StringVar(value=METHOD_LABELS[0])
        ttk.Label(a, text="Amount").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(a, textvariable=self.f_amount, width=14).grid(row=0, column=1, sticky="w", padx=8)
        ttk.Label(a, text="Date").grid(row=0, column=2, sticky="w", padx=(12, 0))
        self.f_date = DateEntry(a)
        self.f_date.grid(row=0, column=3, sticky="w", padx=8)
        ttk.Label(a, text="Method").grid(row=0, column=4, sticky="w", padx=(12, 0))
        ttk.Combobox(a, textvariable=self.f_method, values=METHOD_LABELS, state="readonly", width=10).grid(
            row=0, column=5, sticky="w", padx=8)
        ttk.Label(a, text="Beneficiary").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(a, textvariable=self.f_ben, width=30).grid(row=1, column=1, columnspan=3, sticky="w", padx=8)
        ttk.Label(a, text="Account").grid(row=1, column=4, sticky="w", padx=(12, 0))
        self.f_account = AccountCombo(a)
        self.f_account.grid(row=1, column=5, sticky="w", padx=8)
        ttk.Label(a, text="Description").grid(row=2, column=0, sticky="w", pady=3)
        ttk.Entry(a, textvariable=self.f_desc, width=60).grid(row=2, column=1, columnspan=3, sticky="ew", padx=8)
        ttk.Label(a, text="Wave account").grid(row=2, column=4, sticky="w", padx=(12, 0))
        self.f_wave_box = ttk.Combobox(a, textvariable=self.f_wave, width=22,
                                       postcommand=lambda: self.f_wave_box.configure(values=wf.wave_account_names(self.store)))
        self.f_wave_box.grid(row=2, column=5, sticky="w", padx=8)
        ttk.Label(a, text="Notes").grid(row=3, column=0, sticky="w", pady=3)
        ttk.Entry(a, textvariable=self.f_notes, width=60).grid(row=3, column=1, columnspan=3, sticky="ew", padx=8)
        self.add_btn = ttk.Button(a, text="Add", command=self.add)
        self.add_btn.grid(row=4, column=1, sticky="w", padx=8, pady=(6, 0))
        self.add_status = StatusLabel(a)
        self.add_status.grid(row=4, column=2, columnspan=4, sticky="w", pady=(6, 0))

    def on_show(self) -> None:
        self.repeat()

    # -- search ------------------------------------------------------------------------------
    def search(self) -> None:
        """Search; with an empty box, list the current period (or every period)."""
        text = self.query.get().strip()
        mode = MODES[self.mode.get()]
        self._last = (text, mode, self.all_periods.get(), self.add_prefix.get())
        self.repeat()

    def repeat(self) -> None:
        text, mode, all_periods, add_prefix = self._last or ("", "auto", self.all_periods.get(), True)
        store, cfg = self.store, self.cfg
        self.status.show("")

        def done(rows):
            self.table.set_rows(rows, checked=False)
            for iid in self.table.tree.get_children():
                if self.table.row_data(iid).get("receipt_status") == "waiting":
                    self.table.tag_row(iid, "warn")
            total = sum(int(r.get("amount") or 0) for r in rows)
            if text:
                label = f"{len(rows)} found"
            elif all_periods:
                label = f"{len(rows)} transactions"
            else:
                label = f"{len(rows)} in period {wf.current_period(cfg) or '-'}"
            self.status.show(f"{label}     Total {fmt_amount(total)}")

        def task(ctx):
            if text:
                return wf.search_transactions(store, cfg, mode, text, all_periods=all_periods, add_prefix=add_prefix)
            rows = store.list("transactions") if all_periods else wf.period_transactions(store, wf.current_period(cfg))
            rows.sort(key=lambda r: (wf.norm_period(r.get("period")), int(r.get("number") or 0),
                                     str(r.get("recorded_at") or "")), reverse=True)
            return rows

        self.run(task, name="Search", buttons=[self.search_btn], on_success=done, quiet_start=True)

    def _open(self, iid: str) -> None:
        row = self.table.row_data(iid)
        RecordForm(self, self.app, get_table("transactions"), record=row, on_saved=lambda r: self.repeat())

    def _selected(self) -> list[dict]:
        return [r for r in self.table.selected_rows() if r.get("id")]

    def edit_receipts(self) -> ReceiptsDialog | None:
        rows = self._selected()
        if len(rows) != 1:
            self.error("Select one transaction.", "Receipts")
            return None
        return ReceiptsDialog(self, self.app, rows[0], on_change=lambda r: self.repeat())

    def print_selected(self) -> None:
        print_rows(self, self.app, self._selected(), on_done=lambda done: self.repeat())

    # -- add -------------------------------------------------------------------------------------
    def add(self) -> None:
        fields = {
            "amount": self.f_amount.get(), "beneficiary": self.f_ben.get(), "description": self.f_desc.get(),
            "account": self.f_account.code, "method": wf.method_key(self.f_method.get()),
            "notes": self.f_notes.get(), "wave_account": self.f_wave.get(),
        }
        try:
            fields["date"] = self.f_date.get_date()
            clean = wf.validate_new_transaction(fields)
        except ValueError as e:
            self.error(str(e), "Add")
            return
        period = wf.current_period(self.cfg)
        if not self.confirm(f"Add {fmt_amount(clean['amount'])} for {clean['beneficiary']} "
                            f"({clean['date']:%d/%m/%Y}) to period {period}?", "Add"):
            return
        try:
            wf.add_transaction(self.store, self.cfg, fields)
        except ValueError as e:
            self.error(str(e), "Add")
            return
        self.add_status.show(f"Added {fmt_amount(clean['amount'])} for {clean['beneficiary']}", "ok")
        for v in (self.f_amount, self.f_ben, self.f_desc, self.f_notes):
            v.set("")
        self.f_account.set("")
        self.repeat()
