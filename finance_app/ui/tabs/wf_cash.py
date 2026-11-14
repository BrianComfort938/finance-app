"""Balances - count the money on hand, track each Wave account, and reconcile with the fund."""
from __future__ import annotations

import datetime as dt
import tkinter as tk
from tkinter import ttk

from ...core.office import fmt_amount
from ...tasks import publish as pub
from ...tasks import wf_close
from ...tasks import working_fund as wf
from ..base import BaseTab
from ..table_editor import TableEditor
from ..widgets import DataTable, DateEntry, StatusLabel, section


def _num(text: str) -> int:
    digits = "".join(ch for ch in str(text) if ch.isdigit())
    return int(digits) if digits else 0


class Tab(BaseTab):
    title = "Balances"

    def build(self) -> None:
        self.header()
        self.period_lbl = ttk.Label(self)
        self.period_lbl.pack(anchor="w")

        top = ttk.Frame(self)
        top.pack(fill="x", pady=(8, 0))
        top.columnconfigure(0, weight=1)
        top.columnconfigure(1, weight=1)
        top.columnconfigure(2, weight=1)

        # -- cash ---------------------------------------------------------------------------
        cash = section(top, "Cash")
        cash.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.qty: dict[str, tk.StringVar] = {}
        self.line_lbl: dict[str, ttk.Label] = {}
        for i, (row, value, kind) in enumerate(wf_close.CASH_ROWS):
            ttk.Label(cash, text=wf_close.denom_label(row, value, kind)).grid(row=i, column=0, sticky="w")
            v = tk.StringVar()
            v.trace_add("write", lambda *_: self._recalc())
            ttk.Entry(cash, textvariable=v, width=7).grid(row=i, column=1, padx=6, pady=1)
            lbl = ttk.Label(cash, text="0", width=12, anchor="e")
            lbl.grid(row=i, column=2, sticky="e")
            self.qty[wf_close.denom_key(row)] = v
            self.line_lbl[wf_close.denom_key(row)] = lbl
        self.cash_total = ttk.Label(cash, text="Total 0", font=("Segoe UI", 10, "bold"))
        self.cash_total.grid(row=len(wf_close.CASH_ROWS), column=0, columnspan=3, sticky="e", pady=(6, 0))

        # -- wave / orange ------------------------------------------------------------------
        mob = section(top, "Mobile")
        mob.grid(row=0, column=1, sticky="nsew", padx=(0, 8))
        self.wave_frame = ttk.Frame(mob)
        self.wave_frame.pack(fill="x")
        self.wave_vars: dict[str, tk.StringVar] = {}
        o = ttk.Frame(mob)
        o.pack(fill="x", pady=(8, 0))
        ttk.Label(o, text="Orange").pack(side="left")
        self.orange = tk.StringVar()
        self.orange.trace_add("write", lambda *_: self._recalc())
        ttk.Entry(o, textvariable=self.orange, width=14).pack(side="right")
        self.mobile_total = ttk.Label(mob, text="", font=("Segoe UI", 10, "bold"))
        self.mobile_total.pack(anchor="e", pady=(6, 0))
        ttk.Label(mob, text="Notes").pack(anchor="w", pady=(8, 0))
        self.notes = tk.StringVar()
        ttk.Entry(mob, textvariable=self.notes).pack(fill="x")
        btns = ttk.Frame(mob)
        btns.pack(fill="x", pady=(10, 0))
        self.save_btn = ttk.Button(btns, text="Save", style="Accent.TButton", command=self.save_count)
        self.save_btn.pack(side="left")
        ttk.Button(btns, text="Load", command=self.load_last).pack(side="left", padx=6)
        ttk.Button(btns, text="Clear", command=self.clear_count).pack(side="left")
        self.count_status = StatusLabel(mob, wraplength=320)
        self.count_status.pack(anchor="w", pady=(6, 0))

        # -- reconciliation -------------------------------------------------------------------
        rec = section(top, "Reconciliation")
        rec.grid(row=0, column=2, sticky="nsew")
        self.rec_vals: dict[str, ttk.Label] = {}
        for i, (key, label) in enumerate((("start", "Start"), ("spent", "Spent"),
                                          ("remaining", "Expected"), ("counted", "Counted"),
                                          ("difference", "Difference"))):
            ttk.Label(rec, text=label).grid(row=i, column=0, sticky="w", pady=2)
            lbl = ttk.Label(rec, text="-", font=("Segoe UI", 10, "bold"), anchor="e", width=14)
            lbl.grid(row=i, column=1, sticky="e", padx=(12, 0))
            self.rec_vals[key] = lbl
        ttk.Button(rec, text="Refresh", command=self.refresh).grid(row=7, column=0, sticky="w", pady=(8, 0))

        # -- wave accounts --------------------------------------------------------------------
        wa = section(self, "Wave accounts")
        wa.pack(fill="both", expand=True, pady=(10, 0))
        self.wave_table = DataTable(wa, [("name", "Account", 200), ("opening", "Opening", 100, "e"),
                                         ("in", "In", 100, "e"), ("out", "Out", 100, "e"),
                                         ("fees", "Fees", 80, "e"), ("spent", "Payments", 110, "e"),
                                         ("balance", "Balance", 110, "e"), ("counted", "Counted", 100, "e"),
                                         ("diff", "Difference", 100, "e")],
                                    height=4, money_cols=("opening", "in", "out", "fees", "spent", "balance",
                                                          "counted", "diff"))
        self.wave_table.pack(fill="both", expand=True)
        wb = ttk.Frame(wa)
        wb.pack(fill="x", pady=(6, 0))
        ttk.Button(wb, text="Accounts", command=lambda: self.app.open("settings:wave_accounts")).pack(side="left")
        self.publish_btn = ttk.Button(wb, text="Publish...", command=self.publish_wave)
        self.publish_btn.pack(side="left", padx=6)
        self.wave_status = StatusLabel(wb)
        self.wave_status.pack(side="left", padx=8)

        # -- transfers ------------------------------------------------------------------------
        tr = section(self, "Transfers")
        tr.pack(fill="both", expand=True, pady=(10, 0))
        form = ttk.Frame(tr)
        form.pack(fill="x")
        ttk.Label(form, text="Date").grid(row=0, column=0, sticky="w")
        self.t_date = DateEntry(form)
        self.t_date.grid(row=1, column=0, sticky="w", padx=(0, 8))
        self.t_from, self.t_to, self.t_amount, self.t_fee, self.t_desc = (tk.StringVar() for _ in range(5))
        for col, (label, var, width) in enumerate((("From", self.t_from, 18), ("To", self.t_to, 18)), start=1):
            ttk.Label(form, text=label).grid(row=0, column=col, sticky="w")
            box = ttk.Combobox(form, textvariable=var, width=width)
            box.configure(postcommand=lambda b=box: b.configure(values=self._places()))
            box.grid(row=1, column=col, sticky="w", padx=(0, 8))
        for col, (label, var, width) in enumerate((("Amount", self.t_amount, 12), ("Fee", self.t_fee, 8),
                                                   ("Description", self.t_desc, 30)), start=3):
            ttk.Label(form, text=label).grid(row=0, column=col, sticky="w")
            ttk.Entry(form, textvariable=var, width=width).grid(row=1, column=col, sticky="w", padx=(0, 8))
        self.add_tr_btn = ttk.Button(form, text="Add", command=self.add_transfer)
        self.add_tr_btn.grid(row=1, column=6, sticky="w")
        self.tr_status = StatusLabel(tr)
        self.tr_status.pack(anchor="w", pady=(4, 0))
        self.transfers = TableEditor(tr, self.app, "wave_transfers", height=5, compact=True)
        self.transfers.pack(fill="both", expand=True, pady=(4, 0))
        self._built_wave_for: tuple = ()
        self._autoloaded = False
        self._recalc()

    # ------------------------------------------------------------------ helpers
    def _places(self) -> list[str]:
        return ["cash", "orange"] + wf.wave_account_names(self.store)

    def _build_wave_inputs(self) -> None:
        names = tuple(wf.wave_account_names(self.store))
        if names == self._built_wave_for and self.wave_vars:
            return
        old = {k: v.get() for k, v in self.wave_vars.items()}
        for w in self.wave_frame.winfo_children():
            w.destroy()
        self.wave_vars = {}
        if not names:
            names = ("Wave",)
        for name in names:
            r = ttk.Frame(self.wave_frame)
            r.pack(fill="x", pady=1)
            ttk.Label(r, text=name).pack(side="left")
            v = tk.StringVar(value=old.get(name, ""))
            v.trace_add("write", lambda *_: self._recalc())
            ttk.Entry(r, textvariable=v, width=14).pack(side="right")
            self.wave_vars[name] = v
        self._built_wave_for = tuple(wf.wave_account_names(self.store))

    def counts(self) -> dict:
        return {k: _num(v.get()) for k, v in self.qty.items() if _num(v.get())}

    def wave_values(self) -> dict:
        return {k: _num(v.get()) for k, v in self.wave_vars.items() if _num(v.get())}

    def _recalc(self) -> None:
        counts = self.counts()
        for key, lbl in self.line_lbl.items():
            value = next(v for r, v, _k in wf_close.CASH_ROWS if wf_close.denom_key(r) == key)
            lbl.configure(text=fmt_amount(counts.get(key, 0) * value))
        s = wf_close.count_summary(counts, self.wave_values(), self.orange.get())
        self.cash_total.configure(text=f"Total {fmt_amount(s['cash_total'])}")
        self.mobile_total.configure(text=f"Total {fmt_amount(s['wave_total'] + s['orange'])}")
        self._counted = s["total"]
        self._update_reconciliation()

    def _update_reconciliation(self) -> None:
        summ = getattr(self, "_summary", None)
        if not summ:
            return
        rec = wf_close.reconciliation(summ, {"total": self._counted})
        for key in ("start", "spent", "remaining", "counted"):
            self.rec_vals[key].configure(text=fmt_amount(rec[key] or 0))
        diff = rec["difference"] or 0
        self.rec_vals["difference"].configure(text=fmt_amount(diff))

    # ------------------------------------------------------------------ load / save
    def on_show(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        period = wf.current_period(self.cfg)
        self.period_lbl.configure(text=f"Period {period or '-'}     {dt.date.today():%d/%m/%Y}")
        self._build_wave_inputs()
        store, cfg = self.store, self.cfg

        def task(ctx):
            return {"summary": wf.fund_summary(store, cfg, period) if period else None,
                    "waves": wf_close.wave_balances(store), "last": wf_close.latest_cash_count(store, period)}

        def done(data):
            self._summary = data["summary"]
            self._last = data["last"]
            counted = (data["last"] or {}).get("wave") or {}
            rows = []
            for b in data["waves"]:
                c = counted.get(b["name"])
                rows.append({**b, "counted": c, "diff": (c - b["balance"]) if c is not None else None})
            self.wave_table.set_rows(rows, checked=False)
            if not self._autoloaded and data["last"] and not self.counts() and not self.wave_values():
                self._autoloaded = True
                self.load_last()
            self._recalc()

        self.run(task, name="Balances", on_success=done, quiet_start=True, show_errors=False,
                 on_error=lambda e: self.count_status.show(str(e), "error"))

    def save_count(self) -> None:
        period = wf.current_period(self.cfg)
        if not period:
            self.error("Set the period first.", "Save")
            return
        counts, wave, orange, notes = self.counts(), self.wave_values(), self.orange.get(), self.notes.get()
        if not counts and not wave and not _num(orange):
            self.error("Enter an amount.", "Save")
            return
        row = wf_close.save_cash_count(self.store, period, counts, wave, orange, notes)
        self.count_status.show(f"Saved count {fmt_amount(row['total'])}", "ok")
        self.refresh()

    def load_last(self) -> None:
        last = wf_close.latest_cash_count(self.store, wf.current_period(self.cfg))
        if not last:
            self.info("No saved count.", "Load")
            return
        self.clear_count()
        for k, v in (last.get("counts") or {}).items():
            if k in self.qty:
                self.qty[k].set(str(v))
        self._build_wave_inputs()
        for k, v in (last.get("wave") or {}).items():
            if k in self.wave_vars:
                self.wave_vars[k].set(str(v))
        self.orange.set(str(last.get("orange") or ""))
        self.notes.set(last.get("notes") or "")

    def clear_count(self) -> None:
        for v in list(self.qty.values()) + list(self.wave_vars.values()):
            v.set("")
        self.orange.set("")
        self.notes.set("")

    # ------------------------------------------------------------------ transfers / publish
    def add_transfer(self) -> None:
        try:
            date = self.t_date.get_date()
            wf_close.add_transfer(self.store, self.cfg, date, self.t_from.get().strip(), self.t_to.get().strip(),
                                  self.t_amount.get(), self.t_fee.get(), self.t_desc.get())
        except ValueError as e:
            self.error(str(e), "Transfer")
            return
        self.tr_status.show(f"Transfer {self.t_from.get().strip()} to {self.t_to.get().strip()} recorded", "ok")
        for v in (self.t_amount, self.t_fee, self.t_desc):
            v.set("")
        self.refresh()

    def publish_wave(self) -> None:
        try:
            wave = pub.wave_figures(self.store, self.cfg)
            pub.mission_key(self.cfg)
        except ValueError as e:
            self.error(str(e), "Publish")
            return
        if not self.confirm(f"Publish Wave balance {fmt_amount(wave['value'])}?", "Publish"):
            return
        self.run(lambda ctx: pub.publish_wave_only(ctx, self.cfg, self.store), name="Publish",
                 buttons=[self.publish_btn])
