"""Settings -> Record storage: choose where records are kept (one primary + any number of mirrors).

``build_storage_page(parent, app)`` returns the page frame (embedded by the Settings hub).
"""
from __future__ import annotations

import copy
import os
import re
import tkinter as tk
import uuid
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ..store import test_backend_spec
from ..store.backends.sql import DIALECTS
from . import theme
from .widgets import DataTable, StatusLabel

# what the user picks -> base spec
KIND_CHOICES: list[tuple[str, dict]] = [
    ("SQLite", {"kind": "sql", "dialect": "sqlite"}),
    ("MySQL", {"kind": "sql", "dialect": "mysql"}),
    ("PostgreSQL", {"kind": "sql", "dialect": "postgresql"}),
    ("SQL Server", {"kind": "sql", "dialect": "mssql"}),
    ("Oracle", {"kind": "sql", "dialect": "oracle"}),
    ("SQLAlchemy", {"kind": "sql", "dialect": "url"}),
    ("Excel", {"kind": "excel"}),
    ("CSV", {"kind": "csv"}),
    ("OneDrive Excel", {"kind": "excel", "onedrive": True}),
    ("OneDrive CSV", {"kind": "csv", "onedrive": True}),
    ("MongoDB", {"kind": "mongodb"}),
    ("Google Sheets", {"kind": "gsheets"}),
    ("DynamoDB", {"kind": "dynamodb"}),
]

# (key, label, type, help)   type: text | int | secret | sqlite_file | xlsx_file | folder | choice:...
FIELDS: dict[str, list[tuple[str, str, str, str]]] = {
    "sql:sqlite": [("path", "File", "sqlite_file", "")],
    "sql:server": [("host", "Server", "text", ""), ("port", "Port", "int", ""), ("database", "Database", "text", ""),
                   ("user", "User", "text", ""), ("password", "Password", "secret", ""),
                   ("prefix", "Prefix", "text", "")],
    "sql:mssql": [("odbc_driver", "Driver", "text", "")],
    "sql:url": [("url", "URL", "text", ""),
                ("password", "Password", "secret", ""),
                ("prefix", "Prefix", "text", "")],
    "excel": [("path", "Workbook", "xlsx_file", "")],
    "csv": [("folder", "Folder", "folder", "")],
    "mongodb": [("uri", "URI", "secret", ""),
                ("database", "Database", "text", ""),
                ("prefix", "Prefix", "text", "")],
    "gsheets": [("spreadsheet_id", "Spreadsheet", "text", "")],
    "dynamodb": [("region", "Region", "text", ""),
                 ("prefix", "Prefix", "text", "")],
}

SECRET_FIELDS = ("password", "uri")


def onedrive_root() -> Path | None:
    for var in ("OneDriveCommercial", "OneDrive", "OneDriveConsumer"):
        p = os.environ.get(var)
        if p and Path(p).exists():
            return Path(p)
    return None


def make_id(kind: str, existing: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]", "", kind.lower())[:10] or "store"
    while True:
        cand = f"{base}_{uuid.uuid4().hex[:4]}"
        if cand not in existing:
            return cand


def choice_label(spec: dict) -> str:
    for label, base in KIND_CHOICES:
        if all(spec.get(k) == v for k, v in base.items() if k != "onedrive") and \
                bool(spec.get("onedrive")) == bool(base.get("onedrive")):
            return label
    return spec.get("kind", "?")


def new_spec(label: str, existing: set[str]) -> dict:
    base = dict(next(b for lbl, b in KIND_CHOICES if lbl == label))
    spec = {**base, "id": make_id(base.get("dialect") or base["kind"], existing), "enabled": True, "label": label}
    kind, dialect = spec["kind"], spec.get("dialect")
    root = onedrive_root() if spec.get("onedrive") else None
    folder = (root / "Finance App") if root else Path("data")
    if kind == "sql" and dialect == "sqlite":
        spec["path"] = f"data/{spec['id']}.db"
    elif kind == "sql" and dialect in DIALECTS and DIALECTS[dialect][2]:
        spec.update(host="localhost", port=DIALECTS[dialect][2], database="finance_app", user="")
    elif kind == "excel":
        spec["path"] = str(folder / "finance_records.xlsx") if root else "data/finance_records.xlsx"
    elif kind == "csv":
        spec["folder"] = str(folder / "csv") if root else "data/csv"
    elif kind == "mongodb":
        spec["database"] = "finance_app"
    elif kind == "dynamodb":
        spec.update(region="eu-north-1", prefix="finance_app_")
    return spec


