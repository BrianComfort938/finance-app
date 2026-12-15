"""Settings hub: mission, user-defined lists, storage, cloud, logins, printing, amounts, legacy MySQL."""
from __future__ import annotations

import importlib
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from ...core.db import Database
from ..base import BaseTab
from ..table_editor import TableEditor
from ..widgets import DataTable, StatusLabel, section

PAGES: list[tuple[str, str]] = [
    ("mission", "Mission"), ("accounts", "Accounts"), ("apartments", "Apartments"), ("zones", "Zones"),
    ("wave_accounts", "Wave accounts"), ("vendors", "Vendors"), ("storage", "Storage"),
    ("cloud", "Cloud"), ("logins", "Logins"), ("printing", "Printing"),
    ("amounts", "Amounts"), ("legacy", "Legacy"),
]

# page -> table shown with a TableEditor
TABLE_PAGES = {"accounts": "accounts", "apartments": "apartments", "zones": "zones",
               "wave_accounts": "wave_accounts", "vendors": "vendors"}

# page -> [(section title, [(dotted key, label, kind)])]
#   kind: str | int | secret | path | dir | bool | choice:a,b,c
FORMS: dict[str, list[tuple[str, list[tuple[str, str, str]]]]] = {
    "mission": [
        ("Mission", [
            ("mission.name", "Name", "str"),
            ("mission.cloud_key", "Cloud key", "choice:east,south,north"),
            ("mission.president", "Mission president", "str"),
            ("mission.finance_secretary", "Finance secretary", "str"),
        ]),
        ("Ledger", [
            ("finance.ledger_prefix", "GLBU", "str"),
            ("finance.unit_code", "Unit", "str"),
            ("finance.mission_bank_account", "Bank account", "str"),
            ("mission.bank_city", "City", "str"),
        ]),
        ("Format", [
            ("mission.currency", "Currency", "str"),
            ("mission.words_language", "Words", "choice:fr,en,es,pt"),
            ("mission.date_format", "Dates", "choice:dd/mm/yyyy,yyyy-mm-dd"),
        ]),
    ],
    "cloud": [
        ("Portal", [
            ("cloud.use_mongodb", "Enabled", "bool"),
            ("cloud.mongodb_uri", "URI", "secret"),
            ("cloud.mongodb_db", "Database", "str"),
            ("cloud.portal_api", "API", "str"),
            ("cloud.balance_mode", "Balance", "choice:recorded,all"),
            ("cloud.fund_start_default", "Start", "int"),
            ("cloud.csv_batch_size", "Batch", "int"),
        ]),
        ("AWS", [
            ("cloud.use_aws", "Enabled", "bool"),
            ("aws.region", "Region", "str"),
            ("aws.table", "Table", "str"),
            ("aws.bucket", "Bucket", "str"),
        ]),
        ("Google", [
            ("google.credentials_file", "Credentials", "path"),
            ("google.token_file", "Token", "path"),
            ("google.apps_script_id", "Script", "str"),
            ("google.drive_receipts_folder", "Folder", "str"),
        ]),
    ],
    "logins": [
        ("Church", [
            ("imos.username", "Username", "str"),
            ("imos.password", "Password", "secret"),
        ]),
        ("Wave", [
            ("wave.phone", "Phone", "str"),
            ("wave.pin", "PIN", "secret"),
        ]),
    ],
    "printing": [
        ("Printing", [
            ("printing.mode", "Mode", "choice:print,open,save"),
        ]),
        ("Checks", [
            ("printing.check_printer", "Printer", "printer"),
            ("printing.check_tray", "Tray", "tray"),
            ("printing.check_width", "Width", "mm"),
            ("printing.check_height", "Height", "mm"),
            ("printing.check_paper", "Paper", "paper"),
            ("printing.check_left", "Left", "offset"),
            ("printing.check_top", "Top", "offset"),
            ("printing.check_flip", "Flip", "bool"),
            ("printing.check_pause", "Prompt", "bool"),
        ]),
        ("Browser", [
            ("browser.profile_dir", "Profile", "dir"),
            ("urls.transfer_roster", "Roster", "str"),
            ("urls.soutien_roster", "Soutien", "str"),
        ]),
    ],
    "amounts": [
        ("Working fund", [
            ("working_fund.period", "Period", "str"),
            ("working_fund.float", "Float", "int"),
            ("working_fund.bank_balance", "Balance", "int"),
            ("working_fund.phone_prefix", "Prefix", "str"),
            ("working_fund.account_line", "Account line", "str"),
        ]),
        ("Allotments", [
            ("sacred_fund.base_allotment", "Standard", "int"),
            ("sacred_fund.sister_allotment", "Sisters", "int"),
            ("sacred_fund.departing_allotment", "Departing", "int"),
            ("sacred_fund.departing_weeks", "Weeks", "int"),
            ("sacred_fund.workers", "Browsers", "int"),
        ]),
        ("Refills", [
            ("zone_refill.travel_target", "Target", "int"),
            ("zone_refill.trigger_below", "Trigger", "int"),
            ("zone_refill.round_to", "Rounding", "int"),
            ("zone_refill.buffer_pct", "Buffer", "int"),
        ]),
        ("Bills", [
            ("finance.optimizer_target", "Target", "int"),
            ("finance.check_back_note", "Check back", "str"),
            ("finance.utility_prf_dept", "Department", "str"),
            ("finance.utility_prf_account", "Account", "str"),
        ]),
        ("Backups", [
            ("backup.enabled", "Enabled", "bool"),
            ("backup.keep", "Keep", "int"),
            ("backup.folder", "Folder", "dir"),
        ]),
    ],
    "legacy": [
        ("MySQL", [
            ("db.host", "Host", "str"),
            ("db.port", "Port", "int"),
            ("db.user", "User", "str"),
            ("db.password", "Password", "secret"),
            ("databases.mission", "Missionaries", "str"),
            ("databases.working_fund", "Working fund", "str"),
            ("databases.checks", "Checks", "str"),
            ("databases.utilities", "Utilities", "str"),
            ("working_fund.table", "Table", "str"),
        ]),
    ],
}


