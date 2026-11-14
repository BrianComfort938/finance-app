"""AWS DynamoDB backend: one DynamoDB table per app table (partition key ``id``).

spec: {"kind": "dynamodb", "region": "eu-north-1", "prefix": "finance_app_"}
Credentials come from the usual AWS sign-in on this computer (run ``aws login`` / ``aws configure``).
Missing tables are created on demand (pay-per-request billing).
"""
from __future__ import annotations

import re
import threading
from decimal import Decimal
from typing import Any

from ..schema import Table
from .base import Backend, BackendError


def to_dynamo(v: Any) -> Any:
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, float):
        return Decimal(str(v))
    return v


def from_dynamo(v: Any) -> Any:
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    return v


def _item(row: dict) -> dict:
    """Stored row -> DynamoDB item (None values are left out)."""
    return {k: to_dynamo(v) for k, v in row.items() if v is not None}


def _row(item: dict) -> dict:
    return {k: from_dynamo(v) for k, v in item.items()}


def _is_not_found(e: Exception) -> bool:
    code = getattr(e, "response", {}).get("Error", {}).get("Code", "") if hasattr(e, "response") else ""
    return code == "ResourceNotFoundException"


class DynamoBackend(Backend):
    kind = "dynamodb"
    kind_label = "AWS DynamoDB"

    def __init__(self, spec: dict, cfg, resource: Any = None):
        super().__init__(spec, cfg)
        self.region = (spec.get("region") or (cfg.get("aws.region") if cfg is not None else "") or "eu-north-1").strip()
        self.prefix = re.sub(r"[^A-Za-z0-9_.-]", "", spec.get("prefix") or "finance_app_")
        self._resource = resource
        self._lock = threading.RLock()
        self._ready: set[str] = set()

    @property
    def resource(self):
        with self._lock:
            if self._resource is None:
                try:
                    import boto3
                except ImportError as e:
                    raise BackendError("boto3 is not installed.") from e
                try:
                    self._resource = boto3.resource("dynamodb", region_name=self.region)
                except Exception as e:  # noqa: BLE001
                    raise BackendError(f"{self.label}: {e}") from e
            return self._resource

    def _name(self, t: Table) -> str:
        return f"{self.prefix}{t.name}"

    def _table(self, t: Table):
        return self.resource.Table(self._name(t))

    def _wrap(self, fn, *args):
        try:
            return fn(*args)
        except BackendError:
            raise
        except Exception as e:  # noqa: BLE001 - credentials, network, throttling
            msg = str(e)
            if "credentials" in msg.lower() or "token" in msg.lower():
                msg += " - sign in to AWS on this computer first (aws login)."
            raise BackendError(f"{self.label}: {msg}") from e

    # ------------------------------------------------------------------ Backend API
    def test(self) -> str:
        self._wrap(lambda: self.resource.meta.client.list_tables(Limit=1))
        return f"Connected (DynamoDB {self.region}, tables named {self.prefix}...)"

    def ensure_table(self, t: Table) -> None:
        if t.name in self._ready:
            return

        def go():
            table = self._table(t)
            try:
                table.load()
            except Exception as e:  # noqa: BLE001
                if not _is_not_found(e):
                    raise
                table = self.resource.create_table(
                    TableName=self._name(t),
                    KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
                    AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
                    BillingMode="PAY_PER_REQUEST")
                table.wait_until_exists()
            self._ready.add(t.name)
        self._wrap(go)

    def all_rows(self, t: Table) -> list[dict]:
        def go():
            table = self._table(t)
            out, kw = [], {}
            while True:
                res = table.scan(**kw)
                out.extend(_row(i) for i in res.get("Items", []))
                if not res.get("LastEvaluatedKey"):
                    return out
                kw["ExclusiveStartKey"] = res["LastEvaluatedKey"]
        return self._wrap(go)

    def get(self, t: Table, row_id: str) -> dict | None:
        res = self._wrap(lambda: self._table(t).get_item(Key={"id": row_id}))
        item = res.get("Item")
        return _row(item) if item else None

    def insert(self, t: Table, row: dict) -> None:
        self._wrap(lambda: self._table(t).put_item(Item=_item(row)))

    def update(self, t: Table, row_id: str, changes: dict) -> None:
        if not changes:
            return

        def go():
            current = self.get(t, row_id)
            if current is None:
                return
            current.update(changes)
            self._table(t).put_item(Item=_item(current))
        self._wrap(go)

    def delete(self, t: Table, row_id: str) -> None:
        self._wrap(lambda: self._table(t).delete_item(Key={"id": row_id}))

    def upsert_many(self, t: Table, rows: list[dict]) -> None:
        if not rows:
            return

        def go():  # the Store always passes complete rows, so a put replaces the whole item
            with self._table(t).batch_writer() as bw:
                for r in rows:
                    bw.put_item(Item=_item(r))
        self._wrap(go)

    def delete_all(self, t: Table) -> None:
        def go():
            table = self._table(t)
            ids = [r["id"] for r in self.all_rows(t)]
            with table.batch_writer() as bw:
                for i in ids:
                    bw.delete_item(Key={"id": i})
        self._wrap(go)

    def replace_all(self, t: Table, rows: list[dict]) -> None:
        def go():
            table = self._table(t)
            keep = {r["id"] for r in rows}
            old = [r["id"] for r in self.all_rows(t) if r["id"] not in keep]
            with table.batch_writer() as bw:
                for i in old:
                    bw.delete_item(Key={"id": i})
                for r in rows:
                    bw.put_item(Item=_item(r))
        self._wrap(go)

    def describe(self) -> str:
        return f"{self.label}: {self.region} / {self.prefix}*"
