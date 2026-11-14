"""Sync menu dialogs: storage status, copy to a mirror, import from another store, restore a backup.

Each function takes the app: ``open_status(app)``, ``push_dialog(app)``, ``pull_dialog(app)``,
``restore_backup(app)``.
"""
from __future__ import annotations

import shutil
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import DATA_DIR, HOME_DIR
from ..store import codec, test_backend_spec
from ..store.backends import make_backend
from ..store.schema import TABLES
from . import theme
from .dialogs import choose
from .widgets import DataTable, StatusLabel


# ============================================================================ status window
class StatusWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Status")
        self.geometry("980x560")
        self.transient(app)
        theme.track(self)
        body = ttk.Frame(self, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Stores", style="Title.TLabel").pack(anchor="w")
        self.stores = DataTable(body, [("role", "Role", 80), ("label", "Name", 230), ("kind", "Type", 200),
                                       ("pending", "Waiting", 70, "e"), ("status", "Status", 360)],
                                height=6, selectmode="browse")
        self.stores.pack(fill="x", pady=(4, 6))
        bar = ttk.Frame(body)
        bar.pack(fill="x")
        ttk.Button(bar, text="Test", command=self.test_selected).pack(side="left")
        ttk.Button(bar, text="Test all", command=self.test_all).pack(side="left", padx=6)
        ttk.Button(bar, text="Retry", style="Accent.TButton", command=self.retry).pack(side="left")
        ttk.Button(bar, text="Discard...", command=self.discard).pack(side="left", padx=6)
        ttk.Button(bar, text="Settings", command=self.open_settings).pack(side="right")

        ttk.Label(body, text="Queue", style="Title.TLabel").pack(anchor="w", pady=(14, 0))
        self.queue = DataTable(body, [("store", "Store", 160), ("op", "Change", 80), ("table", "Table", 140),
                                      ("ts", "Since", 140), ("tries", "Tries", 50, "e"), ("error", "Error", 380)],
                               height=8)
        self.queue.pack(fill="both", expand=True, pady=(4, 6))
        self.status = StatusLabel(body, wraplength=900, justify="left")
        self.status.pack(fill="x")
        self.results: dict[str, str] = {}
        self.refresh()

    def _labels(self) -> dict[str, str]:
        return {s["id"]: s["label"] for s in self.app.store.status()}

    def refresh(self) -> None:
        self.stores.clear()
        from .settings_storage import choice_label
        specs = {b["id"]: b for b in self.app.store.storage_config().get("backends", [])}
        for s in self.app.store.status():
            status = s["error"] or self.results.get(s["id"]) or ("off" if s["role"] == "off" else "untested")
            tag = ("bad",) if s["error"] or self.results.get(s["id"], "").startswith("Failed") else (
                ("good",) if s["id"] in self.results else ())
            kind = choice_label(specs[s["id"]]) if s["id"] in specs else s["kind"]
            self.stores.add_row({"role": s["role"], "label": s["label"], "kind": kind, "pending": s["pending"],
                                 "status": status, "_id": s["id"]}, tags=tag)
        labels = self._labels()
        self.queue.clear()
        for item in self.app.store.queue.pending():
            self.queue.add_row({"store": labels.get(item["backend"], item["backend"]), "op": item["op"],
                                "table": item["table"], "ts": str(item.get("ts", "")).replace("T", " "),
                                "tries": item.get("tries", 1), "error": item.get("error", "")})
        n = len(self.app.store.queue.pending())
        self.status.show(f"{n} waiting")

    def _spec(self, bid: str) -> dict | None:
        return next((b for b in self.app.store.storage_config().get("backends", []) if b["id"] == bid), None)

    def _test(self, ids: list[str]) -> None:
        specs = [(i, self._spec(i)) for i in ids]

        def task(ctx):
            out = {}
            for bid, spec in specs:
                if spec is None:
                    continue
                try:
                    out[bid] = test_backend_spec(spec, self.app.cfg)
                    ctx.ok(f"{spec.get('label', bid)}: {out[bid]}")
                except Exception as e:  # noqa: BLE001
                    out[bid] = f"Failed: {e}"
                    ctx.error(f"{spec.get('label', bid)}: {e}")
            return out

        def done(res):
            self.results.update(res)
            if self.winfo_exists():
                self.refresh()

        self.app.runner.run(task, name="Test", on_success=done)

    def test_selected(self) -> None:
        rows = self.stores.selected_rows()
        if rows:
            self._test([rows[0]["_id"]])
        else:
            self.status.show("Select a store.", "warn")

    def test_all(self) -> None:
        self._test([s["id"] for s in self.app.store.status()])

    def retry(self) -> None:
        def task(ctx):
            return self.app.store.retry_queue()

        def done(res):
            done_n, left = res
            if self.winfo_exists():
                self.refresh()
                self.status.show(f"{done_n} copied, {left} waiting", "ok" if not left else "warn")
            self.app.refresh_banner()

        self.app.runner.run(task, name="Sync", on_success=done)

    def discard(self) -> None:
        rows = self.stores.selected_rows()
        if not rows:
            self.status.show("Select a store.", "warn")
            return
        bid = rows[0]["_id"]
        n = len(self.app.store.queue.pending(bid))
        if not n:
            self.status.show("Nothing waiting.", "warn")
            return
        if not messagebox.askyesno("Discard", f"Discard {n} change(s) for {rows[0]['label']}?", parent=self):
            return
        self.app.store.queue.drop_backend(bid)
        self.refresh()
        self.app.refresh_banner()

    def open_settings(self) -> None:
        self.app.open("settings:storage")
        self.destroy()


def open_status(app) -> None:
    StatusWindow(app)


# ============================================================================ copy / import
def push_dialog(app) -> None:
    store = app.store
    mirrors = store.mirrors
    if not mirrors:
        messagebox.showinfo("Push", "No mirror.", parent=app)
        return
    labels = {b.label: b.id for b in mirrors}
    pick = choose(app, "Mirror", list(labels), "Push")
    if not pick:
        return
    if not messagebox.askyesno("Push", f"Replace {pick} with {store.primary.label}?", parent=app):
        return
    bid = labels[pick]

    def task(ctx):
        return store.push_all(bid, progress=lambda i, n, label: ctx.progress(i, n, label))

    def done(counts):
        app.refresh_banner()
        messagebox.showinfo("Push", f"Copied {sum(counts.values())} records.", parent=app)

    app.runner.run(task, name="Push", on_success=done,
                   on_error=lambda e: messagebox.showerror("Push", str(e), parent=app))


FILE_SOURCES = {"Excel...": "excel", "CSV...": "csv", "SQLite...": "sqlite"}


def pull_dialog(app) -> None:
    store = app.store
    others = {b.label: b.id for b in store.mirrors}
    options = list(others) + list(FILE_SOURCES)
    pick = choose(app, "Source", options, "Pull")
    if not pick:
        return
    if pick in others:
        bid = others[pick]
        if not messagebox.askyesno("Pull", f"Copy every record from {pick} to {store.primary.label}?", parent=app):
            return

        def task(ctx):
            return store.pull_all(bid, progress=lambda i, n, label: ctx.progress(i, n, label))
    else:
        spec = _file_spec(app, FILE_SOURCES[pick])
        if spec is None:
            return

        def task(ctx):
            return import_from_spec(store, spec, app.cfg, ctx)

    def done(counts):
        app.refresh_current()
        messagebox.showinfo("Pull", f"Imported {sum(counts.values())} records.", parent=app)

    app.runner.run(task, name="Pull", on_success=done,
                   on_error=lambda e: messagebox.showerror("Pull", str(e), parent=app))


def _file_spec(app, kind: str) -> dict | None:
    if kind == "excel":
        p = filedialog.askopenfilename(parent=app, filetypes=[("Excel workbook", "*.xlsx *.xlsm")])
        return {"id": "_import", "kind": "excel", "path": p} if p else None
    if kind == "csv":
        p = filedialog.askdirectory(parent=app)
        return {"id": "_import", "kind": "csv", "folder": p} if p else None
    p = filedialog.askopenfilename(parent=app, filetypes=[("SQLite database", "*.db *.sqlite"), ("All files", "*.*")])
    return {"id": "_import", "kind": "sql", "dialect": "sqlite", "path": p} if p else None


def import_from_spec(store, spec: dict, cfg, ctx=None) -> dict[str, int]:
    """Copy every app table found in a file-based store (not configured as a mirror) into the primary."""
    src = make_backend(spec, cfg)
    out: dict[str, int] = {}
    try:
        names = [n for n in TABLES if n != "audit_log"]
        for i, name in enumerate(names):
            t = TABLES[name]
            if ctx:
                ctx.check_cancelled()
                ctx.progress(i, len(names), t.label)
            try:
                raw = src.all_rows(t)
            except Exception:  # noqa: BLE001 - table not in that file
                continue
            rows = [codec.decode_row(t, r) for r in raw if r.get("id")]
            if not rows:
                continue
            have = {r["id"] for r in store.list(name, include_voided=True)}
            for r in rows:
                if r["id"] in have:   # same record imported before: refresh it
                    store.update(name, r["id"], {k: v for k, v in r.items() if k not in ("id", "created_at")},
                                 undoable=False)
            new = [r for r in rows if r["id"] not in have]
            if new:
                store.insert_many(name, new, undoable=False)
            out[name] = len(rows)
    finally:
        src.close()
    return out


# ============================================================================ restore
def backups_root(app) -> Path:
    root = Path(app.cfg.get("backup.folder") or (DATA_DIR / "backups"))
    return root if root.is_absolute() else HOME_DIR / root


def restore_plan(store, folder: Path) -> list[tuple[Path, Path]]:
    """(backup file, file to overwrite) pairs for every backend id found in the backup folder."""
    plan = []
    for sub in sorted(p for p in folder.iterdir() if p.is_dir()):
        b = store.backends.get(sub.name)
        if b is None:
            continue
        for f in sorted(sub.iterdir()):
            if not f.is_file():
                continue
            if getattr(b, "dialect", None) == "sqlite":
                plan.append((f, b.sqlite_path()))
            elif hasattr(b, "path") and getattr(b, "kind", "") == "excel":
                plan.append((f, b.path))
            elif hasattr(b, "folder"):
                plan.append((f, Path(b.folder) / f.name))
    return plan


def apply_restore(store, plan: list[tuple[Path, Path]]) -> int:
    store.close()
    n = 0
    try:
        for src, dest in plan:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.suffix == ".db":
                for extra in (dest.with_name(dest.name + "-wal"), dest.with_name(dest.name + "-shm")):
                    if extra.exists():
                        extra.unlink()
            shutil.copy2(src, dest)
            n += 1
    finally:
        store.reload()
    return n


def restore_backup(app) -> None:
    root = backups_root(app)
    folder = filedialog.askdirectory(parent=app, title="Backup",
                                     initialdir=str(root) if root.exists() else None)
    if not folder:
        return
    folder = Path(folder)
    plan = restore_plan(app.store, folder)
    if not plan:
        messagebox.showerror("Restore", "No matching backup.", parent=app)
        return
    lines = "\n".join(f"  {dest}" for _src, dest in plan[:15]) + ("\n  ..." if len(plan) > 15 else "")
    if not messagebox.askyesno("Restore", f"Restore {folder.name}?\n\n{lines}", parent=app):
        return
    if app.runner.running_names:
        messagebox.showwarning("Restore", "Tasks are running.", parent=app)
        return
    import tempfile
    staging = Path(tempfile.mkdtemp(prefix="finance_restore_"))
    try:
        # copy the chosen backup aside first: the safety backup below may prune the oldest backup folders
        copy = staging / folder.name
        shutil.copytree(folder, copy)
        plan = restore_plan(app.store, copy)
        app.store.backup("before-restore")
        n = apply_restore(app.store, plan)
    except Exception as e:  # noqa: BLE001
        messagebox.showerror("Restore", str(e), parent=app)
        return
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    from ..core import accounts
    accounts.invalidate()
    app.refresh_banner()
    app.refresh_current()
    messagebox.showinfo("Restore", f"Restored {n} file(s).", parent=app)
