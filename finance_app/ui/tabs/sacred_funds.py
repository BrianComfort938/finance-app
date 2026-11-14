"""Sacred Funds: calculate the monthly missionary fund distribution and pay it through IMOS."""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, ttk

from ...core.office import fmt_amount
from ...tasks import sacred
from ..base import BaseTab
from ..widgets import DataTable, StatusLabel, section

XLSX_TYPES = [("Excel / CSV", "*.xlsx *.xlsm *.csv"), ("All files", "*.*")]
SUBMITTED, FAILED, SKIPPED = "Submitted", "Failed", "Skipped"


class Tab(BaseTab):
    title = "Allotments"

    def build(self) -> None:
        self.header()
        self.mode = tk.StringVar(value="db")
        self.final = tk.BooleanVar(value=False)
        self.refresh_first = tk.BooleanVar(value=False)
        self.roster_path, self.bal_path = tk.StringVar(), tk.StringVar()
        self.workers = tk.IntVar(value=int(self.cfg.get("sacred_fund.workers") or 2))
        self._last_mode = "db"

        # -- 1. source --------------------------------------------------------------------
        s1 = section(self, "Calculate")
        s1.pack(fill="x")
        s1.columnconfigure(2, weight=1)
        ttk.Radiobutton(s1, text="Roster", variable=self.mode, value="db",
                        command=self._mode_changed).grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Checkbutton(s1, text="Update first", variable=self.refresh_first
                        ).grid(row=1, column=0, columnspan=3, sticky="w", padx=(24, 0))
        ttk.Radiobutton(s1, text="Files", variable=self.mode,
                        value="soutien", command=self._mode_changed).grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.soutien_widgets: list[tk.Widget] = []
        for r, (label, var) in enumerate((("Roster", self.roster_path), ("Balances", self.bal_path)), start=3):
            lab = ttk.Label(s1, text=label)
            lab.grid(row=r, column=0, sticky="w", padx=(24, 8), pady=2)
            ent = ttk.Entry(s1, textvariable=var)
            ent.grid(row=r, column=1, columnspan=2, sticky="ew", pady=2)
            btn = ttk.Button(s1, text="Browse...", command=lambda v=var: self._browse(v))
            btn.grid(row=r, column=3, padx=6)
            self.soutien_widgets += [ent, btn]   # labels stay enabled (a disabled label looks like a chip)
        self.b_download = ttk.Button(s1, text="Download", command=self.download_soutien)
        self.b_download.grid(row=5, column=1, sticky="w", pady=(2, 0))
        self.soutien_widgets.append(self.b_download)
        ttk.Checkbutton(s1, text="Final transfer",
                        variable=self.final).grid(row=6, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.b_calc = ttk.Button(s1, text="Calculate", style="Accent.TButton", command=self.calculate)
        self.b_calc.grid(row=7, column=0, columnspan=2, sticky="w", pady=(8, 0))
        self._mode_changed()

        # -- 2. review ----------------------------------------------------------------------
        s2 = section(self, "Review")
        s2.pack(fill="both", expand=True, pady=(10, 0))
        self.table = DataTable(s2, [
            ("name", "Missionary", 190), ("type", "Type", 70), ("status", "Status", 75),
            ("balance", "Balance", 85, "e"), ("amount", "Amount", 105, "e"),
            ("category", "Category", 85), ("result", "Result", 105), ("note", "Note", 380),
        ], checkable=True, height=10, editable=("amount",), on_edit=self._on_edit,
            on_check_change=self._update_totals, money_cols=("balance", "amount"))
        self.table.pack(fill="both", expand=True)
        foot = ttk.Frame(s2)
        foot.pack(fill="x", pady=(6, 0))
        self.totals = StatusLabel(foot)
        self.totals.pack(side="left")
        self.b_csv = ttk.Button(foot, text="Export...", command=self.save_csv)
        self.b_csv.pack(side="right")

        # -- 3. pay ---------------------------------------------------------------------------
        s3 = section(self, "Pay")
        s3.pack(fill="x", pady=(10, 0))
        self.b_preset = ttk.Button(s3, text="Preset", command=self.create_preset)
        self.b_preset.pack(side="left")
        self.b_submit = ttk.Button(s3, text="Submit", style="Accent.TButton", command=lambda: self.submit(False))
        self.b_submit.pack(side="left", padx=8)
        self.b_retry = ttk.Button(s3, text="Retry", command=lambda: self.submit(True))
        self.b_retry.pack(side="left")
        ttk.Label(s3, text="Browsers").pack(side="left", padx=(20, 4))
        ttk.Spinbox(s3, from_=1, to=6, width=3, textvariable=self.workers).pack(side="left")

    # -- small helpers ----------------------------------------------------------------------------
    def _browse(self, var: tk.StringVar) -> None:
        path = filedialog.askopenfilename(filetypes=XLSX_TYPES)
        if path:
            var.set(path)

    def _mode_changed(self) -> None:
        soutien = self.mode.get() == "soutien"
        for w in self.soutien_widgets:
            try:
                w.configure(state="normal" if soutien else "disabled")
            except tk.TclError:
                pass

    def _all_buttons(self):
        return [self.b_calc, self.b_download, self.b_preset, self.b_submit, self.b_retry, self.b_csv]

    def _on_edit(self, iid: str, key: str, text: str):
        """Cell edit: digits (optionally negative) -> int; anything else keeps the old amount."""
        t = text.strip().replace(",", "").replace(" ", "")
        digits = t.lstrip("-")
        if digits.isdigit():
            return -int(digits) if t.startswith("-") else int(digits)
        return self.table.row_data(iid)["amount"]

    def _update_totals(self) -> None:
        # rows whose amount is not above zero can never be paid - untick them
        for iid in self.table.checked_iids():
            if int(self.table.row_data(iid)["amount"]) <= 0:
                self.table.set_checked(iid, False)
        n, total = sacred.totals(self.table.checked_rows())
        self.totals.show(f"{n} of {len(self.table)} ticked   Total {fmt_amount(total)}", "info")

    def _load_items(self, items: list[dict], final: bool, soutien: bool) -> None:
        self.table.clear()
        for it in items:
            it["_iid"] = self.table.add_row(it, checked=sacred.default_checked(it, final, soutien),
                                            tags=("muted",) if it["amount"] <= 0 else ())
        self._update_totals()

    # -- calculate -----------------------------------------------------------------------------------
    def calculate(self) -> None:
        final, soutien = self.final.get(), self.mode.get() == "soutien"
        if self.table.all_rows() and any(r.get("result") for r in self.table.all_rows()):
            if not self.confirm("Replace the current results?"):
                return
        if soutien:
            roster, bal = self.roster_path.get().strip(), self.bal_path.get().strip()
            if not roster or not bal:
                self.error("Choose the roster and balances files.")
                return
            amounts = sacred.cfg_amounts(self.cfg)

            def task(ctx):
                ctx.log("Calculating from the files...")
                items = sacred.soutien_from_files(roster, bal, final=final, base=amounts["base"],
                                                  sister=amounts["sister"])
                ctx.ok(f"{len(items)} missionaries calculated.")
                return items
        else:
            refresh = self.refresh_first.get()
            store = self.store

            def task(ctx):
                return sacred.calculate_from_db(ctx, self.cfg, final, refresh, store=store)

        self.run(task, name="Calculate allotments", buttons=self._all_buttons(),
                 on_success=lambda items: self._load_items(items, final, soutien))

    def download_soutien(self) -> None:
        def done(paths):
            self.roster_path.set(str(paths[0]))
            self.bal_path.set(str(paths[1]))

        self.run(sacred.soutien_download, self.cfg, name="Download", buttons=self._all_buttons(),
                 on_success=done)

    # -- pay -----------------------------------------------------------------------------------------------
    def create_preset(self) -> None:
        if not self.confirm("Create the preset payments in IMOS?"):
            return
        self.run(sacred.create_preset_payments, self.cfg, name="Preset", buttons=self._all_buttons())

    def _on_result(self, item: dict, ok) -> None:
        iid = item.get("_iid")
        if not iid:
            return
        text = SUBMITTED if ok else (FAILED if ok is False else SKIPPED)
        try:
            self.table.update_row(iid, result=text)
            self.table.tag_row(iid, "good" if ok else "bad")
        except tk.TclError:
            pass

    def submit(self, retry: bool) -> None:
        rows = self.table.all_rows()
        if retry:
            pending = [r for r in rows if r.get("result") in (FAILED, SKIPPED)]
            for r in rows:
                self.table.set_checked(r["_iid"], r in pending)
            if not pending:
                self.info("No failed payments.")
                return
            chosen = pending
        else:
            chosen = self.table.checked_rows()
            done_already = [r for r in chosen if r.get("result") == SUBMITTED]
            chosen = [r for r in chosen if r.get("result") != SUBMITTED]
            if done_already:
                self.warn(f"{len(done_already)} already submitted. Skipping them.")
        chosen = [r for r in chosen if int(r["amount"]) > 0]
        if not chosen:
            self.error("Nothing to pay.")
            return
        n, total = sacred.totals(chosen)
        if not self.confirm(f"Submit {n} payment(s), total {fmt_amount(total)}?\n\nThe preset payments must exist in IMOS."):
            return
        try:
            workers = max(1, min(6, int(self.workers.get())))
        except (tk.TclError, ValueError):
            workers = 2
        for r in chosen:
            self.table.update_row(r["_iid"], result="")
            self.table.tag_row(r["_iid"])

        def done(res):
            msg = f"Submitted {res['done']}. Failed {res['failed']}. Skipped {res['skipped']}."
            self.log(msg, "ok" if not (res["failed"] or res["skipped"]) else "warn")
            self._update_totals()
            if res["failed"] or res["skipped"]:
                self.info(msg + "\n\nClick Retry.")

        self.run(sacred.submit_payments, self.cfg, chosen, self._post_result, workers,
                 store=self.store, final=bool(self.final.get()),
                 name="Submit allotments", buttons=self._all_buttons(), on_success=done)

    def _post_result(self, item: dict, ok) -> None:
        # called from worker threads -> hop to the GUI thread without blocking the worker
        self.app.bridge.post(self._on_result, item, ok)

    # -- export ----------------------------------------------------------------------------------------------
    def save_csv(self) -> None:
        rows = self.table.all_rows()
        if not rows:
            self.error("Calculate first.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", initialfile="sacred_fund_distribution.csv",
                                            filetypes=[("CSV", "*.csv")])
        if path:
            n = sacred.write_csv(path, rows)
            self.log(f"Saved {n} rows to {path}", "ok")