def fields_for(spec: dict) -> list[tuple[str, str, str, str]]:
    kind, dialect = spec.get("kind"), spec.get("dialect")
    if kind == "sql":
        if dialect == "sqlite":
            return FIELDS["sql:sqlite"]
        if dialect == "url":
            return FIELDS["sql:url"]
        return FIELDS["sql:server"] + (FIELDS["sql:mssql"] if dialect == "mssql" else [])
    return FIELDS.get(kind, [])


def where(spec: dict) -> str:
    kind = spec.get("kind")
    if kind == "sql":
        if spec.get("dialect") == "sqlite":
            return spec.get("path", "")
        if spec.get("dialect") == "url":
            return re.sub(r"//[^@/]*@", "//***@", spec.get("url", ""))
        return f"{spec.get('host', '')}:{spec.get('port', '')}/{spec.get('database', '')}"
    return {"excel": spec.get("path"), "csv": spec.get("folder"), "mongodb": spec.get("database"),
            "gsheets": spec.get("spreadsheet_id"),
            "dynamodb": f"{spec.get('region', '')} {spec.get('prefix', '')}*"}.get(kind, "") or ""


def validate(conf: dict) -> list[str]:
    errs = []
    backends = conf.get("backends") or []
    if not backends:
        errs.append("Keep one store.")
    ids = [b.get("id") for b in backends]
    if len(ids) != len(set(ids)):
        errs.append("Duplicate id.")
    prim = next((b for b in backends if b.get("id") == conf.get("primary")), None)
    if prim is None:
        errs.append("Primary required.")
    elif not prim.get("enabled", True):
        errs.append("Primary must be on.")
    for b in backends:
        for key, label, ftype, _h in fields_for(b):
            if ftype in ("secret", "int") or key in ("prefix", "odbc_driver", "user"):
                continue
            if not str(b.get(key) or "").strip():
                errs.append(f"{b.get('label') or b.get('id')}: {label} required.")
    return errs


