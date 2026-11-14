"""Zone Fund Refills: read every zone's travel fund balance, pay the refills in IMOS, update the sheets."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ...core.office import fmt_amount
from ...tasks import zone_refills as zr
from ..base import BaseTab
from ..widgets import DataTable, StatusLabel, section


class Tab(BaseTab):
    title = "Refills"

    def build(self) -> None:
        self.header()
        self.clear_rows = tk.BooleanVar(value=False)

        s1 = section(self, "Steps")
        s1.pack(fill="x")
        row = ttk.Frame(s1)
        row.pack(fill="x")
        self.b_scan = ttk.Button(row, text="Scan", style="Accent.TButton", command=self.scan)
        self.b_scan.pack(side="left")
        self.b_fill = ttk.Button(row, text="Fill", command=self.fill)
        self.b_fill.pack(side="left", padx=8)
        self.b_sheets = ttk.Button(row, text="Update", command=self.update_sheets)
        self.b_sheets.pack(side="left")
        ttk.Checkbutton(row, text="Clear rows", variable=self.clear_rows).pack(side="left", padx=(16, 0))

        s2 = section(self, "Zones")
        s2.pack(fill="both", expand=True, pady=(10, 0))
        self.table = DataTable(s2, [
            ("zone", "Zone", 120), ("senior_comp", "Companion", 240), ("travel", "Travel", 100, "e"),
            ("health", "Health", 100, "e"), ("refill", "Refill", 100, "e"),
            ("new_balance", "New balance", 120, "e"), ("status", "Status", 220),
        ], checkable=True, height=12, editable=("refill",), on_edit=self._on_edit,
            on_check_change=self._update_totals, money_cols=("travel", "health", "refill", "new_balance"))
        self.table.pack(fill="both", expand=True)
        self.totals = StatusLabel(s2)
        self.totals.pack(anchor="w", pady=(6, 0))

    # -- helpers ---------------------------------------------------------------------------
    def _buttons(self):
        return [self.b_scan, self.b_fill, self.b_sheets]

    def _on_edit(self, iid: str, key: str, text: str):
        row = self.table.row_data(iid)
        digits = text.strip().replace(",", "").replace(" ", "")
        if not digits.isdigit():
            return row["refill"]
        refill = int(digits)
        pct = zr.refill_params(self.cfg)["buffer_pct"]
        row["new_balance"] = zr.balance_after(row["travel"], refill, pct) if refill else None
        self.table.update_row(iid, new_balance=row["new_balance"])
        return refill

    def _update_totals(self) -> None:
        for iid in self.table.checked_iids():
            if not self.table.row_data(iid).get("refill"):
                self.table.set_checked(iid, False)
        rows = self.table.checked_rows()
        total = sum(int(r["refill"]) for r in rows if r.get("refill"))
        self.totals.show(f"{len(rows)} of {len(self.table)} ticked   Total {fmt_amount(total)}")

    def _set_status(self, zone: dict, text: str) -> None:
        iid = zone.get("_iid")
        if not iid:
            return
        try:
            self.table.update_row(iid, status=text)
            bad = text.startswith(("Failed", "Error"))
            self.table.tag_row(iid, "bad" if bad else ("good" if text.startswith(("Submitted", "Updated")) else ""))
        except tk.TclError:
            pass

    def _ticked(self) -> list[dict]:
        return [z for z in self.table.checked_rows() if z.get("refill")]

    # -- steps -----------------------------------------------------------------------------------
    def scan(self) -> None:
        def done(zones):
            self.table.clear()
            for z in zones:
                z["_iid"] = self.table.add_row(z, checked=bool(z.get("refill")))
            self._update_totals()

        self.run(zr.scan_zones, self.cfg, store=self.store, name="Scan zones", buttons=self._buttons(),
                 on_success=done)

    def fill(self) -> None:
        zones = self._ticked()
        if not zones:
            self.error("Tick zones with a refill first.")
            return
        total = sum(int(z["refill"]) for z in zones)
        if not self.confirm(f"Fill {len(zones)} payment(s) in IMOS, total {fmt_amount(total)}?"):
            return
        self.run(zr.fill_payments, self.cfg, zones, self._post_status, store=self.store, name="Fill zone payments",
                 buttons=self._buttons())

    def update_sheets(self) -> None:
        zones = [z for z in self._ticked() if z.get("new_balance") is not None]
        if not zones:
            self.error("Tick zones first.")
            return
        names = ", ".join(z["zone"] for z in zones)
        clear = self.clear_rows.get()
        if not self.confirm(
                f"Update the sheet balance of {names}?\n\nOnly if each payment exists in IMOS."
                + ("\n\nExpense rows will be cleared." if clear else "")):
            return
        self.run(zr.update_sheets, self.cfg, zones, clear, self._post_status, store=self.store,
                 name="Update zone sheets",
                 buttons=self._buttons(), on_success=lambda n: self.info(f"{n} sheet(s) updated."))

    def _post_status(self, zone: dict, text: str) -> None:
        self.app.bridge.post(self._set_status, zone, text)