class FormPage(ttk.Frame):
    """Labelled fields bound to settings keys, with a Save button."""

    def __init__(self, parent, tab: "Tab", page: str):
        super().__init__(parent)
        self.tab, self.cfg, self.page = tab, tab.cfg, page
        self.vars: dict[str, tk.Variable] = {}
        self.kinds: dict[str, str] = {}
        self.labels: dict[str, str] = {}
        for title, fields in FORMS[page]:
            box = section(self, title)
            box.pack(fill="x", pady=(0, 10))
            box.columnconfigure(1, weight=1)
            for r, (key, label, kind) in enumerate(fields):
                self.kinds[key] = kind
                self.labels[key] = label
                ttk.Label(box, text=label).grid(row=r, column=0, sticky="w", padx=(0, 12), pady=3)
                if kind == "bool":
                    var: tk.Variable = tk.BooleanVar()
                    ttk.Checkbutton(box, variable=var).grid(row=r, column=1, sticky="w")
                elif kind.startswith("choice:"):
                    var = tk.StringVar()
                    ttk.Combobox(box, textvariable=var, values=kind[7:].split(","), state="readonly",
                                 width=22).grid(row=r, column=1, sticky="w")
                elif kind in ("printer", "paper", "tray"):
                    var = tk.StringVar()
                    box_w = ttk.Combobox(box, textvariable=var, width=40)
                    box_w.configure(postcommand=lambda b=box_w, k=kind: b.configure(values=self._list_for(k)))
                    box_w.grid(row=r, column=1, sticky="w")
                else:
                    var = tk.StringVar()
                    ttk.Entry(box, textvariable=var, width=56, show="*" if kind == "secret" else "").grid(
                        row=r, column=1, sticky="ew")
                    if kind in ("path", "dir"):
                        ttk.Button(box, text="Browse...",
                                   command=lambda v=var, d=(kind == "dir"): self._browse(v, d)).grid(
                            row=r, column=2, padx=6)
                self.vars[key] = var
        self.extra = ttk.Frame(self)
        self.extra.pack(fill="x")
        bottom = ttk.Frame(self)
        bottom.pack(fill="x", pady=(6, 0))
        self.save_btn = ttk.Button(bottom, text="Save", style="Accent.TButton", command=self.save)
        self.save_btn.pack(side="left")
        self.status = StatusLabel(bottom)
        self.status.pack(side="left", padx=12)
        self.load()

    def _list_for(self, kind: str) -> list[str]:
        from ...core import printing
        if kind == "printer":
            return [""] + printing.list_printers()
        printer = self.vars.get("printing.check_printer")
        name = printer.get().strip() if printer else ""
        found = printing.paper_trays(name) if kind == "tray" else printing.paper_sizes(name)
        return [""] + [label for _code, label in found]

    def _browse(self, var: tk.Variable, directory: bool) -> None:
        path = filedialog.askdirectory(parent=self) if directory else filedialog.askopenfilename(parent=self)
        if path:
            var.set(path)

    def load(self) -> None:
        for key, var in self.vars.items():
            val = self.cfg.get(key)
            if self.kinds[key] == "bool":
                var.set(bool(val))
            else:
                var.set("" if val is None else str(val))

    def collect(self) -> dict:
        """Values from the form, validated. Raises ValueError."""
        out: dict[str, object] = {}
        for key, var in self.vars.items():
            kind = self.kinds[key]
            if kind == "bool":
                out[key] = bool(var.get())
                continue
            text = str(var.get()).strip()
            if kind == "int":
                try:
                    out[key] = int(text.replace(",", "").replace(" ", "")) if text else 0
                except ValueError:
                    raise ValueError(f"{self.labels[key]}: whole number required") from None
            elif kind in ("mm", "offset"):
                try:
                    if text and float(text.replace(",", ".")) < 0 and kind == "mm":
                        raise ValueError
                except ValueError:
                    raise ValueError(f"{self.labels[key]}: number of millimetres required") from None
                out[key] = text.replace(",", ".")
            else:
                out[key] = text
        return out

    def save(self) -> bool:
        try:
            values = self.collect()
            values.update(self.extra_values())
        except ValueError as e:
            messagebox.showerror("Not saved", str(e), parent=self)
            return False
        for key, value in values.items():
            self.cfg.set(key, value)
        try:
            self.cfg.save()
        except OSError as e:
            messagebox.showerror("Not saved", str(e), parent=self)
            return False
        self.tab.app.refresh_banner()
        self.status.show(f"Saved {dict(PAGES)[self.page]}", "ok")
        return True

    def extra_values(self) -> dict:
        return {}