# ============================================================================ page
class StoragePage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.cfg = app.cfg
        self.conf: dict = {}
        self.table = DataTable(self, [("role", "Role", 80), ("label", "Name", 240), ("type", "Type", 230),
                                      ("where", "Where", 330), ("enabled", "On", 50, "center")],
                               height=8, selectmode="browse", on_double_click=lambda iid: self.edit())
        self.table.pack(fill="both", expand=True)
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=8)
        self.buttons = {}
        for key, text, cmd in (("add", "Add...", self.add), ("edit", "Edit...", self.edit),
                               ("remove", "Remove", self.remove), ("primary", "Primary", self.make_primary),
                               ("toggle", "Toggle", self.toggle), ("test", "Test", self.test)):
            b = ttk.Button(bar, text=text, command=cmd, style="Accent.TButton" if key == "add" else "TButton")
            b.pack(side="left", padx=(0, 6))
            self.buttons[key] = b
        self.save_btn = ttk.Button(bar, text="Save", style="Accent.TButton", command=self.save)
        self.save_btn.pack(side="right")
        self.status = StatusLabel(self, wraplength=860, justify="left")
        self.status.pack(fill="x")
        self.reload()

    # -- data ------------------------------------------------------------------------
    def reload(self) -> None:
        self.conf = copy.deepcopy(self.app.store.storage_config())
        self._fill()
        self.status.show("")

    def _fill(self, select: str | None = None) -> None:
        self.table.clear()
        errors = getattr(self.app.store, "backend_errors", {})
        for spec in self.conf.get("backends", []):
            role = "primary" if spec["id"] == self.conf.get("primary") else (
                "mirror" if spec.get("enabled", True) else "off")
            iid = self.table.add_row({"role": role, "label": spec.get("label") or spec["id"],
                                      "type": choice_label(spec), "where": where(spec),
                                      "enabled": "yes" if spec.get("enabled", True) else "no", "_id": spec["id"]},
                                     tags=("bad",) if errors.get(spec["id"]) else ())
            if select == spec["id"]:
                self.table.tree.selection_set(iid)

    def _selected(self) -> dict | None:
        rows = self.table.selected_rows()
        if not rows:
            self.status.show("Select a store.", "warn")
            return None
        return next(b for b in self.conf["backends"] if b["id"] == rows[0]["_id"])

    def _dirty(self) -> None:
        """Changes are kept in the page until Save."""

    # -- actions -----------------------------------------------------------------------
    def add(self) -> None:
        label = choose_kind(self)
        if not label:
            return
        spec = new_spec(label, {b["id"] for b in self.conf.get("backends", [])})
        if spec.get("onedrive") and onedrive_root() is None:
            messagebox.showwarning("OneDrive", "No OneDrive folder found.", parent=self)
        if StoreDialog(self, self.app, spec, new=True).result:
            self.conf.setdefault("backends", []).append(spec)
            self._fill(select=spec["id"])
            self._dirty()

    def edit(self) -> None:
        spec = self._selected()
        if spec and StoreDialog(self, self.app, spec, new=False).result:
            self._fill(select=spec["id"])
            self._dirty()

    def remove(self) -> None:
        spec = self._selected()
        if not spec:
            return
        if len(self.conf["backends"]) <= 1:
            messagebox.showerror("Remove", "Keep one store.", parent=self)
            return
        if spec["id"] == self.conf.get("primary"):
            messagebox.showerror("Remove", "Make another store primary first.", parent=self)
            return
        if not messagebox.askyesno("Remove", f"Remove {spec.get('label')}? Its records are kept.", parent=self):
            return
        self.conf["backends"] = [b for b in self.conf["backends"] if b["id"] != spec["id"]]
        self._fill()
        self._dirty()

    def make_primary(self) -> None:
        spec = self._selected()
        if not spec:
            return
        spec["enabled"] = True
        self.conf["primary"] = spec["id"]
        self._fill(select=spec["id"])
        self._dirty()

    def toggle(self) -> None:
        spec = self._selected()
        if not spec:
            return
        if spec["id"] == self.conf.get("primary"):
            messagebox.showerror("Toggle", "The primary is always on.", parent=self)
            return
        spec["enabled"] = not spec.get("enabled", True)
        self._fill(select=spec["id"])
        self._dirty()

    def test(self) -> None:
        spec = self._selected()
        if not spec:
            return
        spec_copy = copy.deepcopy(spec)
        self.app.runner.run(lambda ctx: test_backend_spec(spec_copy, self.cfg), name=f"Test {spec.get('label')}",
                            on_success=lambda msg: self.status.show(msg, "ok"),
                            on_error=lambda e: self.status.show(str(e), "error"))

    # -- save ------------------------------------------------------------------------------
    def save(self) -> None:
        errs = validate(self.conf)
        if errs:
            messagebox.showerror("Not saved", "\n".join(errs), parent=self)
            return
        store = self.app.store
        old_primary = store.primary_id
        new_primary = self.conf["primary"]
        before_ids = {b["id"] for b in store.storage_config().get("backends", [])}
        removed = before_ids - {b["id"] for b in self.conf["backends"]}

        copy_first = False
        if new_primary != old_primary:
            ans = messagebox.askyesnocancel(
                "Primary", f"Copy records from {self._label(old_primary)} to {self._label(new_primary)} first?",
                parent=self)
            if ans is None:
                return
            copy_first = bool(ans)

        for bid in removed:
            for s in SECRET_FIELDS:
                self.cfg.set_secret(f"storage.{bid}.{s}", "")
            store.queue.drop_backend(bid)

        final = copy.deepcopy(self.conf)
        if not copy_first:
            self._apply(final)
            return

        # step 1: keep the old primary, add the new store as a switched-on mirror, copy everything into it
        interim = copy.deepcopy(final)
        interim["primary"] = old_primary if old_primary in {b["id"] for b in interim["backends"]} else new_primary
        for b in interim["backends"]:
            if b["id"] == new_primary:
                b["enabled"] = True
        self.cfg.set("storage", interim)
        store.reload()
        if new_primary not in store.backends:
            messagebox.showerror("Primary", f"{self._label(new_primary)}: "
                                 f"{store.backend_errors.get(new_primary, 'unavailable')}", parent=self)
            return
        self.save_btn.configure(state="disabled")

        def task(ctx):
            return store.push_all(new_primary, progress=lambda i, n, label: ctx.progress(i, n, label))

        def done(counts):
            self._apply(final)
            self.status.show(f"Copied {sum(counts.values())} records", "ok")

        def failed(e):
            self.status.show(f"Copy failed: {e}", "error")

        self.app.runner.run(task, name="Copy", on_success=done, on_error=failed,
                            on_finish=lambda: self.save_btn.configure(state="normal"))

    def _apply(self, conf: dict) -> None:
        self.cfg.set("storage", conf)
        try:
            self.cfg.save()
        except OSError as e:
            messagebox.showerror("Not saved", str(e), parent=self)
            return
        store = self.app.store
        store.reload()
        if hasattr(self.app, "refresh_banner"):
            self.app.refresh_banner()
        problems = [f"{self._label(i)}: {e}" for i, e in store.backend_errors.items()]
        if store.primary_id != conf.get("primary"):
            problems.insert(0, "Primary unavailable, using local SQLite.")
        self._fill()
        if problems:
            self.status.show("Saved. " + " | ".join(problems), "warn")
        else:
            self.status.show("Saved", "ok")

    def _label(self, bid: str) -> str:
        for b in self.conf.get("backends", []) + self.app.store.storage_config().get("backends", []):
            if b["id"] == bid:
                return b.get("label") or bid
        return bid


