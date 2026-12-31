"""Office USD: a ledger of dollars put in and given out."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ...tasks import usd
from ..base import BaseTab
from ..table_editor import TableEditor
from ..widgets import DateEntry, section


class Tab(BaseTab):
    title = "USD"

    def build(self) -> None:
        self.header()
        summ = section(self, "Summary")
        summ.pack(fill="x")
        self.vals: dict[str, ttk.Label] = {}
        for i, (key, label) in enumerate((("in", "In"), ("out", "Out"), ("balance", "Balance"))):
            ttk.Label(summ, text=label).grid(row=0, column=i, sticky="w", padx=(0, 28))
            lbl = ttk.Label(summ, text="-", font=("Segoe UI", 13, "bold"))
            lbl.grid(row=1, column=i, sticky="w", padx=(0, 28))
            self.vals[key] = lbl

        f = section(self, "Add")
        f.pack(fill="x", pady=(10, 0))
        self.direction = tk.StringVar(value="out")
        self.person, self.amount, self.desc = tk.StringVar(), tk.StringVar(), tk.StringVar()
        ttk.Label(f, text="Type").grid(row=0, column=0, sticky="w")
        kinds = ttk.Frame(f)
        kinds.grid(row=1, column=0, sticky="w", padx=(0, 12))
        for value, label in (("in", "In"), ("out", "Out")):
            ttk.Radiobutton(kinds, text=label, value=value, variable=self.direction).pack(side="left", padx=(0, 8))
        ttk.Label(f, text="Date").grid(row=0, column=1, sticky="w")
        self.date = DateEntry(f)
        self.date.grid(row=1, column=1, sticky="w", padx=(0, 12))
        ttk.Label(f, text="Person").grid(row=0, column=2, sticky="w")
        self.person_box = ttk.Combobox(f, textvariable=self.person, width=28, postcommand=self._names)
        self.person_box.grid(row=1, column=2, sticky="w", padx=(0, 12))
        ttk.Label(f, text="Amount").grid(row=0, column=3, sticky="w")
        ttk.Entry(f, textvariable=self.amount, width=12).grid(row=1, column=3, sticky="w", padx=(0, 12))
        ttk.Label(f, text="Description").grid(row=0, column=4, sticky="w")
        ttk.Entry(f, textvariable=self.desc, width=34).grid(row=1, column=4, sticky="ew", padx=(0, 12))
        f.columnconfigure(4, weight=1)
        self.add_btn = ttk.Button(f, text="Add", style="Accent.TButton", command=self.add)
        self.add_btn.grid(row=1, column=5, sticky="w")

        led = section(self, "Transactions")
        led.pack(fill="both", expand=True, pady=(10, 0))
        self.ledger = TableEditor(led, self.app, usd.TABLE, height=14)
        self.ledger.pack(fill="both", expand=True)
        self.store.subscribe(self._store_changed)
        self.bind("<Destroy>", lambda e: self.store.unsubscribe(self._store_changed) if e.widget is self else None)

    def on_show(self) -> None:
        self.refresh_summary()

    def _store_changed(self, table: str) -> None:
        if table == usd.TABLE:
            self.app.bridge.post(self.refresh_summary)

    def refresh_summary(self) -> None:
        self.run(lambda ctx: usd.summary(self.store.list(usd.TABLE)), name="USD", quiet_start=True,
                 on_success=self._show)

    def _show(self, totals: dict) -> None:
        for key, lbl in self.vals.items():
            lbl.configure(text=usd.fmt_usd(totals[key]))

    def _names(self) -> None:
        """The people already in the ledger and the missionaries on the roster; any other name can be typed."""
        try:
            names = {r.get("person") for r in self.store.list(usd.TABLE)}
            names |= {r.get("full_name") for r in self.store.list("missionaries")}
        except Exception:  # noqa: BLE001 - the list is only a convenience
            names = set()
        self.person_box.configure(values=sorted(n for n in names if n))

    def add(self) -> None:
        try:
            row = usd.clean(self.direction.get(), self.person.get(), self.amount.get(), self.date.get_date(),
                            self.desc.get())
            left = usd.summary(self.store.list(usd.TABLE))["balance"]
        except ValueError as e:
            self.error(str(e), "USD")
            return
        amount = usd.parse_usd(row["amount"])
        if row["direction"] == "out" and amount > left and not self.confirm(
                f"Only {usd.fmt_usd(left)} is left. Record {usd.fmt_usd(amount)} anyway?", "USD"):
            return
        self.store.insert(usd.TABLE, row)
        for v in (self.person, self.amount, self.desc):
            v.set("")