class MissionPage(FormPage):
    """Mission form + the food-order conference list."""

    def __init__(self, parent, tab: "Tab", page: str = "mission"):
        super().__init__(parent, tab, "mission")
        box = section(self.extra, "Conferences")
        box.pack(fill="x", pady=(0, 10))
        self.conf = DataTable(box, [("name", "Location", 220), ("date", "Date", 100)], height=5,
                              editable=("name", "date"), selectmode="browse")
        self.conf.pack(fill="x", pady=(0, 4))
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Button(row, text="Add", command=self._add_conf).pack(side="left")
        ttk.Button(row, text="Remove", command=self.conf.delete_selected).pack(side="left", padx=6)
        self._load_conf()

    def _load_conf(self) -> None:
        self.conf.clear()
        for c in self.cfg.get("mission.conferences") or []:
            if isinstance(c, dict):
                self.conf.add_row({"name": c.get("name", ""), "date": c.get("date", "")})

    def _add_conf(self) -> None:
        iid = self.conf.add_row({"name": "", "date": ""})
        self.conf.tree.selection_set(iid)
        self.conf.edit_cell(iid, "name")

    def load(self) -> None:
        super().load()
        if hasattr(self, "conf"):
            self._load_conf()

    def extra_values(self) -> dict:
        confs = [{"name": str(r.get("name") or "").strip(), "date": str(r.get("date") or "").strip()}
                 for r in self.conf.all_rows() if str(r.get("name") or "").strip()]
        return {"mission.conferences": confs}


class PrintingPage(FormPage):
    def __init__(self, parent, tab: "Tab", page: str = "printing"):
        super().__init__(parent, tab, "printing")
        self.test_btn = ttk.Button(self.extra, text="Test", command=self.test)
        self.test_btn.pack(anchor="w", pady=(0, 8))

    def test(self) -> None:
        """Save, then print a sample check to line the paper up."""
        if not self.save():
            return
        from ...tasks import payments
        cfg = self.cfg
        self.tab.run(lambda ctx: payments.print_test_check(ctx, cfg), name="Test check", buttons=[self.test_btn])


class LegacyPage(FormPage):
    def __init__(self, parent, tab: "Tab", page: str = "legacy"):
        super().__init__(parent, tab, "legacy")
        self.test_btn = ttk.Button(self.extra, text="Test", command=self.test)
        self.test_btn.pack(anchor="w", pady=(0, 8))

    def test(self) -> None:
        if not self.save():
            return
        cfg = self.cfg

        def task(ctx):
            out = []
            for which in ("mission", "working_fund", "checks", "utilities"):
                db = Database(cfg, which)
                try:
                    v = db.ping()
                    ctx.ok(f"{db.schema}: connected (MySQL {v})")
                    out.append((db.schema, True))
                except Exception as e:  # noqa: BLE001
                    ctx.error(f"{db.schema}: {e}")
                    out.append((db.schema, False))
            return out

        self.tab.run(task, name="Test", buttons=[self.test_btn], show_errors=False)