def build_storage_page(parent, app) -> ttk.Frame:
    return StoragePage(parent, app)


# ============================================================================ dialogs
def choose_kind(parent) -> str | None:
    from .dialogs import choose
    return choose(parent, "Type", [c[0] for c in KIND_CHOICES], "Add")


class StoreDialog(tk.Toplevel):
    """Edit one store's settings. Secrets are written to the credential store on OK."""

    def __init__(self, parent, app, spec: dict, new: bool):
        super().__init__(parent)
        self.app, self.spec, self.result = app, spec, False
        self.title(("Add " if new else "Edit ") + choice_label(spec))
        self.transient(parent.winfo_toplevel())
        theme.track(self)
        body = ttk.Frame(self, padding=16)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        self.vars: dict[str, tk.Variable] = {}
        ttk.Label(body, text="Name").grid(row=0, column=0, sticky="w", pady=4)
        self.vars["label"] = tk.StringVar(value=spec.get("label") or choice_label(spec))
        ttk.Entry(body, textvariable=self.vars["label"], width=50).grid(row=0, column=1, sticky="ew", pady=4)
        r = 1
        for key, label, ftype, hint in fields_for(spec):
            ttk.Label(body, text=label).grid(row=r, column=0, sticky="w", pady=4, padx=(0, 10))
            if ftype == "secret":
                var = tk.StringVar()
                w = ttk.Entry(body, textvariable=var, width=50, show="*")
            else:
                var = tk.StringVar(value="" if spec.get(key) is None else str(spec.get(key)))
                w = ttk.Entry(body, textvariable=var, width=50)
            w.grid(row=r, column=1, sticky="ew", pady=4)
            if ftype in ("sqlite_file", "xlsx_file", "folder"):
                ttk.Button(body, text="Browse...", command=lambda v=var, t=ftype: self._browse(v, t)).grid(
                    row=r, column=2, padx=(6, 0))
            self.vars[key] = var
            r += 1
        btns = ttk.Frame(body)
        btns.grid(row=r + 1, column=0, columnspan=3, sticky="e", pady=(10, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="OK", style="Accent.TButton", command=self.ok).pack(side="right")
        self.bind("<Escape>", lambda e: self.destroy())
        self.grab_set()
        self.wait_window(self)

    def _browse(self, var: tk.StringVar, ftype: str) -> None:
        start = onedrive_root() if self.spec.get("onedrive") else None
        if ftype == "folder":
            p = filedialog.askdirectory(parent=self, initialdir=str(start) if start else None)
        elif ftype == "xlsx_file":
            p = filedialog.asksaveasfilename(parent=self, defaultextension=".xlsx", initialfile="finance_records.xlsx",
                                             initialdir=str(start) if start else None, confirmoverwrite=False,
                                             filetypes=[("Excel workbook", "*.xlsx")])
        else:
            p = filedialog.asksaveasfilename(parent=self, defaultextension=".db", confirmoverwrite=False,
                                             filetypes=[("SQLite database", "*.db *.sqlite"), ("All files", "*.*")])
        if p:
            var.set(p)

    def ok(self) -> None:
        values = {k: v.get().strip() for k, v in self.vars.items()}
        for key, label, ftype, _h in fields_for(self.spec):
            if ftype == "int" and values.get(key):
                if not values[key].isdigit():
                    messagebox.showerror("Not saved", f"{label}: whole number required", parent=self)
                    return
        for key, label, ftype, _h in fields_for(self.spec):
            val = values.get(key, "")
            if ftype == "secret":
                if val:
                    self.app.cfg.set_secret(f"storage.{self.spec['id']}.{key}", val)
                continue
            self.spec[key] = int(val) if ftype == "int" and val else val
        self.spec["label"] = values.get("label") or choice_label(self.spec)
        self.result = True
        self.destroy()
