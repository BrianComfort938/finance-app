"""Spreadsheet-like editor for one store table. Used by the Data Editor and the Settings lists.

    ed = TableEditor(parent, app, "apartments")
    ed.pack(fill="both", expand=True)

Double-click a cell to change it (saved immediately, audited, undoable with Ctrl+Z).
Add / delete rows, search, show/hide columns, import from and export to Excel/CSV.
"""
from __future__ import annotations

import csv
import datetime as dt
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

from ..core import accounts
from ..store import codec
from ..store.schema import Column, Table, table as get_table
from . import theme
from .widgets import AccountCombo, DataTable, StatusLabel

BOOL_CHOICES = ("yes", "no")


def display_value(col: Column, v: Any) -> Any:
    if v is None:
        return ""
    if col.type == "bool":
        return "yes" if v else "no"
    if col.type == "float" and isinstance(v, (int, float)):
        return f"{v:,.2f}"
    if col.type == "date" and isinstance(v, str) and len(v) == 10:
        try:
            return dt.date.fromisoformat(v).strftime("%d/%m/%Y")
        except ValueError:
            return v
    if col.type == "datetime" and isinstance(v, str):
        return v.replace("T", " ")[:16]
    if col.type == "json":
        import json
        return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return v


class TableEditor(ttk.Frame):
    def __init__(self, parent, app, table_name: str, *, height: int = 16, read_only: bool = False,
                 compact: bool = False, row_filter: Callable[[dict], bool] | None = None,
                 defaults: dict | None = None, edit_accounts: bool = False,
                 extra_actions: tuple[tuple[str, str, Callable[[], None]], ...] = ()):
        super().__init__(parent)
        self.app = app
        self.store = app.store
        self.t: Table = get_table(table_name)
        # accounts are only changed in Settings > Accounts
        self.read_only = (read_only or self.t.name == "audit_log"
                          or (self.t.name == "accounts" and not edit_accounts))
        self.row_filter = row_filter
        self.defaults = dict(defaults or {})
        self.rows: list[dict] = []
        self.visible = [c for c in self.t.all_columns if not c.hidden]
        self._loading = False
        self._pending_refresh = False

        # two rows (search, then buttons) so the toolbar fits on narrower screens
        search_bar = ttk.Frame(self)
        search_bar.pack(fill="x", pady=(0, 4))
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Label(search_bar, text="Search").pack(side="left")
        self.search = tk.StringVar()
        e = ttk.Entry(search_bar, textvariable=self.search, width=26)
        e.pack(side="left", padx=(6, 10))
        self.search.trace_add("write", lambda *a: self._fill())
        self.show_voided = tk.BooleanVar(value=False)
        if self.t.financial:
            ttk.Checkbutton(search_bar, text="Voided", variable=self.show_voided,
                            command=self.refresh).pack(side="left", padx=(0, 10))
        self.btns: dict[str, ttk.Button] = {}
        actions = [] if self.read_only else [("add", "Add", self.add_row), ("delete", "Delete", self.delete_selected),
                                             ("undo", "Undo", self.undo)]
        actions += [("refresh", "Refresh", self.refresh), ("columns", "Columns...", self.choose_columns)]
        if not compact:
            if not self.read_only:
                actions.append(("import", "Import...", self.import_file))
            actions.append(("export", "Export...", self.export_file))
        actions += list(extra_actions)
        for key, text, cmd in actions:
            b = ttk.Button(bar, text=text, command=cmd, style="Accent.TButton" if key == "add" else "TButton",
                           width=len(text) + 2)
            b.pack(side="left", padx=(0, 6))
            self.btns[key] = b

        self.grid_frame = ttk.Frame(self)
        self.grid_frame.pack(fill="both", expand=True)
        self.status = StatusLabel(self)
        self.status.pack(fill="x", pady=(4, 0))
        self._build_grid(height)
        self.bind_all_keys()
        self.store.subscribe(self._on_store_change)
        self.bind("<Destroy>", lambda e: self.store.unsubscribe(self._on_store_change) if e.widget is self else None)
        self.refresh()

    # ------------------------------------------------------------------ grid
    def _build_grid(self, height: int) -> None:
        for w in self.grid_frame.winfo_children():
            w.destroy()
        cols = []
        for c in self.visible:
            cols.append((c.name, "Code" if c.ref == "accounts" else c.title, 55 if c.ref == "accounts" else c.width,
                         "e" if c.type in ("money", "int", "float") else "w"))
            if c.ref == "accounts":   # show the account's number and name separately
                cols += [(f"{c.name}__number", "Number", 80, "w"), (f"{c.name}__name", "Name", 200, "w")]
        editable = [] if self.read_only else [c.name for c in self.visible if not c.readonly and c.type != "json"]
        choices = {}
        for c in self.visible:
            if c.type == "bool":
                choices[c.name] = BOOL_CHOICES
            elif c.type == "choice":
                choices[c.name] = ("",) + tuple(c.choices)
            elif c.ref:
                choices[c.name] = (lambda ref=c.ref: self._ref_values(ref))
        self.grid = DataTable(self.grid_frame, cols, height=height, editable=editable, on_edit=self._on_edit,
                              money_cols=[c.name for c in self.visible if c.type == "money"], choices=choices,
                              on_double_click=self._open_form, on_select=self._selection_changed)
        self.grid.pack(fill="both", expand=True)

    def _ref_values(self, ref: str) -> list[str]:
        key = {"accounts": "code", "apartments": "code", "zones": "name", "wave_accounts": "name"}.get(ref, "name")
        try:
            return [""] + [str(r.get(key) or "") for r in self.store.list(ref)]
        except Exception:  # noqa: BLE001
            return [""]

    def bind_all_keys(self) -> None:
        self.grid.tree.bind("<Control-z>", lambda e: self.undo())
        self.grid.tree.bind("<Delete>", lambda e: self.delete_selected())
        self.grid.tree.bind("<Return>", lambda e: self._open_form(self.grid.selected_iids()[0])
                            if self.grid.selected_iids() else None)

    # ------------------------------------------------------------------ loading
    def _on_store_change(self, table: str) -> None:
        if table == self.t.name:
            self.app.bridge.post(self._schedule_refresh)

    def _schedule_refresh(self) -> None:
        if self._pending_refresh:
            return
        self._pending_refresh = True
        self.after(250, self._do_scheduled_refresh)

    def _do_scheduled_refresh(self) -> None:
        self._pending_refresh = False
        self.refresh()

    def refresh(self) -> None:
        if self._loading:
            return
        self._loading = True
        self.status.show("")

        include_voided = bool(self.show_voided.get())   # read Tk variables on the GUI thread only
        row_filter = self.row_filter

        def task(ctx):
            return self.store.list(self.t.name, include_voided=include_voided, filter=row_filter)

        def done(rows):
            self.rows = rows
            self._fill()

        def finish():
            self._loading = False

        self.app.runner.run(task, name=f"Load {self.t.label}", on_success=done, on_finish=finish,
                            on_error=lambda e: self.status.show(f"{self.t.label}: {e}", "error"), quiet_start=True)

    def _fill(self) -> None:
        q = self.search.get().strip().lower()
        sel = {self.grid.row_data(i)["id"] for i in self.grid.selected_iids() if i in self.grid._data}
        self.grid.clear()
        shown = 0
        for r in self.rows:
            disp = {c.name: display_value(c, r.get(c.name)) for c in self.visible}
            for c in self.visible:
                if c.ref == "accounts":
                    a = accounts.ACCOUNTS.get(r.get(c.name)) if r.get(c.name) else None
                    disp[f"{c.name}__number"] = a.numbers if a else ""
                    disp[f"{c.name}__name"] = a.name if a else ""
            if q and not any(q in str(v).lower() for v in disp.values()):
                continue
            disp["_row"] = r
            tags = ("muted",) if r.get("voided") else ("warn",) if r.get("receipt_status") == "waiting" else ()
            iid = self.grid.add_row(disp, tags=tags)
            if r["id"] in sel:
                self.grid.tree.selection_add(iid)
            shown += 1
        money = [c for c in self.visible if c.type == "money"]
        total = ""
        if money and self.rows:
            c = money[0]
            tot = sum(int(r["_row"].get(c.name) or 0) for r in self.grid.all_rows())
            total = f"     {c.title} {tot:,}"
        self.status.show(f"{shown} of {len(self.rows)}{total}")

    def selected_records(self) -> list[dict]:
        return [self.grid.row_data(i)["_row"] for i in self.grid.selected_iids() if i in self.grid._data]

    def shown_records(self) -> list[dict]:
        return [r["_row"] for r in self.grid.all_rows()]

    def _selection_changed(self) -> None:
        rows = self.grid.selected_rows()
        if len(rows) > 1:
            money = [c for c in self.visible if c.type == "money"]
            if money:
                tot = sum(int(r["_row"].get(money[0].name) or 0) for r in rows)
                self.status.show(f"{len(rows)} selected     {money[0].title} {tot:,}")

    # ------------------------------------------------------------------ editing
    def _on_edit(self, iid: str, key: str, new: str):
        row = self.grid.row_data(iid)["_row"]
        col = self.t.column(key)
        value: Any = new
        if col.type == "bool":
            value = new.strip().lower() in ("yes", "y", "1", "true", "oui")
        if new.strip() == "" and col.type != "text":
            value = None
        if col.ref == "accounts" and str(new).strip():
            value = account_code_or_error(new)
        old = row.get(key)
        enc_new = codec.encode_value(col.type, value)   # raises ValueError -> shown, not saved
        if enc_new == codec.encode_value(col.type, old):
            return display_value(col, old)
        updated = self.store.update(self.t.name, row["id"], {key: value})
        row.update(updated)
        self.status.show(f"Saved {col.title}", "ok")
        return display_value(col, updated.get(key))

    def add_row(self) -> None:
        RecordForm(self, self.app, self.t, initial=dict(self.defaults), on_saved=lambda r: self.refresh())

    def _open_form(self, iid: str) -> None:
        if iid not in self.grid._data:
            return
        row = self.grid.row_data(iid)["_row"]
        RecordForm(self, self.app, self.t, record=row, read_only=self.read_only, on_saved=lambda r: self.refresh())

    def delete_selected(self) -> None:
        if self.read_only:
            return
        rows = [self.grid.row_data(i)["_row"] for i in self.grid.selected_iids()]
        if not rows:
            self.status.show("Select rows first.", "warn")
            return
        verb = "Void" if self.t.financial else "Delete"
        if not messagebox.askyesno(verb, f"{verb} {len(rows)} row(s)?", parent=self):
            return
        try:
            for r in rows:
                self.store.delete(self.t.name, r["id"])
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(verb, str(e), parent=self)
        self.refresh()

    def undo(self) -> None:
        try:
            msg = self.store.undo()
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Undo", str(e), parent=self)
            return
        self.status.show(msg or "Nothing to undo.", "ok")
        self.refresh()

    def choose_columns(self) -> None:
        win = tk.Toplevel(self)
        win.title("Columns")
        win.transient(self.winfo_toplevel())
        frm = ttk.Frame(win, padding=12)
        frm.pack(fill="both", expand=True)
        current = {c.name for c in self.visible}
        vars_: dict[str, tk.BooleanVar] = {}
        for i, c in enumerate(self.t.all_columns):
            v = tk.BooleanVar(value=c.name in current)
            vars_[c.name] = v
            ttk.Checkbutton(frm, text=c.title, variable=v).grid(row=i // 2, column=i % 2, sticky="w", padx=6, pady=2)

        def ok():
            self.visible = [c for c in self.t.all_columns if vars_[c.name].get()] or [self.t.all_columns[1]]
            self._build_grid(int(self.grid.tree.cget("height")))
            self.bind_all_keys()
            self._fill()
            win.destroy()

        ttk.Button(frm, text="Apply", style="Accent.TButton", command=ok).grid(
            row=len(self.t.all_columns) // 2 + 1, column=0, sticky="w", pady=(10, 0))

    # ------------------------------------------------------------------ import / export
    def export_file(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self, defaultextension=".xlsx", initialfile=f"{self.t.name}_{dt.date.today():%Y%m%d}",
            filetypes=[("Excel workbook", "*.xlsx"), ("CSV", "*.csv")])
        if not path:
            return
        rows = [r["_row"] for r in self.grid.all_rows()]
        export_rows(self.t, rows, Path(path), [c.name for c in self.visible])
        self.status.show(f"Exported {path}", "ok")

    def import_file(self) -> None:
        path = filedialog.askopenfilename(parent=self, filetypes=[("Excel or CSV", "*.xlsx *.xlsm *.csv"),
                                                                   ("All files", "*.*")])
        if not path:
            return
        try:
            raw = read_table_file(Path(path))
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Import", str(e), parent=self)
            return
        mapped, unknown = map_columns(self.t, raw)
        if not mapped:
            messagebox.showerror("Import", "No matching columns.", parent=self)
            return
        key = self.t.natural_key
        msg = (f"Import {len(mapped)} row(s)?\nColumns: {', '.join(sorted({k for r in mapped for k in r}))}"
               + (f"\nIgnored: {', '.join(unknown)}" if unknown else ""))
        if not messagebox.askyesno("Import", msg, parent=self):
            return

        def task(ctx):
            added = updated = 0
            errors = []
            for i, r in enumerate(mapped, 1):
                ctx.check_cancelled()
                try:
                    for c in self.t.columns:
                        if c.ref == "accounts" and r.get(c.name) not in (None, ""):
                            r[c.name] = account_code_or_error(r[c.name])
                    if key and all(r.get(k) not in (None, "") for k in key):
                        hit = self.store.find_one(self.t.name, **{k: r[k] for k in key})
                        if hit:
                            self.store.update(self.t.name, hit["id"], r)
                            updated += 1
                            continue
                    self.store.insert(self.t.name, {**self.defaults, **r})
                    added += 1
                except Exception as e:  # noqa: BLE001
                    errors.append(f"row {i}: {e}")
                ctx.progress(i, len(mapped), f"{i}/{len(mapped)}")
            for e in errors[:20]:
                ctx.warn(e)
            return added, updated, errors

        def done(res):
            added, updated, errors = res
            self.refresh()
            messagebox.showinfo("Import", f"Added {added}. Updated {updated}."
                                + (f" Skipped {len(errors)}." if errors else ""), parent=self)

        self.app.runner.run(task, name=f"Import {self.t.label}", on_success=done,
                            on_error=lambda e: messagebox.showerror("Import", str(e), parent=self))


# ---------------------------------------------------------------------- helpers
def account_code_or_error(value) -> str:
    """Only accounts from Settings > Accounts are accepted."""
    code = accounts.code_from_label(str(value))
    if not accounts.is_valid(code):
        raise ValueError(f"'{value}' is not an account. Accounts are added in Settings > Accounts.")
    return code


def read_table_file(path: Path) -> list[dict]:
    """Rows of an .xlsx/.csv file as dicts keyed by the header row."""
    if path.suffix.lower() == ".csv":
        with open(path, newline="", encoding="utf-8-sig") as f:
            return [dict(r) for r in csv.DictReader(f)]
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    it = ws.iter_rows(values_only=True)
    header = [str(h).strip() if h is not None else "" for h in next(it, [])]
    out = []
    for vals in it:
        if vals is None or all(v in (None, "") for v in vals):
            continue
        out.append({header[i]: v for i, v in enumerate(vals) if i < len(header) and header[i]})
    wb.close()
    return out


def map_columns(t: Table, raw: list[dict]) -> tuple[list[dict], list[str]]:
    """Match file headers to table columns by name or label (case/space-insensitive)."""
    def norm(s: str) -> str:
        return "".join(ch for ch in str(s).lower() if ch.isalnum())
    lookup = {}
    for c in t.all_columns:
        if c.name in ("created_at", "updated_at"):
            continue
        lookup[norm(c.name)] = c.name
        lookup[norm(c.title)] = c.name
    headers = list(raw[0].keys()) if raw else []
    mapping = {h: lookup.get(norm(h)) for h in headers}
    unknown = [h for h, m in mapping.items() if not m]
    out = []
    for r in raw:
        row = {mapping[h]: v for h, v in r.items() if mapping.get(h)}
        row.pop("id", None) if not row.get("id") else None
        if any(v not in (None, "") for v in row.values()):
            out.append(row)
    return out, unknown


def export_rows(t: Table, rows: list[dict], path: Path, columns: list[str] | None = None) -> None:
    cols = [t.column(c) for c in (columns or t.column_names)]
    if path.suffix.lower() == ".csv":
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow([c.title for c in cols])
            for r in rows:
                w.writerow([display_value(c, r.get(c.name)) for c in cols])
        return
    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = t.label[:31]
    ws.append([c.title for c in cols])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for r in rows:
        ws.append([r.get(c.name) if c.type in ("money", "int", "float") else display_value(c, r.get(c.name))
                   for c in cols])
    for i, c in enumerate(cols, 1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = max(10, min(60, c.width // 7))
    ws.freeze_panes = "A2"
    wb.save(path)


class RecordForm(tk.Toplevel):
    """Add / edit one record with a generated form (help text, choices, required fields)."""

    def __init__(self, parent, app, t: Table, record: dict | None = None, initial: dict | None = None,
                 read_only: bool = False, on_saved: Callable[[dict], None] | None = None):
        super().__init__(parent)
        self.app, self.t, self.record, self.on_saved = app, t, record, on_saved
        self.store = app.store
        self.title("View" if read_only else "Edit" if record else "Add")
        self.transient(parent.winfo_toplevel())
        theme.track(self)
        outer = ttk.Frame(self, padding=14)
        outer.pack(fill="both", expand=True)
        canvas_h = min(560, 46 * len(t.columns) + 40)
        from .widgets import ScrollFrame
        sf = ScrollFrame(outer)
        sf.canvas.configure(height=canvas_h, width=560)
        sf.pack(fill="both", expand=True)
        body = sf.inner
        body.columnconfigure(1, weight=1)
        self.vars: dict[str, tk.Variable] = {}
        self.pickers: dict[str, AccountCombo] = {}
        src = dict(initial or {})
        if record:
            src.update(record)
        r = 0
        cols = [c for c in t.columns] + ([t.column("voided")] if t.financial and record else [])
        for c in cols:
            ttk.Label(body, text=c.title + (" *" if c.required else "")).grid(row=r, column=0, sticky="nw",
                                                                              padx=(0, 10), pady=3)
            val = src.get(c.name)
            if c.ref == "accounts":
                w = AccountCombo(body)
                w.set_code(str(val or ""))
                self.pickers[c.name] = w
                var = w.var
            elif c.type == "bool":
                var: tk.Variable = tk.BooleanVar(value=bool(val) if val is not None else c.name == "active")
                w = ttk.Checkbutton(body, variable=var)
            else:
                var = tk.StringVar(value="" if val is None else str(display_value(c, val)))
                if c.type == "choice" or c.ref:
                    values = list(c.choices) if c.type == "choice" else TableEditor._ref_values(self, c.ref)  # type: ignore[arg-type]
                    w = ttk.Combobox(body, textvariable=var, values=values, width=40)
                else:
                    w = ttk.Entry(body, textvariable=var, width=46)
            if (read_only or c.readonly) and not isinstance(w, AccountCombo):
                w.configure(state="disabled")
            elif (read_only or c.readonly):
                w.entry.configure(state="disabled")
                w.arrow.configure(state="disabled")
            w.grid(row=r, column=1, sticky="w", pady=3)
            self.vars[c.name] = var
            r += 1
        self.err = StatusLabel(outer, wraplength=480)
        self.err.pack(fill="x", pady=(8, 0))
        btns = ttk.Frame(outer)
        btns.pack(fill="x", pady=(8, 0))
        if not read_only:
            ttk.Button(btns, text="Save", style="Accent.TButton", command=self.save).pack(side="right")
        ttk.Button(btns, text="Close", command=self.destroy).pack(side="right", padx=6)
        self.bind("<Escape>", lambda e: self.destroy())
        self.grab_set()

    def values(self) -> dict:
        out = {}
        for name, var in self.vars.items():
            v = self.pickers[name].code if name in self.pickers else var.get()
            col = self.t.column(name)
            if isinstance(v, str):
                v = v.strip()
                if v == "" and col.type != "text":
                    v = None
            out[name] = v
        return out

    def save(self) -> None:
        vals = self.values()
        try:
            if self.record:
                changed = {k: v for k, v in vals.items()
                           if codec.encode_value(self.t.column(k).type, v)
                           != codec.encode_value(self.t.column(k).type, self.record.get(k))}
                row = self.store.update(self.t.name, self.record["id"], changed) if changed else self.record
            else:
                row = self.store.insert(self.t.name, vals)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Not saved", str(e), parent=self)
            return
        if self.on_saved:
            self.on_saved(row)
        self.destroy()
