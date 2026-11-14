"""Backend interface. A backend stores *encoded* rows (see codec.py): plain str/int/float/None."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..schema import Table


class BackendError(RuntimeError):
    pass


class Backend:
    """Subclasses implement the storage. The Store manager does validation, ids, audit, mirrors."""

    kind = "base"
    kind_label = "Backend"
    supports_sql = False

    def __init__(self, spec: dict, cfg):
        self.spec = dict(spec)
        self.cfg = cfg
        self.id: str = spec["id"]
        self.label: str = spec.get("label") or f"{self.kind_label} ({self.id})"

    # -- secrets -----------------------------------------------------------------
    def secret(self, name: str = "password") -> str:
        return self.cfg.get_secret(f"storage.{self.id}.{name}") if self.cfg is not None else ""

    # -- lifecycle ---------------------------------------------------------------
    def close(self) -> None:
        pass

    def test(self) -> str:
        """Connect and return a short status line, or raise."""
        raise NotImplementedError

    def ensure_table(self, t: Table) -> None:
        raise NotImplementedError

    # -- reading -----------------------------------------------------------------
    def all_rows(self, t: Table) -> list[dict]:
        raise NotImplementedError

    def find(self, t: Table, where: dict[str, Any]) -> list[dict]:
        """Rows whose stored values equal ``where`` (compared as text). Override to push down."""
        want = {k: (None if v is None else str(v)) for k, v in where.items()}
        out = []
        for r in self.all_rows(t):
            if all((None if r.get(k) in (None, "") else str(r.get(k))) == (v if v != "" else None)
                   for k, v in want.items()):
                out.append(r)
        return out

    def get(self, t: Table, row_id: str) -> dict | None:
        rows = self.find(t, {"id": row_id})
        return rows[0] if rows else None

    def count(self, t: Table) -> int:
        return len(self.all_rows(t))

    # -- writing -----------------------------------------------------------------
    def insert(self, t: Table, row: dict) -> None:
        raise NotImplementedError

    def update(self, t: Table, row_id: str, changes: dict) -> None:
        raise NotImplementedError

    def delete(self, t: Table, row_id: str) -> None:
        raise NotImplementedError

    def upsert_many(self, t: Table, rows: list[dict]) -> None:
        """Insert or replace by id. Default: one at a time."""
        existing = {r["id"] for r in self.all_rows(t)}
        for r in rows:
            if r["id"] in existing:
                self.update(t, r["id"], {k: v for k, v in r.items() if k != "id"})
            else:
                self.insert(t, r)

    def delete_all(self, t: Table) -> None:
        for r in self.all_rows(t):
            self.delete(t, r["id"])

    def replace_all(self, t: Table, rows: list[dict]) -> None:
        """Make the table contain exactly ``rows``. Backends should make this atomic if they can."""
        self.delete_all(t)
        for r in rows:
            self.insert(t, r)

    # -- extras --------------------------------------------------------------------
    def local_files(self) -> list[Path]:
        """Files on this computer to include in backups."""
        return []

    def run_sql(self, sql: str, allow_write: bool = False) -> dict:
        raise BackendError(f"{self.kind_label} does not support SQL queries.")

    def raw_table_names(self) -> list[str]:
        return []

    def describe(self) -> str:
        return self.label
