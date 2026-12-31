"""Period Close - account totals, closure PRF, period transaction list, balance history, next period."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ...core.office import fmt_amount
from ...tasks import wf_close
from ...tasks.payments import PRF_METHODS
from ...tasks import working_fund as wf
from ...tasks.wf_print import output_html
from ..base import BaseTab
from ..table_editor import TableEditor
from ..widgets import DataTable, StatusLabel, section


class Tab(BaseTab):
    title = "Close"

    def build(self) -> None:
        self.header()
        self.data: dict = {}
        self.last_prf = ""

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
        self.refresh_btn = ttk.Button(bar, text="Refresh", command=self.refresh)
        self.refresh_btn.pack(side="left")
        self.current_lbl = ttk.Label(bar)
        self.current_lbl.pack(side="left", padx=12)

        summ = section(self, "Summary")
        summ.pack(fill="x", pady=(10, 0))
        self.vals: dict[str, ttk.Label] = {}
        for i, (key, label) in enumerate((("start", "Start"), ("spent", "Spent"),
                                          ("remaining", "Expected"), ("counted", "Counted"),
                                          ("difference", "Difference"))):
            ttk.Label(summ, text=label).grid(row=0, column=i, sticky="w", padx=(0, 28))
            lbl = ttk.Label(summ, text="-", font=("Segoe UI", 13, "bold"))
            lbl.grid(row=1, column=i, sticky="w", padx=(0, 28))
            self.vals[key] = lbl
        self.count_lbl = ttk.Label(summ)
        self.count_lbl.grid(row=2, column=0, columnspan=5, sticky="w", pady=(4, 0))

        act = ttk.Frame(self)
        act.pack(fill="x", pady=10)
        self.prf_btn = ttk.Button(act, text="PRF", style="Accent.TButton", command=self.fill_prf)
        self.prf_btn.pack(side="left")
        self.prf_method = tk.StringVar(value="Check")
        ttk.Combobox(act, textvariable=self.prf_method, values=list(PRF_METHODS.values()), state="readonly",
                     width=7).pack(side="left", padx=(6, 0))
        self.list_btn = ttk.Button(act, text="Print", command=self.print_list)
        self.list_btn.pack(side="left", padx=6)
        self.log_btn = ttk.Button(act, text="Log", command=self.log_balance)
        self.log_btn.pack(side="left")
        ttk.Button(act, text="Count", command=lambda: self.app.show_tab("wf_cash")).pack(side="left", padx=6)
        self.close_btn = ttk.Button(act, text="Close...", command=self.close_period)
        self.close_btn.pack(side="right")
        self.status = StatusLabel(self, wraplength=1000)
        self.status.pack(fill="x")

        panes = ttk.Frame(self)
        panes.pack(fill="both", expand=True, pady=(6, 0))
        panes.columnconfigure(0, weight=3)
        panes.columnconfigure(1, weight=2)
        panes.rowconfigure(0, weight=1)
        left = section(panes, "Accounts")
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.acct_table = DataTable(left, [("code", "Code", 50), ("name", "Account", 330), ("total", "Total", 110, "e")],
                                    height=10, money_cols=("total",))
        self.acct_table.pack(fill="both", expand=True)
        self.total_lbl = ttk.Label(left, font=("Segoe UI", 10, "bold"))
        self.total_lbl.pack(anchor="e", pady=(4, 0))
        right = section(panes, "Periods")
        right.grid(row=0, column=1, sticky="nsew")
        self.periods = TableEditor(right, self.app, "fund_periods", height=8, compact=True)
        self.periods.pack(fill="both", expand=True)

        hist = section(self, "History")
        hist.pack(fill="both", expand=True, pady=(10, 0))
        self.history = TableEditor(hist, self.app, "balance_log", height=6, compact=True)
        self.history.pack(fill="both", expand=True)
        self._loaded = False

    # ------------------------------------------------------------------ data
    def on_show(self) -> None:
        self.current_lbl.configure(text=f"Current {wf.current_period(self.cfg) or '-'}")
        if not self._loaded:
            self._loaded = True
            self.refresh()

    def _period(self) -> str:
        p = wf.norm_period(self.period.get())
        self.period.set(p)
        return p

    def refresh(self) -> None:
        period = self._period()
        if not period:
            self.error("Choose a period.", "Close")
            return
        store, cfg = self.store, self.cfg

        def task(ctx):
            rows = wf.period_transactions(store, period)
            summary = wf.fund_summary(store, cfg, period)
            count = wf_close.latest_cash_count(store, period)
            return {"rows": rows, "summary": summary, "count": count, "totals": wf.account_totals(rows),
                    "rec": wf_close.reconciliation(summary, count)}

        def done(d):
            self.data = d
            rec = d["rec"]
            for key in ("start", "spent", "remaining"):
                self.vals[key].configure(text=fmt_amount(rec[key]))
            self.vals["counted"].configure(text="-" if rec["counted"] is None else fmt_amount(rec["counted"]))
            diff = rec["difference"]
            self.vals["difference"].configure(text="-" if diff is None else fmt_amount(diff))
            c = d["count"]
            self.count_lbl.configure(text=(f"{str(c['counted_at'])[:16].replace('T', ' ')}     Cash "
                                           f"{fmt_amount(c.get('cash_total') or 0)}     Wave {fmt_amount(c.get('wave_total') or 0)}"
                                           f"     Orange {fmt_amount(c.get('orange') or 0)}") if c else "")
            self.acct_table.set_rows(d["totals"], checked=False)
            self.total_lbl.configure(text=f"Total {fmt_amount(sum(a['total'] for a in d['totals']))}     "
                                          f"Count {len(d['rows'])}")
            self.status.show("")

        self.run(task, name="Close", buttons=[self.refresh_btn], on_success=done, quiet_start=True)

    # ------------------------------------------------------------------ actions
    def fill_prf(self) -> None:
        period, method = self._period(), self.prf_method.get()

        def done(res):
            self.last_prf = str(res["path"])
            if res["unmapped"]:
                self.status.show(f"PRF: {len(res['unmapped'])} account(s) did not fit", "warn")

        self.run(lambda ctx: wf_close.make_closure(ctx, self.cfg, self.store, period, method=method), name="PRF",
                 buttons=[self.prf_btn], on_success=done)

    def print_list(self) -> None:
        period = self._period()
        rows = sorted(wf.period_transactions(self.store, period), key=lambda r: (r.get("date") or "", r.get("recorded_at") or ""))
        if not rows:
            self.info("No transactions.", "Print")
            return
        page = wf_close.period_html(self.cfg, period, rows)
        self.run(lambda ctx: output_html(ctx, self.cfg, page, f"period_{period}", keep=True), name="Print",
                 buttons=[self.list_btn], on_success=lambda m: self.status.show(f"List {m}", "ok"))

    def log_balance(self) -> None:
        period = self._period()
        row = wf_close.log_balance(self.store, self.cfg, period)
        self.status.show(f"Logged {fmt_amount(row['balance'])}", "ok")

    def close_period(self) -> None:
        period = self._period()
        try:
            nxt = wf.next_period(period)
        except ValueError as e:
            self.error(str(e), "Close")
            return
        default = int(self.cfg.get("cloud.fund_start_default") or 0)
        start = self.ask_start(nxt, default)
        if start is None:
            return
        if not self.confirm(f"Close period {period} and open {nxt} with {fmt_amount(start)}?", "Close"):
            return
        try:
            new = wf_close.close_period(self.store, self.cfg, period, self.last_prf, start)
        except ValueError as e:
            self.error(str(e), "Close")
            return
        self.period.set(new)
        self.app.refresh_banner()
        self.status.show(f"Period {period} closed. Period {new} open.", "ok")
        self.on_show()
        self.refresh()

    def ask_start(self, nxt: str, default: int) -> int | None:
        from ..dialogs import ask_text
        text = ask_text(self, f"Start for period {nxt}", f"{default:,}", "Close")
        if text is None:
            return None
        digits = "".join(ch for ch in text if ch.isdigit())
        return int(digits) if digits else default
