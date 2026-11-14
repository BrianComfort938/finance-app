"""Home: quick start, setup check and storage status."""
from __future__ import annotations

import importlib.util
from tkinter import ttk

from ...core import accounts
from .. import theme
from ..base import BaseTab

# The descriptions here are the only help text in the app (decided with the user).
SHORTCUTS = [
    ("Review", "tab:wf_review", "Approve transactions sent from the phone portal"),
    ("Request", "tab:wf_request", "Record a cash, Wave or Orange payment"),
    ("Processor", "tab:payments", "Pay by check or e-transfer, or rent a new apartment"),
    ("Bills", "tab:utilities", "Check power and water bills, then print PRFs and checks"),
    ("Allotments", "tab:sacred_funds", "Calculate and pay the monthly missionary funds"),
    ("Data Editor", "tab:data_editor", "See and correct any record"),
    ("Reports", "tab:reports", "Totals by account, month, period and balance"),
]

PACKAGES = [("sqlalchemy", "sqlalchemy"), ("openpyxl", "openpyxl"), ("xlwings", "xlwings"),
            ("num2words", "num2words"), ("selenium", "selenium"), ("playwright", "playwright"),
            ("pymongo", "pymongo"), ("boto3", "boto3"), ("googleapiclient", "google-api-python-client"),
            ("PIL", "pillow"), ("fitz", "PyMuPDF"), ("pandas", "pandas"), ("keyring", "keyring")]


class Tab(BaseTab):
    title = "Home"

    def build(self) -> None:
        self.header()
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)

        left = ttk.LabelFrame(body, text="Quick start", padding=12)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        for title, target, desc in SHORTCUTS:
            row = ttk.Frame(left)
            row.pack(fill="x", pady=3)
            ttk.Button(row, text=title, width=14, command=lambda t=target: self.app.open(t)).pack(side="left")
            ttk.Label(row, text=desc, style="Muted.TLabel").pack(side="left", padx=10)

        right = ttk.LabelFrame(body, text="Setup", padding=12)
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 0))
        self.check_frame = ttk.Frame(right)
        self.check_frame.pack(fill="x")
        ttk.Button(right, text="Refresh", command=self.refresh).pack(anchor="w", pady=(10, 0))

        store_box = ttk.LabelFrame(self, text="Storage", padding=12)
        store_box.pack(fill="x", pady=(12, 0))
        self.store_frame = ttk.Frame(store_box)
        self.store_frame.pack(fill="x")
        theme.on_change(self._safe_refresh)
        self.refresh()

    def on_show(self) -> None:
        self.refresh()

    def _safe_refresh(self) -> None:
        try:
            self.refresh()
        except Exception:  # noqa: BLE001 - widget gone
            pass

    def _line(self, parent, label: str, value: str, target: str | None = None) -> None:
        r = ttk.Frame(parent)
        r.pack(fill="x", pady=1)
        ttk.Label(r, text=f"{label}: {value}").pack(side="left")
        if target:
            ttk.Button(r, text="Fix", width=5, command=lambda: self.app.open(target)).pack(side="right")

    def _check(self, label: str, ok: bool, target: str) -> None:
        self._line(self.check_frame, label, "set" if ok else "missing", None if ok else target)

    def refresh(self) -> None:
        for w in self.check_frame.winfo_children():
            w.destroy()
        cfg = self.cfg
        self._check("Mission", bool(cfg.get("mission.name")), "settings:mission")
        self._check("Mission president", bool(cfg.get("mission.president")), "settings:mission")
        self._check("Finance secretary", bool(cfg.get("mission.finance_secretary")), "settings:mission")
        self._check("Bank account", bool(cfg.get("finance.mission_bank_account")), "settings:mission")
        n_accounts = len(accounts.ACCOUNTS)
        self._line(self.check_frame, "Accounts", str(n_accounts), None if n_accounts else "settings:accounts")
        self._check("Login", bool(cfg.get("imos.username")) and bool(cfg.get("imos.password")), "settings:logins")
        if cfg.get("cloud.use_mongodb"):
            self._check("Portal", bool(cfg.get("cloud.mongodb_uri")), "settings:cloud")
        else:
            self._line(self.check_frame, "Portal", "off")
        self._line(self.check_frame, "Printing", str(cfg.get("printing.mode") or ""))
        missing = [name for mod, name in PACKAGES if importlib.util.find_spec(mod) is None]
        self._line(self.check_frame, "Packages", "installed" if not missing else "missing " + ", ".join(missing))

        for w in self.store_frame.winfo_children():
            w.destroy()
        try:
            status = self.store.status()
        except Exception as e:  # noqa: BLE001
            self._line(self.store_frame, "Storage", str(e))
            return
        for s in status:
            value = s["role"]
            if s["pending"]:
                value += f", {s['pending']} waiting"
            if s["error"]:
                value += f", {s['error']}"
            self._line(self.store_frame, s["label"], value, "settings:storage" if s["error"] else None)
