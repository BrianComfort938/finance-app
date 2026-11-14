"""Prepaid Power: estimate the weekly / per-period prepaid electricity cost per apartment."""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, ttk

from ...core.office import fmt_amount, parse_amount
from ...tasks import prepaid as P
from ..base import BaseTab
from ..widgets import DataTable, StatusLabel, section


class Tab(BaseTab):
    title = "Prepaid"

    def build(self) -> None:
        self.header()
        self.apartments: list[P.PrepaidApartment] = []
        self.rate = tk.StringVar()
        self.weeks = tk.StringVar(value="6")

        top = section(self, "Estimate")
        top.pack(fill="x")
        row = ttk.Frame(top)
        row.pack(fill="x")
        self.load_btn = ttk.Button(row, text="Load", style="Accent.TButton", command=self.load)
        self.load_btn.pack(side="left")
        ttk.Label(row, text="Rate").pack(side="left", padx=(20, 4))
        e_rate = ttk.Entry(row, textvariable=self.rate, width=10)
        e_rate.pack(side="left")
        ttk.Label(row, text="Weeks").pack(side="left", padx=(16, 4))
        e_weeks = ttk.Entry(row, textvariable=self.weeks, width=5)
        e_weeks.pack(side="left")
        ttk.Button(row, text="Recalculate", command=self.recalculate).pack(side="left", padx=10)
        for e in (e_rate, e_weeks):
            e.bind("<Return>", lambda _e: self.recalculate())
        self.status = StatusLabel(top)
        self.status.pack(anchor="w")

        box = section(self, "Apartments")
        box.pack(fill="both", expand=True, pady=(10, 0))
        self.table = DataTable(
            box, [("id", "ID", 60), ("name", "Apartment", 260), ("occupants", "Missionaries", 90, "center"),
                  ("weekly", "Weekly", 110, "e"), ("total", "Total", 120, "e"), ("meter", "Meter", 150)],
            height=12, editable=("weekly",), on_edit=self._edited, money_cols=("weekly", "total"))
        self.table.pack(fill="both", expand=True)

        foot = ttk.Frame(box)
        foot.pack(fill="x", pady=(6, 0))
        self.total_label = ttk.Label(foot, text="", font=("Segoe UI", 10, "bold"))
        self.total_label.pack(side="left")
        ttk.Button(foot, text="Copy", command=self.copy).pack(side="right")
        ttk.Button(foot, text="Export...", command=self.export).pack(side="right", padx=8)

    # ------------------------------------------------------------------ inputs
    def _weeks(self) -> int:
        n = parse_amount(self.weeks.get())
        if n <= 0:
            raise ValueError("Weeks must be at least 1.")
        return n

    def _rate(self) -> int | None:
        text = self.rate.get().strip()
        return parse_amount(text) if text else None

    def _read_inputs(self) -> tuple[int | None, int] | None:
        try:
            return self._rate(), self._weeks()
        except ValueError:
            self.error("Rate and weeks must be whole numbers.")
            return None

    # ------------------------------------------------------------------ actions
    def load(self) -> None:
        store = self.store

        def task(ctx):
            ctx.log("Reading prepaid apartments...")
            return P.fetch_prepaid(store)

        def done(apartments):
            self.apartments = apartments
            self.status.show(f"{len(apartments)} apartment(s) loaded." if apartments else "No prepaid apartments.",
                             "ok" if apartments else "warn")
            self.recalculate()

        self.run(task, name="Load prepaid", buttons=[self.load_btn], on_success=done)

    def recalculate(self) -> None:
        inputs = self._read_inputs()
        if inputs is None:
            return
        rate, weeks = inputs
        P.recalc(self.apartments, rate)
        self.table.clear()
        for a in self.apartments:
            tot = a.period_total(weeks)
            iid = self.table.add_row({"id": a.id, "name": a.name, "occupants": a.occupants,
                                      "weekly": a.weekly, "total": tot, "meter": a.meter, "_apt": a})
            if a.manual:
                self.table.tag_row(iid, "good")
        self.total_label.configure(
            text=f"Total {fmt_amount(P.grand_total(self.apartments, weeks))}"
            if self.apartments else "")

    def _edited(self, iid: str, key: str, text: str):
        apt: P.PrepaidApartment = self.table.row_data(iid)["_apt"]
        text = text.strip()
        if not text:                     # cleared -> back to rate x occupants
            apt.manual = False
        else:
            try:
                apt.weekly = parse_amount(text)
                apt.manual = True
            except ValueError:
                self.error("Weekly must be a whole number.")
                return self.table.row_data(iid).get("weekly")
        self.after(10, self.recalculate)   # redraw with the new totals
        return apt.weekly

    def _export_ready(self):
        if not self.apartments:
            self.warn("Load first.")
            return None
        inputs = self._read_inputs()
        return None if inputs is None else inputs[1]

    def export(self) -> None:
        weeks = self._export_ready()
        if weeks is None:
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", initialfile="prepaid_apartments.csv",
                                            filetypes=[("CSV", "*.csv")], parent=self)
        if path:
            n = P.write_csv(path, self.apartments, weeks)
            self.status.show(f"Exported {path}", "ok")

    def copy(self) -> None:
        weeks = self._export_ready()
        if weeks is None:
            return
        self.clipboard_clear()
        self.clipboard_append(P.to_tsv(self.apartments, weeks))
        self.status.show("Copied.", "ok")
