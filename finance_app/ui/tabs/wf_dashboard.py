"""Fund Dashboard - one working-fund period at a glance (port of the working-fund dashboard)."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ...core import accounts
from ...core.office import fmt_amount
from ...tasks import wf_cloud
from ...tasks import working_fund as wf
from ..base import BaseTab
from ..table_editor import TableEditor
from ..wf_charts import BarChart
from ..widgets import DataTable, StatusLabel, section, MapPanel

MODES = {"Recorded": "recorded", "All": "all"}


class Tab(BaseTab):
    title = "Dashboard"

    def build(self) -> None:
        self.header()
        self.data: dict = {}

        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar, text="Period").pack(side="left")
        self.period = tk.StringVar(value=wf.current_period(self.cfg))
        self.period_box = ttk.Combobox(bar, textvariable=self.period, width=8,
                                       postcommand=lambda: self.period_box.configure(
                                           values=wf.known_periods(self.store, self.cfg)))
        self.period_box.pack(side="left", padx=(6, 12))
        self.period_box.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        self.period_box.bind("<Return>", lambda e: self.refresh())
        self.mode = tk.StringVar(value=next((k for k, v in MODES.items() if v == self.cfg.get("cloud.balance_mode")),
                                            "Recorded"))
        mbox = ttk.Combobox(bar, textvariable=self.mode, values=list(MODES), state="readonly", width=10)
        mbox.pack(side="left")
        mbox.bind("<<ComboboxSelected>>", lambda e: self._mode_changed())
        self.refresh_btn = ttk.Button(bar, text="Refresh", style="Accent.TButton", command=self.refresh)
        self.refresh_btn.pack(side="left", padx=10)
        self.status = StatusLabel(bar)
        self.status.pack(side="left", padx=10)

        cards = section(self, "Summary")
        cards.pack(fill="x", pady=(10, 0))
        self.v_start = tk.StringVar()
        ttk.Label(cards, text="Start").grid(row=0, column=0, sticky="w")
        ttk.Entry(cards, textvariable=self.v_start, width=14).grid(row=1, column=0, sticky="w")
        self.save_start_btn = ttk.Button(cards, text="Save", command=self.save_start)
        self.save_start_btn.grid(row=1, column=1, sticky="w", padx=(6, 24))
        self.card_vals: dict[str, ttk.Label] = {}
        for i, (key, label) in enumerate((("spent", "Spent"), ("remaining", "Remaining"), ("count", "Transactions"),
                                          ("pending", "Pending")), start=2):
            ttk.Label(cards, text=label).grid(row=0, column=i, sticky="w", padx=(0, 30))
            lbl = ttk.Label(cards, text="-", font=("Segoe UI", 14, "bold"))
            lbl.grid(row=1, column=i, sticky="w", padx=(0, 30))
            self.card_vals[key] = lbl

        where = section(self, "Map")
        where.pack(fill="x", pady=(10, 0))
        self.map = MapPanel(where, height=260)
        self.map.pack(fill="x")

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, pady=(10, 0))
        self.tables: dict[str, DataTable] = {}
        self.charts: dict[str, BarChart] = {}
        for key, label in (("account", "Account"), ("method", "Method"), ("beneficiary", "Beneficiary"),
                           ("date", "Day")):
            f = ttk.Frame(nb, padding=8)
            nb.add(f, text=label)
            f.columnconfigure(0, weight=2)
            f.columnconfigure(1, weight=3)
            f.rowconfigure(0, weight=1)
            cols = ([("key", "Code", 50), ("number", "Number", 80), ("name", "Name", 200)] if key == "account"
                    else [("label", label, 260)])
            t = DataTable(f, cols + [("count", "Count", 55, "e"), ("total", "Total", 100, "e")], height=8,
                          money_cols=("total",))
            t.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
            c = BarChart(f, height=230)
            c.grid(row=0, column=1, sticky="nsew")
            self.tables[key], self.charts[key] = t, c

        tx = section(self, "Transactions")
        tx.pack(fill="both", expand=True, pady=(10, 0))
        self.editor = TableEditor(tx, self.app, "transactions", height=10,
                                  row_filter=self._period_filter(wf.current_period(self.cfg)))
        self.editor.pack(fill="both", expand=True)
        self._loaded_once = False

    # ------------------------------------------------------------------ data
    @staticmethod
    def _period_filter(period: str):
        return lambda r, p=period: wf.same_period(r.get("period"), p)

    def on_show(self) -> None:
        if not self._loaded_once:
            self._loaded_once = True
            self.refresh()

    def _mode_changed(self) -> None:
        self.cfg.set("cloud.balance_mode", MODES[self.mode.get()])
        try:
            self.cfg.save()
        except OSError:
            pass
        self.refresh()

    def refresh(self) -> None:
        period = wf.norm_period(self.period.get())
        if not period:
            self.error("Choose a period.", "Dashboard")
            return
        self.period.set(period)
        mode = MODES[self.mode.get()]
        store, cfg = self.store, self.cfg
        pending = [t for t in wf_cloud.last_pending()] if mode == "all" else []

        def task(ctx):
            rows = wf.period_transactions(store, period)
            return {"rows": rows, "summary": wf.fund_summary(store, cfg, period, pending, mode),
                    "breakdowns": wf.breakdowns(rows)}

        def done(data):
            self.data = data
            s = data["summary"]
            self.v_start.set(f"{s['start']:,}")
            self.card_vals["spent"].configure(text=f"{fmt_amount(s['spent'])}")
            rem = s["remaining"]
            self.card_vals["remaining"].configure(text=f"{fmt_amount(rem)}")
            self.card_vals["count"].configure(text=str(s["recorded_count"]))
            self.card_vals["pending"].configure(
                text=f"{s['pending_count']} ({fmt_amount(s['pending_total'])})" if mode == "all" else "-")
            for r in data["breakdowns"].get("account", []):
                a = accounts.ACCOUNTS.get(r.get("key") or "") if r.get("key") else None
                r["number"], r["name"] = (a.numbers, a.name) if a else ("", "")
            for key, rows in data["breakdowns"].items():
                self.tables[key].set_rows(rows, checked=False)
                chart_rows = rows if key != "date" else rows[-14:]
                self.charts[key].set_data([(r["label"], r["total"]) for r in chart_rows])
            self.map.show_points(self._points(data["rows"]))
            self.editor.row_filter = self._period_filter(period)
            self.editor.refresh()

        self.run(task, name="Dashboard", buttons=[self.refresh_btn], on_success=done, quiet_start=True)

    def save_start(self) -> None:
        period = wf.norm_period(self.period.get())
        amount = self.v_start.get()
        try:
            wf.set_fund_start(self.store, self.cfg, period, amount)
        except ValueError as e:
            self.error(str(e), "Start")
            return
        self.refresh()

    @staticmethod
    def _points(rows: list) -> list[dict]:
        pts = []
        for r in rows:
            loc = r.get("location") or {}
            if isinstance(loc, dict) and isinstance(loc.get("lat"), (int, float)):
                pts.append({"lat": loc["lat"], "lon": loc["lon"], "label": r.get("beneficiary") or ""})
        return pts
