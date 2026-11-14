"""Reports: pick a report, set its parameters, view it as a table + bar chart, export to Excel."""
from __future__ import annotations

import datetime as dt
import os
import tkinter as tk
from tkinter import filedialog, ttk

from ... import OUTPUT_DIR
from ...tasks import reports as rp
from .. import theme
from ..base import BaseTab
from ..widgets import DataTable, StatusLabel, section

STATUSES = ("", "drafted", "receipted", "journaled", "void")
KINDS = ("", "power", "water")


class Tab(BaseTab):
    title = "Reports"

    def build(self) -> None:
        self.header()
        self.report: rp.Report | None = None
        self.key = "expenses_by_account"

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        # picker
        left = section(body, "Report")
        left.grid(row=0, column=0, sticky="nsw", padx=(0, 10))
        self.pick = tk.StringVar(value=self.key)
        for key, title in rp.REPORT_TITLES.items():
            ttk.Radiobutton(left, text=title, value=key, variable=self.pick,
                            command=lambda: self.select_report(self.pick.get())).pack(anchor="w", pady=2)

        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(2, weight=1)

        # parameters
        self.params_box = section(right, "Filters")
        self.params_box.grid(row=0, column=0, sticky="ew")
        self.vars = {
            "period": tk.StringVar(value=str(self.cfg.get("working_fund.period") or "")),
            "date_from": tk.StringVar(), "date_to": tk.StringVar(),
            "year": tk.StringVar(value=str(dt.date.today().year)),
            "status": tk.StringVar(), "kind": tk.StringVar(),
        }
        self.param_widgets: dict[str, tuple[ttk.Label, tk.Widget]] = {}
        specs = [("period", "Period", ttk.Entry(self.params_box, textvariable=self.vars["period"], width=8)),
                 ("year", "Year", ttk.Entry(self.params_box, textvariable=self.vars["year"], width=8)),
                 ("status", "Status", ttk.Combobox(self.params_box, textvariable=self.vars["status"],
                                                   values=STATUSES, state="readonly", width=12)),
                 ("kind", "Kind", ttk.Combobox(self.params_box, textvariable=self.vars["kind"],
                                               values=KINDS, state="readonly", width=10)),
                 ("date_from", "From", ttk.Entry(self.params_box, textvariable=self.vars["date_from"], width=12)),
                 ("date_to", "To", ttk.Entry(self.params_box, textvariable=self.vars["date_to"], width=12))]
        for name, label, w in specs:
            self.param_widgets[name] = (ttk.Label(self.params_box, text=label), w)
        bar = ttk.Frame(self.params_box)
        bar.grid(row=0, column=20, sticky="e", padx=(16, 0))
        self.params_box.columnconfigure(19, weight=1)
        self.run_btn = ttk.Button(bar, text="Run", style="Accent.TButton", command=self.run_report)
        self.run_btn.pack(side="left")
        self.export_btn = ttk.Button(bar, text="Export...", command=self.export, state="disabled")
        self.export_btn.pack(side="left", padx=(8, 0))

        self.title_lbl = ttk.Label(right, text="", font=("Segoe UI", 12, "bold"))
        self.title_lbl.grid(row=1, column=0, sticky="w", pady=(10, 2))

        self.table_host = ttk.Frame(right)
        self.table_host.grid(row=2, column=0, sticky="nsew")
        chart_box = section(right, "Chart")
        chart_box.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        self.chart_title = ttk.Label(chart_box, text="")
        self.chart_title.pack(anchor="w")
        self.canvas = tk.Canvas(chart_box, height=190, highlightthickness=0)
        self.canvas._theme_bg = "surface"
        self.canvas.pack(fill="both", expand=True)
        theme.track(self.canvas)
        self.canvas.bind("<Configure>", lambda e: self._draw_chart())
        theme.on_change(self._on_theme)
        self.status = StatusLabel(right, wraplength=900, justify="left")
        self.status.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        # an empty table of the same height from the start, so the page keeps its size when results arrive
        self.table: DataTable | None = DataTable(self.table_host, [("x", "", 200)], height=12)
        self.table.pack(fill="both", expand=True)
        self.select_report(self.key, run=False)

    # ------------------------------------------------------------------ picking
    def select_report(self, key: str, run: bool = True) -> None:
        if key not in rp.REPORT_TITLES:
            return
        self.key = key
        self.pick.set(key)
        for lbl, w in self.param_widgets.values():
            lbl.grid_forget()
            w.grid_forget()
        col = 0
        for name in rp.REPORT_PARAMS[key]:
            lbl, w = self.param_widgets[name]
            lbl.grid(row=0, column=col, sticky="w", padx=(0 if col == 0 else 12, 4))
            w.grid(row=0, column=col + 1, sticky="w")
            col += 2
        self.title_lbl.configure(text=rp.REPORT_TITLES[key])
        if run:
            self.run_report()

    def on_show(self) -> None:
        if not self.vars["period"].get():
            self.vars["period"].set(str(self.cfg.get("working_fund.period") or ""))

    # ------------------------------------------------------------------ running
    def _params(self) -> dict:
        p = {}
        for name in rp.REPORT_PARAMS[self.key]:
            val = self.vars[name].get().strip()
            if name in ("date_from", "date_to"):
                val = rp.parse_param_date(val)   # ValueError -> shown by the caller
            p[name] = val
        return p

    def run_report(self) -> None:
        try:
            params = self._params()   # read Tk variables on the GUI thread
        except ValueError as e:
            self.status.show(str(e), "error")
            return
        key = self.key
        start = int(self.cfg.get("cloud.fund_start_default") or 0)
        self.status.show("")
        self.run(lambda ctx: rp.run_report(self.store, key, params, start), name=rp.REPORT_TITLES[key],
                 buttons=[self.run_btn], on_success=self.show_report, quiet_start=True)

    def show_report(self, report: rp.Report) -> None:
        self.report = report
        for w in self.table_host.winfo_children():
            w.destroy()
        cols = [(c[0], c[1], c[2], c[3]) for c in report.columns]
        self.table = DataTable(self.table_host, cols, height=12,
                               money_cols=[c[0] for c in report.columns if c[4] in ("money", "int")])
        self.table.pack(fill="both", expand=True)
        for r in report.rows:
            self.table.add_row(r)
        if report.totals:
            iid = self.table.add_row(report.totals, tags=("total",))
            self._style_total()
            self.table.tree.see(iid)
        self.title_lbl.configure(text=report.title + (f"   {report.subtitle}" if report.subtitle else ""))
        self.chart_title.configure(text=report.chart_title)
        msg = f"{len(report.rows)} row(s)"
        if report.notes:
            msg += "     " + "     ".join(report.notes)
        self.status.show(msg, "info")
        self.export_btn.configure(state="normal" if report.rows else "disabled")
        self._draw_chart()

    def _style_total(self) -> None:
        if self.table is not None:
            self.table.tree.tag_configure("total", font=("Segoe UI", theme.font_size(), "bold"),
                                          background=theme.color("heading_bg"))

    def _on_theme(self) -> None:
        try:
            self._style_total()
            self._draw_chart()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------ chart
    def _draw_chart(self) -> None:
        c = self.canvas
        try:
            c.delete("all")
        except tk.TclError:
            return
        data = [(lbl, v) for lbl, v in (self.report.chart if self.report else []) if v][:15]
        w, h = max(c.winfo_width(), 200), max(c.winfo_height(), 120)
        fg, muted, accent, bad = theme.color("fg"), theme.color("muted"), theme.color("accent"), theme.color("bad")
        if not data:
            c.create_text(w // 2, h // 2, text="No data", fill=muted)
            return
        from tkinter import font as tkfont
        fnt = tkfont.Font(family="Segoe UI", size=9)
        label_w = min(300, int(w * 0.35))
        value_w = 90
        bar_w = max(20, w - label_w - value_w - 16)
        top = max(abs(v) for _, v in data) or 1
        row_h = max(14, min(26, (h - 10) // len(data)))
        for i, (lbl, v) in enumerate(data):
            y = 6 + i * row_h
            text = str(lbl)
            while text and fnt.measure(text) > label_w - 12:
                text = text[:-2] + "…" if len(text) > 2 else ""
            c.create_text(label_w - 6, y + row_h / 2, text=text, anchor="e", fill=fg, font=("Segoe UI", 9))
            length = int(bar_w * abs(v) / top)
            c.create_rectangle(label_w, y + 3, label_w + max(length, 1), y + row_h - 3,
                               fill=accent if v >= 0 else bad, outline="")
            c.create_text(label_w + length + 6, y + row_h / 2, text=f"{v:,}", anchor="w", fill=muted,
                          font=("Segoe UI", 9))

    # ------------------------------------------------------------------ export
    def export(self) -> None:
        if not self.report:
            return
        default = f"{self.report.key}_{dt.datetime.now():%Y%m%d_%H%M}.xlsx"
        path = filedialog.asksaveasfilename(parent=self, initialdir=str(OUTPUT_DIR), initialfile=default,
                                            defaultextension=".xlsx", filetypes=[("Excel workbook", "*.xlsx")])
        if not path:
            return
        try:
            rp.export_report(self.report, path)
        except Exception as e:  # noqa: BLE001
            self.error(str(e))
            return
        self.status.show(f"Exported {path}", "ok")
        try:
            os.startfile(path)  # noqa: S606 - file the user just chose
        except OSError:
            pass
