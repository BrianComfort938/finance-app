"""CSV folder backend: one <table>.csv per table (UTF-8 with BOM so Excel opens it correctly).

spec: {"kind": "csv", "folder": "data/csv"}   (relative = app folder; a OneDrive folder works too)
"""
from __future__ import annotations

import csv
import os
import tempfile
import threading
from pathlib import Path

from ..schema import Table
from .base import Backend, BackendError
from .excel import resolve


class CSVBackend(Backend):
    kind = "csv"
    kind_label = "CSV files"

    def __init__(self, spec: dict, cfg):
        super().__init__(spec, cfg)
        self.folder = resolve(spec.get("folder"), "data/csv")
        self._lock = threading.RLock()
        self._cache: dict[str, tuple[float, list[str], list[dict]]] = {}

    def _file(self, t: Table) -> Path:
        return self.folder / f"{t.name}.csv"

    def _read(self, t: Table) -> tuple[list[str], list[dict]]:
        f = self._file(t)
        if not f.exists():
            return [], []
        mtime = f.stat().st_mtime
        hit = self._cache.get(t.name)
        if hit and hit[0] == mtime:
            return hit[1], hit[2]
        try:
            with open(f, newline="", encoding="utf-8-sig") as fh:
                reader = csv.DictReader(fh)
                header = [h for h in (reader.fieldnames or []) if h]
                rows = []
                for r in reader:
                    r = {k: v for k, v in r.items() if k}
                    if not r.get("id"):
                        continue
                    rows.append({k: (None if v == "" else v) for k, v in r.items()})
        except PermissionError as e:
            raise BackendError(f"Cannot read {f.name}: {e}") from e
        self._cache[t.name] = (mtime, header, rows)
        return header, rows

    def _write(self, t: Table, rows: list[dict], header: list[str] | None = None) -> None:
        have, _ = self._read(t)
        header = header or (have + [c for c in t.column_names if c not in have])
        self.folder.mkdir(parents=True, exist_ok=True)
        target = self._file(t)
        fd, tmp = tempfile.mkstemp(prefix=".~fa_", suffix=".csv", dir=str(self.folder))
        try:
            with os.fdopen(fd, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.DictWriter(fh, fieldnames=header, extrasaction="ignore")
                w.writeheader()
                for r in rows:
                    w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in header})
            os.replace(tmp, target)
        except PermissionError as e:
            raise BackendError(f"Close {target.name} (it is open in another program) so the app can save it ({e}).") from e
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
        self._cache[t.name] = (target.stat().st_mtime, list(header),
                               [{k: (None if r.get(k) in (None, "") else str(r.get(k))) for k in header} for r in rows])

    # ------------------------------------------------------------------ Backend API
    def test(self) -> str:
        self.folder.mkdir(parents=True, exist_ok=True)
        probe = self.folder / ".finance_app_write_test"
        try:
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as e:
            raise BackendError(f"Cannot write to {self.folder}: {e}") from e
        return f"Ready ({self.folder})"

    def ensure_table(self, t: Table) -> None:
        with self._lock:
            header, rows = self._read(t)
            if not self._file(t).exists() or any(c not in header for c in t.column_names):
                self._write(t, rows)

    def all_rows(self, t: Table) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._read(t)[1]]

    def count(self, t: Table) -> int:
        with self._lock:
            return len(self._read(t)[1])

    def insert(self, t: Table, row: dict) -> None:
        with self._lock:
            rows = list(self._read(t)[1])
            if any(r["id"] == row["id"] for r in rows):
                raise BackendError(f"{t.name}: id {row['id']} already exists")
            rows.append(dict(row))
            self._write(t, rows)

    def update(self, t: Table, row_id: str, changes: dict) -> None:
        if not changes:
            return
        with self._lock:
            rows = [dict(r) for r in self._read(t)[1]]
            for r in rows:
                if r["id"] == row_id:
                    r.update(changes)
            self._write(t, rows)

    def delete(self, t: Table, row_id: str) -> None:
        with self._lock:
            self._write(t, [r for r in self._read(t)[1] if r["id"] != row_id])

    def upsert_many(self, t: Table, rows: list[dict]) -> None:
        if not rows:
            return
        with self._lock:
            current = [dict(r) for r in self._read(t)[1]]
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
        return sorted(self.folder.glob("*.csv")) if self.folder.exists() else []

    def describe(self) -> str:
        return f"{self.label}: {self.folder}"