class Tab(BaseTab):
    title = "Settings"

    def build(self) -> None:
        self.header()
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        self.nav = ttk.Treeview(body, show="tree", selectmode="browse", height=len(PAGES))
        self.nav.column("#0", width=160)
        self.nav.grid(row=0, column=0, sticky="nw", padx=(0, 14))
        for key, label in PAGES:
            self.nav.insert("", "end", iid=key, text=label)
        self.nav.bind("<<TreeviewSelect>>", self._nav_selected)
        self.content = ttk.Frame(body)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.columnconfigure(0, weight=1)
        self.content.rowconfigure(0, weight=1)
        self.pages: dict[str, tk.Widget] = {}
        self.forms: dict[str, FormPage] = {}
        self.editors: dict[str, TableEditor] = {}
        self.current: str | None = None
        self.select_page("mission")

    def _nav_selected(self, _e=None) -> None:
        sel = self.nav.selection()
        if sel and sel[0] != self.current:
            self.select_page(sel[0])

    def select_page(self, name: str) -> None:
        if name not in dict(PAGES):
            return
        if self.nav.selection() != (name,):
            self.nav.selection_set(name)
        if self.current and self.current in self.pages:
            self.pages[self.current].grid_remove()
        if name not in self.pages:
            self.pages[name] = self._build_page(name)
        elif name in self.editors:
            self.editors[name].refresh()     # every list is re-read when its page is opened
        self.pages[name].grid(row=0, column=0, sticky="nsew")
        self.current = name
        form = self.forms.get(name)
        if form is not None:
            form.load()
            form.status.show("")

    def _build_page(self, name: str) -> tk.Widget:
        host = ttk.Frame(self.content)
        ttk.Label(host, text=dict(PAGES)[name], font=("Segoe UI", 13, "bold")).pack(anchor="w", pady=(0, 6))
        if name in TABLE_PAGES:
            extra = (("imos", "Get from IMOS", self.vendors_from_imos),) if TABLE_PAGES[name] == "vendors" else ()
            ed = TableEditor(host, self.app, TABLE_PAGES[name], height=16,
                             edit_accounts=(TABLE_PAGES[name] == "accounts"), extra_actions=extra)
            ed.pack(fill="both", expand=True)
            self.editors[name] = ed
            return host
        if name == "storage":
            return self._storage_page(host)
        cls = {"mission": MissionPage, "legacy": LegacyPage, "printing": PrintingPage}.get(name)
        form = cls(host, self) if cls else FormPage(host, self, name)
        form.pack(fill="both", expand=True)
        self.forms[name] = form
        return host

    def vendors_from_imos(self) -> None:
        """Read the IMOS vendor list into the vendors table (exact IMOS names for e-transfers)."""
        from ...tasks import imos
        if not self.confirm("Open IMOS and read the vendor list?\n\nVendors already here get their exact IMOS "
                            "name; the others are added. Nothing is deleted.", "Vendors"):
            return
        ed = self.editors.get("vendors")

        def done(res):
            if ed is not None:
                ed.refresh()
            self.info(f"Added: {res['added']}\nLinked to their IMOS name: {res['linked']}", "Vendors")

        self.run(imos.update_vendors, self.cfg, self.store, name="IMOS vendors",
                 buttons=[ed.btns.get("imos")] if ed is not None else (), on_success=done)

    def _storage_page(self, host: ttk.Frame) -> tk.Widget:
        try:
            mod = importlib.import_module("finance_app.ui.settings_storage")
            builder = getattr(mod, "build_storage_page")
        except (ModuleNotFoundError, AttributeError):
            ttk.Label(host, text="Not installed.").pack(anchor="w")
            return host
        try:
            w = builder(host, self.app)
            if isinstance(w, tk.Widget) and not w.winfo_manager():
                w.pack(fill="both", expand=True)
        except Exception as e:  # noqa: BLE001
            ttk.Label(host, text=str(e), wraplength=700, justify="left").pack(anchor="w")
        return host

    def on_show(self) -> None:
        form = self.forms.get(self.current or "")
        if form is not None:
            form.load()
        if self.current in self.editors:
            self.editors[self.current].refresh()
