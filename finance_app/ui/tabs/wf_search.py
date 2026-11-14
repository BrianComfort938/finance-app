"""Find a working-fund transaction (or add a missing one)."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ...core.office import fmt_amount
from ...store.schema import table as get_table
from ...tasks import working_fund as wf
from ..base import BaseTab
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
        self.table = DataTable(self, [("date", "Date", 90), ("period", "Period", 55), ("beneficiary", "Beneficiary", 190),
                                      ("description", "Description", 280), ("amount", "Amount", 90, "e"),
                                      ("account_code", "Code", 50), ("method", "Method", 70),
                                      ("source", "Source", 70)],
                               height=9, money_cols=("amount",), on_double_click=self._open,
                               account_cols=("account_code",))
        self.table.pack(fill="both", expand=True, pady=(4, 8))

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

    # -- search ------------------------------------------------------------------------------
    def search(self) -> None:
        text = self.query.get().strip()
        if not text:
            return
        mode = MODES[self.mode.get()]
        all_periods, add_prefix = self.all_periods.get(), self.add_prefix.get()
        store, cfg = self.store, self.cfg
        self.status.show("")

        def done(rows):
            self.table.set_rows(rows, checked=False)
            total = sum(int(r.get("amount") or 0) for r in rows)
            self.status.show(f"{len(rows)} found     Total {fmt_amount(total)}")

        def task(ctx):
            return wf.search_transactions(store, cfg, mode, text, all_periods=all_periods, add_prefix=add_prefix)

        self.run(task, name="Search", buttons=[self.search_btn], on_success=done, quiet_start=True)

    def _open(self, iid: str) -> None:
        row = self.table.row_data(iid)
        RecordForm(self, self.app, get_table("transactions"), record=row, on_saved=lambda r: self.search())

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
