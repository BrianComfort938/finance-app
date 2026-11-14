"""Excel workbook backend: one sheet per table, header row = column names.

spec: {"kind": "excel", "path": "data/finance_records.xlsx"}   (relative = app folder)
Put the file in a OneDrive / SharePoint synced folder to keep the records in Microsoft 365.

Reads are cached per file modification time. Every write rewrites the workbook atomically
(temp file + replace) and keeps any extra sheets the user added. If the workbook is open in
Excel, Windows locks it: the write raises BackendError and the Store queues it for later.
"""
from __future__ import annotations

import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from ... import HOME_DIR
from ..schema import Table
from .base import Backend, BackendError


def resolve(path: str | os.PathLike | None, default: str) -> Path:
    p = Path(os.path.expandvars(str(path or default)))
    return p if p.is_absolute() else HOME_DIR / p


def _clean(v: Any) -> Any:
    """Make a stored value safe for a cell (openpyxl rejects some control characters)."""
    if isinstance(v, str):
        return "".join(ch for ch in v if ch in "\t\n\r" or ord(ch) >= 32)
    return v


class ExcelBackend(Backend):
    kind = "excel"
    kind_label = "Excel workbook"

    def __init__(self, spec: dict, cfg):
        super().__init__(spec, cfg)
        self.path = resolve(spec.get("path"), "data/finance_records.xlsx")
        if self.path.suffix.lower() not in (".xlsx", ".xlsm"):
            self.path = self.path.with_suffix(".xlsx")
        self._lock = threading.RLock()
        self._cache: dict[str, list[dict]] = {}
        self._headers: dict[str, list[str]] = {}
        self._mtime: float | None = None

    # ------------------------------------------------------------------ file access
    def _sheet(self, t: Table) -> str:
        return t.name[:31]

    def _load(self) -> None:
        """(Re)read every sheet if the file changed since the last read."""
        if not self.path.exists():
            self._cache, self._headers, self._mtime = {}, {}, None
            return
        mtime = self.path.stat().st_mtime
        if self._mtime == mtime:
            return
        from openpyxl import load_workbook
        try:
            wb = load_workbook(self.path, read_only=True, data_only=True)
        except PermissionError as e:
            raise BackendError(f"Cannot read {self.path.name}: {e}") from e
        except Exception as e:  # noqa: BLE001 - corrupt / not a workbook
            raise BackendError(f"{self.path.name} is not a readable Excel workbook: {e}") from e
        cache: dict[str, list[dict]] = {}
        headers: dict[str, list[str]] = {}
        try:
            for ws in wb.worksheets:
                it = ws.iter_rows(values_only=True)
                head = [str(h).strip() if h is not None else "" for h in next(it, ())]
                rows = []
                for vals in it:
                    if not vals or all(v in (None, "") for v in vals):
                        continue
                    row = {head[i]: vals[i] for i in range(min(len(head), len(vals))) if head[i]}
                    if row.get("id") in (None, ""):
                        continue
                    row["id"] = str(row["id"])
                    rows.append(row)
                cache[ws.title] = rows
                headers[ws.title] = [h for h in head if h]
        finally:
            wb.close()
        self._cache, self._headers, self._mtime = cache, headers, mtime

    def _save(self, sheets: dict[str, tuple[list[str], list[dict]]]) -> None:
        """Rewrite the given sheets (name -> (header, rows)), keep the others, replace the file atomically."""
        from openpyxl import Workbook, load_workbook
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                wb = load_workbook(self.path)
            except PermissionError as e:
                raise self._locked(e) from e
            except Exception as e:  # noqa: BLE001
                raise BackendError(f"{self.path.name} is not a readable Excel workbook: {e}") from e
        else:
            wb = Workbook()
            wb.remove(wb.active)
        for name, (header, rows) in sheets.items():
            if name in wb.sheetnames:
                idx = wb.sheetnames.index(name)
                wb.remove(wb[name])
                ws = wb.create_sheet(name, idx)
            else:
                ws = wb.create_sheet(name)
            ws.append(header)
            for r in rows:
                ws.append([_clean(r.get(h)) for h in header])
            ws.freeze_panes = "A2"
        if not wb.sheetnames:
            wb.create_sheet("Sheet1")
        fd, tmp = tempfile.mkstemp(prefix=".~fa_", suffix=".xlsx", dir=str(self.path.parent))
        os.close(fd)
        try:
            wb.save(tmp)
            wb.close()
            os.replace(tmp, self.path)
        except PermissionError as e:
            raise self._locked(e) from e
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        for name, (header, rows) in sheets.items():
            self._cache[name] = [dict(r) for r in rows]
            self._headers[name] = list(header)
        self._mtime = self.path.stat().st_mtime

    def _locked(self, e: Exception) -> BackendError:
        return BackendError(f"Close {self.path.name} in Excel so the app can save to it ({e}).")

    def _rows(self, t: Table) -> list[dict]:
        self._load()
        return self._cache.get(self._sheet(t), [])

    def _header(self, t: Table) -> list[str]:
        have = self._headers.get(self._sheet(t), [])
        return have + [c for c in t.column_names if c not in have]

    def _write(self, t: Table, rows: list[dict]) -> None:
        self._save({self._sheet(t): (self._header(t), rows)})

    # ------------------------------------------------------------------ Backend API
    def test(self) -> str:
        with self._lock:
            self._load()
            if not self.path.exists():
                self._save({})
        return f"Ready ({self.path})"

    def ensure_table(self, t: Table) -> None:
        with self._lock:
            self._load()
            name = self._sheet(t)
            if name not in self._cache or any(c not in self._headers.get(name, []) for c in t.column_names):
                self._write(t, self._cache.get(name, []))

    def all_rows(self, t: Table) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._rows(t)]

    def count(self, t: Table) -> int:
        with self._lock:
            return len(self._rows(t))

    def insert(self, t: Table, row: dict) -> None:
        with self._lock:
            rows = list(self._rows(t))
            if any(r["id"] == row["id"] for r in rows):
                raise BackendError(f"{t.name}: id {row['id']} already exists")
            rows.append(dict(row))
            self._write(t, rows)

    def update(self, t: Table, row_id: str, changes: dict) -> None:
        if not changes:
            return
        with self._lock:
            rows = [dict(r) for r in self._rows(t)]
            for r in rows:
                if r["id"] == row_id:
                    r.update(changes)
            self._write(t, rows)

    def delete(self, t: Table, row_id: str) -> None:
        with self._lock:
            self._write(t, [r for r in self._rows(t) if r["id"] != row_id])

    def upsert_many(self, t: Table, rows: list[dict]) -> None:
        if not rows:
            return
        with self._lock:
            current = [dict(r) for r in self._rows(t)]
            index = {r["id"]: i for i, r in enumerate(current)}
            for r in rows:
                if r["id"] in index:
                    current[index[r["id"]]].update(r)
                else:
                    index[r["id"]] = len(current)
                    current.append(dict(r))
            self._write(t, current)

    def delete_all(self, t: Table) -> None:
        with self._lock:
            self._write(t, [])

    def replace_all(self, t: Table, rows: list[dict]) -> None:
        with self._lock:
            self._write(t, [dict(r) for r in rows])

    def local_files(self) -> list[Path]:
        return [self.path] if self.path.exists() else []

    def describe(self) -> str:
        return f"{self.label}: {self.path}"
