"""MongoDB / Atlas backend: one collection per table, ``_id`` = the record id.

spec: {"kind": "mongodb", "database": "finance_app", "prefix": ""}
The connection string is a secret: storage.<id>.uri
"""
from __future__ import annotations

import re
import threading
from typing import Any

from ..schema import Table
from .base import Backend, BackendError


def _from_doc(doc: dict) -> dict:
    row = {k: v for k, v in doc.items() if k != "_id"}
    row["id"] = str(doc.get("_id"))
    return row


def _to_doc(row: dict) -> dict:
    doc = {k: v for k, v in row.items() if k != "id"}
    doc["_id"] = row["id"]
    return doc


class MongoBackend(Backend):
    kind = "mongodb"
    kind_label = "MongoDB"

    def __init__(self, spec: dict, cfg, client: Any = None):
        super().__init__(spec, cfg)
        self.database = (spec.get("database") or "finance_app").strip()
        self.prefix = re.sub(r"[^A-Za-z0-9_]", "", spec.get("prefix") or "")
        self._client = client
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ connection
    def uri(self) -> str:
        return (self.secret("uri") or self.spec.get("uri") or "").strip()

    @property
    def client(self):
        with self._lock:
            if self._client is None:
                uri = self.uri()
                if not uri:
                    raise BackendError(f"{self.label}: enter the MongoDB connection string (URI).")
                try:
                    from pymongo import MongoClient
                except ImportError as e:
                    raise BackendError("pymongo is not installed.") from e
                try:
                    self._client = MongoClient(uri, serverSelectionTimeoutMS=8000)
                except Exception as e:  # noqa: BLE001 - bad URI
                    raise BackendError(f"{self.label}: {e}") from e
            return self._client

    def _col(self, t: Table):
        return self.client[self.database][f"{self.prefix}{t.name}"]

    def _wrap(self, fn, *args):
        try:
            return fn(*args)
        except BackendError:
            raise
        except Exception as e:  # noqa: BLE001 - network / auth problems
            raise BackendError(f"{self.label}: {e}") from e

    def close(self) -> None:
        with self._lock:
            if self._client is not None and hasattr(self._client, "close"):
                try:
                    self._client.close()
                except Exception:  # noqa: BLE001
                    pass
            self._client = None

    # ------------------------------------------------------------------ Backend API
    def test(self) -> str:
        def go():
            self.client.admin.command("ping")
            return f"Connected (MongoDB database {self.database})"
        return self._wrap(go)

    def ensure_table(self, t: Table) -> None:
        pass  # collections are created on first write; new fields need no migration

    def all_rows(self, t: Table) -> list[dict]:
        return self._wrap(lambda: [_from_doc(d) for d in self._col(t).find({})])

    def find(self, t: Table, where: dict[str, Any]) -> list[dict]:
        q = {("_id" if k == "id" else k): v for k, v in where.items()}
        return self._wrap(lambda: [_from_doc(d) for d in self._col(t).find(q)])

    def get(self, t: Table, row_id: str) -> dict | None:
        doc = self._wrap(lambda: self._col(t).find_one({"_id": row_id}))
        return _from_doc(doc) if doc else None

    def count(self, t: Table) -> int:
        return self._wrap(lambda: int(self._col(t).count_documents({})))

    def insert(self, t: Table, row: dict) -> None:
        self._wrap(lambda: self._col(t).insert_one(_to_doc(row)))

    def update(self, t: Table, row_id: str, changes: dict) -> None:
        if not changes:
            return
        ch = {k: v for k, v in changes.items() if k != "id"}
        self._wrap(lambda: self._col(t).update_one({"_id": row_id}, {"$set": ch}))

    def delete(self, t: Table, row_id: str) -> None:
        self._wrap(lambda: self._col(t).delete_one({"_id": row_id}))

    def upsert_many(self, t: Table, rows: list[dict]) -> None:
        if not rows:
            return

        def go():
            col = self._col(t)
            try:
                from pymongo import ReplaceOne
                col.bulk_write([ReplaceOne({"_id": r["id"]}, _to_doc(r), upsert=True) for r in rows], ordered=False)
            except (ImportError, NotImplementedError, TypeError):
                for r in rows:
                    col.replace_one({"_id": r["id"]}, _to_doc(r), upsert=True)
        self._wrap(go)

    def delete_all(self, t: Table) -> None:
        self._wrap(lambda: self._col(t).delete_many({}))

    def replace_all(self, t: Table, rows: list[dict]) -> None:
        def go():
            col = self._col(t)
            col.delete_many({})
            if rows:
                col.insert_many([_to_doc(r) for r in rows])
        self._wrap(go)

    def describe(self) -> str:
        return f"{self.label}: database {self.database}"
