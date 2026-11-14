"""Transfer Instance: refresh the missionary roster and balances from IMOS / CARD into the missionary list."""
from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, ttk

from ...tasks import transfer
from ..base import BaseTab
from ..widgets import DataTable, StatusLabel, button_row, section

XLSX_TYPES = [("Excel / CSV", "*.xlsx *.xlsm *.csv"), ("All files", "*.*")]


class Tab(BaseTab):
    title = "Roster"

    def build(self) -> None:
        self.header()
        self._loaded_once = False

        # -- update from IMOS -------------------------------------------------------
        box = section(self, "IMOS")
        box.pack(fill="x")
        row, (self.b_all, self.b_roster, self.b_bal) = button_row(box, [
            ("Update", lambda: self.update(True, True)),
            ("Roster", lambda: self.update(True, False)),
            ("Balances", lambda: self.update(False, True)),
        ])
        row.pack(anchor="w")

        # -- import files ------------------------------------------------------------
        imp = section(self, "Files")
        imp.pack(fill="x", pady=(10, 0))
        imp.columnconfigure(1, weight=1)
        self.roster_path, self.bal_path = tk.StringVar(), tk.StringVar()
        for r, (label, var) in enumerate((("Roster", self.roster_path), ("Balances", self.bal_path))):
            ttk.Label(imp, text=label).grid(row=r, column=0, sticky="w", padx=(0, 8), pady=3)
            ttk.Entry(imp, textvariable=var).grid(row=r, column=1, sticky="ew", pady=3)
            ttk.Button(imp, text="Browse...", command=lambda v=var: self._browse(v)).grid(row=r, column=2, padx=6)
        self.b_import = ttk.Button(imp, text="Import", command=self.import_files)
        self.b_import.grid(row=2, column=1, sticky="w", pady=(6, 0))

        # -- current data -------------------------------------------------------------
        cur = section(self, "Missionaries")
        cur.pack(fill="both", expand=True, pady=(10, 0))
        top = ttk.Frame(cur)
        top.pack(fill="x")
        self.b_refresh = ttk.Button(top, text="Refresh", command=self.refresh)
        self.b_refresh.pack(side="left")
        self.stamp = StatusLabel(top)
        self.stamp.pack(side="left", padx=12)
        self.counts = ttk.Label(cur, text="", wraplength=1000, justify="left")
        self.counts.pack(anchor="w", pady=(8, 4))
        self.table = DataTable(cur, [
            ("name", "Missionary", 200), ("type", "Type", 70), ("status", "Status", 80), ("zone", "Zone", 120),
            ("position", "Position", 160), ("balance", "Balance", 90, "e"), ("release", "Release", 100),
        ], checkable=False, height=9, money_cols=("balance",))
        self.table.pack(fill="both", expand=True)
        self._show_stamp()

    # -- helpers --------------------------------------------------------------------------
    def _browse(self, var: tk.StringVar) -> None:
        path = filedialog.askopenfilename(filetypes=XLSX_TYPES)
        if path:
            var.set(path)

    def _show_stamp(self) -> None:
        st = transfer.load_state()
        self.stamp.show(f"Roster {st.get('roster', 'never')}    Balances {st.get('balances', 'never')}")

    def on_show(self) -> None:
        self._show_stamp()
        if not self._loaded_once:
            self._loaded_once = True
            self.refresh(quiet=True)

    # -- actions ---------------------------------------------------------------------------
    def _buttons(self):
        return [self.b_all, self.b_roster, self.b_bal, self.b_import, self.b_refresh]

    def update(self, roster: bool, balances: bool) -> None:
        what = "roster and balances" if roster and balances else ("roster" if roster else "balances")
        if not self.confirm(f"Download the {what} from IMOS?"):
            return

        def done(res):
            self._show_stamp()
            self.refresh(quiet=True)
            self.info(f"Roster: {res['roster']}\nBalances: {res['balances']}"
                      + (f"\nUnmatched: {res['unmatched']}" if res['unmatched'] else ""))

        self.run(transfer.update_transfer_instance, self.cfg, roster, balances, store=self.store,
                 name="Update roster", buttons=self._buttons(), on_success=done)

    def import_files(self) -> None:
        r, b = self.roster_path.get().strip(), self.bal_path.get().strip()
        if not r and not b:
            self.error("Choose a file.")
            return

        def done(res):
            self._show_stamp()
            self.refresh(quiet=True)
            self.info(f"Roster: {res['roster']}\nBalances: {res['balances']}")

        self.run(transfer.import_files, self.cfg, r or None, b or None, store=self.store,
                 name="Import roster", buttons=self._buttons(), on_success=done)

    def refresh(self, quiet: bool = False) -> None:
        def done(data):
            parts = [f"{r['k'] or '(blank)'}: {r['n']}" for r in data["status"]]
            self.counts.configure(text=f"{data['total']} missionaries   " + "   ".join(parts))
            rows = []
            for r in data["rows"]:
                rel = r.get("release_date") or ""
                if len(rel) == 10 and rel[4] == "-":
                    rel = f"{rel[8:10]}/{rel[5:7]}/{rel[0:4]}"
                rows.append({
                    "name": r.get("full_name") or f"{r.get('last_name') or ''}, {r.get('first_name') or ''}",
                    "type": r.get("type"), "status": r.get("status"), "zone": r.get("zone"),
                    "position": r.get("position"), "balance": r.get("balance"), "release": rel,
                })
            self.table.set_rows(rows, checked=False)

        def failed(e):
            if not quiet:
                return
            self.counts.configure(text=str(e))

        self.run(transfer.load_summary, self.cfg, store=self.store, name="Load roster", quiet_start=True,
                 buttons=[self.b_refresh], on_success=done, on_error=failed, show_errors=not quiet)
