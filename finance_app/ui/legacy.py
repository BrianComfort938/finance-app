"""File -> Import old data: one-time import of the old MySQL tables and the working-fund Review Page data."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ..tasks import legacy_import as li
from . import theme
from .widgets import DataTable, StatusLabel

MYSQL_PARTS = [
    ("checks", "Payments"),
    ("checks_db", "Checks"),
    ("missionaries", "Missionaries"),
    ("apartments", "Apartments"),
    ("utility_bills", "Bills"),
]


class ImportWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.cfg = app.cfg
        self.plan: list[li.PlanItem] = []
        self.title("Migrate")
        self.geometry("980x720")
        self.transient(app)
        theme.track(self)
        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Migrate", style="Title.TLabel").pack(anchor="w", pady=(0, 8))

        # -- A: MySQL --------------------------------------------------------------------------
        a = ttk.LabelFrame(body, text="MySQL", padding=10)
        a.pack(fill="x")
        self.use_mysql = tk.BooleanVar(value=False)
        top = ttk.Frame(a)
        top.pack(fill="x")
        ttk.Checkbutton(top, text="Include", variable=self.use_mysql).pack(side="left")
        ttk.Button(top, text="Settings", command=lambda: self.app.open("settings:legacy")).pack(side="right")
        self.list_btn = ttk.Button(top, text="Find", command=self.find_tables)
        self.list_btn.pack(side="right", padx=6)
        self.tx_frame = ttk.Frame(a)
        self.tx_frame.pack(fill="x", pady=(6, 0))
        self.tx_vars: dict[str, tk.BooleanVar] = {}
        parts = ttk.Frame(a)
        parts.pack(fill="x", pady=(6, 0))
        self.part_vars = {}
        for i, (key, label) in enumerate(MYSQL_PARTS):
            v = tk.BooleanVar(value=True)
            self.part_vars[key] = v
            ttk.Checkbutton(parts, text=label, variable=v).grid(row=i // 2, column=i % 2, sticky="w", padx=(0, 20))

        # -- B: working-fund folder ---------------------------------------------------------------
        b = ttk.LabelFrame(body, text="Working fund", padding=10)
        b.pack(fill="x", pady=(10, 0))
        self.use_wf = tk.BooleanVar(value=li.DEFAULT_WF_FOLDER.exists())
        self.wf_folder = tk.StringVar(value=str(li.DEFAULT_WF_FOLDER))
        row = ttk.Frame(b)
        row.pack(fill="x")
        ttk.Checkbutton(row, text="Include", variable=self.use_wf).pack(side="left")
        ttk.Entry(row, textvariable=self.wf_folder, width=70).pack(side="left", padx=6, fill="x", expand=True)
        ttk.Button(row, text="Browse...", command=lambda: self._browse_dir(self.wf_folder)).pack(side="left")

        # -- C: analyse history ------------------------------------------------------------------
        c = ttk.LabelFrame(body, text="History", padding=10)
        c.pack(fill="x", pady=(10, 0))
        self.use_hist = tk.BooleanVar(value=li.DEFAULT_ANALYSE_CSV.exists())
        self.hist_file = tk.StringVar(value=str(li.DEFAULT_ANALYSE_CSV))
        row = ttk.Frame(c)
        row.pack(fill="x")
        ttk.Checkbutton(row, text="Include", variable=self.use_hist).pack(side="left")
        ttk.Entry(row, textvariable=self.hist_file, width=70).pack(side="left", padx=6, fill="x", expand=True)
        ttk.Button(row, text="Browse...", command=self._browse_hist).pack(side="left")

        # -- preview ------------------------------------------------------------------------------
        ttk.Label(body, text="Preview", style="Title.TLabel").pack(anchor="w", pady=(12, 0))
        self.preview = DataTable(body, [("source", "Source", 330), ("table", "Into", 160), ("new", "New", 80, "e"),
                                        ("dup", "Existing", 100, "e"), ("other", "Other", 110, "e")],
                                 height=7)
        self.preview.pack(fill="both", expand=True, pady=(4, 6))
        bar = ttk.Frame(body)
        bar.pack(fill="x")
        self.preview_btn = ttk.Button(bar, text="Preview", command=self.do_preview)
        self.preview_btn.pack(side="left")
        self.import_btn = ttk.Button(bar, text="Import", style="Accent.TButton", command=self.do_import,
                                     state="disabled")
        self.import_btn.pack(side="left", padx=6)
        ttk.Button(bar, text="Close", command=self.destroy).pack(side="right")
        self.status = StatusLabel(body, wraplength=920, justify="left")
        self.status.pack(fill="x", pady=(6, 0))

    # -- helpers -----------------------------------------------------------------------------
    def _browse_dir(self, var: tk.StringVar) -> None:
        p = filedialog.askdirectory(parent=self, initialdir=var.get() if Path(var.get()).exists() else None)
        if p:
            var.set(p)

    def _browse_hist(self) -> None:
        p = filedialog.askopenfilename(parent=self, filetypes=[("CSV", "*.csv")])
        if p:
            self.hist_file.set(p)

    def find_tables(self) -> None:

        def done(names):
            for w in self.tx_frame.winfo_children():
                w.destroy()
            self.tx_vars = {}
            if not names:
                ttk.Label(self.tx_frame, text="None").pack(anchor="w")
            for n in names:
                v = tk.BooleanVar(value=True)
                self.tx_vars[n] = v
                ttk.Checkbutton(self.tx_frame, text=n, variable=v).pack(side="left", padx=(0, 12))
            self.use_mysql.set(True)
            self.status.show(f"{len(names)} table(s)", "ok")

        self.app.runner.run(lambda ctx: li.mysql_transaction_tables(self.cfg), name="Find",
                            on_success=done, on_error=lambda e: self.status.show(str(e), "error"))

    # -- preview / import ------------------------------------------------------------------------
    def _gather(self):
        use_mysql, use_wf, use_hist = self.use_mysql.get(), self.use_wf.get(), self.use_hist.get()
        tx_tables = [n for n, v in self.tx_vars.items() if v.get()]
        parts = {k for k, v in self.part_vars.items() if v.get()}
        folder, hist = Path(self.wf_folder.get()), Path(self.hist_file.get())
        mission = self.cfg.get("mission.cloud_key") or ""
        store = self.app.store

        def task(ctx):
            sources: list[li.Source] = []
            if use_mysql:
                sources += li.read_mysql(self.cfg, tx_tables, parts, ctx.log)
            if use_wf:
                if not folder.exists():
                    ctx.warn(f"Folder not found: {folder}")
                else:
                    found = li.read_working_fund_folder(folder, mission)
                    if not found:
                        ctx.warn(f"No working-fund data files in {folder}")
                    sources += found
            if use_hist:
                if hist.exists():
                    sources += li.read_analyse_history(hist)
                else:
                    ctx.warn(f"File not found: {hist}")
            return li.build_plan(store, sources)
        return task

    def do_preview(self) -> None:
        if not (self.use_mysql.get() or self.use_wf.get() or self.use_hist.get()):
            self.status.show("Select a source.", "warn")
            return
        self.import_btn.configure(state="disabled")
        self.app.runner.run(self._gather(), name="Preview", on_success=self._show_plan,
                            on_error=lambda e: self.status.show(str(e), "error"))

    def _show_plan(self, plan) -> None:
        self.plan = plan
        self.preview.clear()
        for p in plan:
            self.preview.add_row({"source": p.source, "table": p.table, "new": len(p.new), "dup": p.duplicates,
                                  "other": p.other_mission or ""})
        n = sum(len(p.new) for p in plan)
        self.import_btn.configure(state="normal" if n else "disabled")
        self.status.show(f"{n} new")

    def do_import(self) -> None:
        n = sum(len(p.new) for p in self.plan)
        if not n or not messagebox.askyesno("Import", f"Import {n} record(s)?", parent=self):
            return
        self.import_btn.configure(state="disabled")
        plan = self.plan

        def done(res):
            added = sum(v["added"] for v in res.values())
            failed = sum(v["failed"] for v in res.values())
            self.plan = []
            self.status.show(f"Imported {added}." + (f" Failed {failed}." if failed else ""),
                             "ok" if not failed else "warn")
            from ..core import accounts
            accounts.invalidate()
            self.app.refresh_current()

        self.app.runner.run(lambda ctx: li.apply_plan(self.app.store, plan, ctx), name="Migrate",
                            on_success=done, on_error=lambda e: self.status.show(str(e), "error"))


def open_import(app) -> None:
    ImportWindow(app)
