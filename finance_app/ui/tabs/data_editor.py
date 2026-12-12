"""Data Editor: edit any table like a spreadsheet, run SQL, read the audit log."""
from __future__ import annotations

import csv
import re
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from ...core import accounts
from ...store.schema import TABLES
from ..base import BaseTab
from ..receipts import ReceiptsDialog, print_cover, print_rows
from ..table_editor import TableEditor
from ..widgets import DataTable, StatusLabel, section

SQL_KEY = "__sql__"
_READ_ONLY = re.compile(r"^\s*(select|with|show|describe|desc|explain|pragma)\b", re.I)


def preview_sql(dialect: str, quoted_name: str, n: int = 200) -> str:
    """A 'first N rows' query in the right dialect."""
    if dialect == "mssql":
        return f"SELECT TOP {n} * FROM {quoted_name}"
    if dialect == "oracle":
        return f"SELECT * FROM {quoted_name} FETCH FIRST {n} ROWS ONLY"
    return f"SELECT * FROM {quoted_name} LIMIT {n}"


class Tab(BaseTab):
    title = "Data Editor"

    def build(self) -> None:
        self.header()
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        nav = ttk.Frame(body)
        nav.grid(row=0, column=0, sticky="nsw", padx=(0, 10))
        self.nav = ttk.Treeview(nav, show="tree", selectmode="browse", height=24)
        self.nav.column("#0", width=235)
        self.nav.pack(fill="y", expand=True)
        groups: dict[str, str] = {}
        for t in TABLES.values():
            if t.name == "audit_log":
                continue
            if t.group not in groups:
                groups[t.group] = self.nav.insert("", "end", text=t.group, open=True)
            self.nav.insert(groups[t.group], "end", iid=f"t:{t.name}", text=t.label)
        tools = self.nav.insert("", "end", text="Tools", open=True)
        self.nav.insert(tools, "end", iid=f"t:{SQL_KEY}", text="SQL")
        self.nav.insert(tools, "end", iid="t:audit_log", text="Audit")
        self.nav.bind("<<TreeviewSelect>>", self._nav_selected)

        self.panel = ttk.Frame(body)
        self.panel.grid(row=0, column=1, sticky="nsew")
        self.current: str | None = None
        self.editor: TableEditor | None = None
        self.select_table("transactions")

    # ------------------------------------------------------------------ navigation
    def _nav_selected(self, _e=None) -> None:
        sel = self.nav.selection()
        if sel and sel[0].startswith("t:"):
            name = sel[0][2:]
            if name != self.current:
                self.select_table(name)

    def select_table(self, name: str) -> None:
        if name != SQL_KEY and name not in TABLES:
            return
        self.current = name
        iid = f"t:{name}"
        if self.nav.exists(iid) and self.nav.selection() != (iid,):
            self.nav.selection_set(iid)
            self.nav.see(iid)
        for w in self.panel.winfo_children():
            w.destroy()
        self.editor = None
        if name == SQL_KEY:
            self._build_sql()
            return
        t = TABLES[name]
        top = ttk.Frame(self.panel)
        top.pack(fill="x", pady=(0, 6))
        ttk.Label(top, text=t.label, font=("Segoe UI", 12, "bold")).pack(side="left")
        extra = ()
        if name == "transactions":
            extra = (("receipts", "Receipts...", self.edit_receipts), ("print", "Print", self.print_records),
                     ("cover", "Cover", self.print_cover))
        self.editor = TableEditor(self.panel, self.app, name, height=18, extra_actions=extra)
        self.editor.pack(fill="both", expand=True)

    # ------------------------------------------------------------------ transactions on paper
    def edit_receipts(self) -> ReceiptsDialog | None:
        rows = self.editor.selected_records() if self.editor else []
        if len(rows) != 1:
            self.error("Select one transaction.", "Receipts")
            return None
        return ReceiptsDialog(self, self.app, rows[0],
                              on_change=lambda r: self.editor.refresh() if self.editor else None)

    def print_records(self) -> None:
        rows = self.editor.selected_records() if self.editor else []
        print_rows(self, self.app, rows, on_done=lambda done: self.editor.refresh() if self.editor else None)

    def print_cover(self) -> None:
        """A signed cover sheet for the selected transactions, or for every one shown (search first)."""
        if self.editor is None:
            return
        print_cover(self, self.app, self.editor.selected_records() or self.editor.shown_records())

    def on_show(self) -> None:
        if self.editor is not None:
            self.editor.refresh()

    # ------------------------------------------------------------------ SQL console
    def _sql_backends(self) -> list:
        out = []
        for b in self.store.backends.values():
            if getattr(b, "supports_sql", False):
                out.append(b)
        out.sort(key=lambda b: (b.id != self.store.primary_id, b.label))
        return out

    def _build_sql(self) -> None:
        p = self.panel
        backends = self._sql_backends()
        top = ttk.Frame(p)
        top.pack(fill="x")
        ttk.Label(top, text="SQL", font=("Segoe UI", 12, "bold")).pack(side="left")
        if not backends:
            ttk.Label(p, text="No SQL storage.").pack(anchor="w", pady=10)
            return
        self.sql_backends = {self._backend_title(b): b for b in backends}
        ttk.Label(top, text="Database").pack(side="left", padx=(20, 6))
        self.sql_store = tk.StringVar(value=next(iter(self.sql_backends)))
        cb = ttk.Combobox(top, textvariable=self.sql_store, values=list(self.sql_backends), state="readonly", width=40)
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: self._load_raw_tables())

        mid = ttk.Frame(p)
        mid.pack(fill="both", expand=False, pady=(8, 0))
        mid.columnconfigure(1, weight=1)
        tbl_box = section(mid, "Tables")
        tbl_box.grid(row=0, column=0, sticky="nsw", padx=(0, 10))
        self.raw_list = tk.Listbox(tbl_box, height=9, width=28, exportselection=False, activestyle="none")
        self.raw_list.pack(fill="both", expand=True)
        self.raw_list.bind("<<ListboxSelect>>", self._raw_selected)
        from .. import theme
        theme.track(self.raw_list)

        qbox = section(mid, "Query")
        qbox.grid(row=0, column=1, sticky="nsew")
        self.sql_text = tk.Text(qbox, height=8, wrap="word", font=("Consolas", 10), undo=True)
        self.sql_text.pack(fill="both", expand=True)
        theme.track(self.sql_text)
        self.sql_text.insert("1.0", "SELECT * FROM transactions LIMIT 50")
        row = ttk.Frame(qbox)
        row.pack(fill="x", pady=(6, 0))
        self.run_sql_btn = ttk.Button(row, text="Run", style="Accent.TButton", command=self.run_sql)
        self.run_sql_btn.pack(side="left")
        self.allow_write = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Write", variable=self.allow_write).pack(side="left", padx=12)
        self.export_sql_btn = ttk.Button(row, text="Export...", command=self.export_sql, state="disabled")
        self.export_sql_btn.pack(side="right")
        self.sql_text.bind("<Control-Return>", lambda e: (self.run_sql(), "break")[1])

        res = section(p, "Results")
        res.pack(fill="both", expand=True, pady=(8, 0))
        self.sql_result_host = ttk.Frame(res)
        self.sql_result_host.pack(fill="both", expand=True)
        self.sql_status = StatusLabel(res, wraplength=900, justify="left")
        self.sql_status.pack(fill="x", pady=(4, 0))
        self.sql_result = None
        self.sql_rows: list[list] = []
        self.sql_cols: list[str] = []
        self._load_raw_tables()

    def _backend_title(self, b) -> str:
        role = "primary" if b.id == self.store.primary_id else "mirror"
        return f"{b.label} ({role})"

    def _current_backend(self):
        return self.sql_backends.get(self.sql_store.get())

    def _load_raw_tables(self) -> None:
        b = self._current_backend()
        self.raw_list.delete(0, "end")
        if b is None:
            return

        def task(ctx):
            return b.raw_table_names()

        def done(names):
            self.raw_list.delete(0, "end")
            for n in names:
                self.raw_list.insert("end", n)

        self.run(task, name="List tables", on_success=done, quiet_start=True, show_errors=False,
                 on_error=lambda e: self.sql_status.show(f"Tables: {e}", "error"))

    def _raw_selected(self, _e=None) -> None:
        sel = self.raw_list.curselection()
        b = self._current_backend()
        if not sel or b is None:
            return
        name = self.raw_list.get(sel[0])
        try:
            quoted = b.engine.dialect.identifier_preparer.quote(name)
        except Exception:  # noqa: BLE001
            quoted = name
        self.sql_text.delete("1.0", "end")
        self.sql_text.insert("1.0", preview_sql(getattr(b, "dialect", ""), quoted))
        self.run_sql()

    def run_sql(self) -> None:
        b = self._current_backend()
        sql = self.sql_text.get("1.0", "end").strip()   # read widgets on the GUI thread
        allow = bool(self.allow_write.get())
        if b is None or not sql:
            self.sql_status.show("Query required.", "warn")
            return
        writes = not _READ_ONLY.match(sql)
        if writes:
            if not allow:
                self.sql_status.show("Tick Write to change data.", "warn")
                return
            if not self.confirm(f"Run on {b.label}?\n\n{sql[:400]}", "SQL"):
                return
        self.sql_status.show("")

        def task(ctx):
            return b.run_sql(sql, allow_write=allow and writes)

        def done(res):
            self._show_sql_result(res)
            if writes:
                accounts.invalidate()
                self.log(f"SQL on {b.label}: {res.get('message', '')}", "warn")

        self.run(task, name="SQL", buttons=[self.run_sql_btn], on_success=done, quiet_start=True,
                 show_errors=False, on_error=lambda e: self.sql_status.show(str(e), "error"))

    def _show_sql_result(self, res: dict) -> None:
        for w in self.sql_result_host.winfo_children():
            w.destroy()
        cols = list(res.get("columns") or [])
        rows = list(res.get("rows") or [])[:5000]
        self.sql_cols, self.sql_rows = cols, rows
        if cols:
            spec = [(f"c{i}", str(c), max(80, min(260, 9 * len(str(c)) + 30))) for i, c in enumerate(cols)]
            self.sql_result = DataTable(self.sql_result_host, spec, height=12)
            self.sql_result.pack(fill="both", expand=True)
            for r in rows:
                self.sql_result.add_row({f"c{i}": ("" if v is None else v) for i, v in enumerate(r)})
        self.sql_status.show(res.get("message") or f"{len(rows)} row(s)")
        self.export_sql_btn.configure(state="normal" if cols else "disabled")

    def export_sql(self) -> None:
        if not self.sql_cols:
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".xlsx", initialfile="query_results",
                                            filetypes=[("Excel workbook", "*.xlsx"), ("CSV", "*.csv")])
        if not path:
            return
        export_query(self.sql_cols, self.sql_rows, Path(path))
        self.sql_status.show(f"Exported {path}", "ok")


def export_query(columns: list[str], rows: list[list], path: Path) -> None:
    if path.suffix.lower() == ".csv":
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(columns)
            w.writerows(rows)
        return
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.append(columns)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in rows:
        ws.append([v if isinstance(v, (int, float, str)) or v is None else str(v) for v in r])
    ws.freeze_panes = "A2"
    wb.save(path)
