"""In-memory stand-ins for the Google Sheets API and DynamoDB (no network in tests)."""
from __future__ import annotations

import copy
import re


# ----------------------------------------------------------------------------- Google Sheets
class _Req:
    def __init__(self, fn):
        self.fn = fn

    def execute(self):
        return self.fn()


def _tab_of(rng: str) -> str:
    m = re.match(r"^'(.+?)'(?:!(.*))?$", rng)
    return m.group(1) if m else rng.split("!")[0]


def _cell_row(rng: str) -> int | None:
    m = re.search(r"!A(\d+)", rng)
    return int(m.group(1)) if m else None


class FakeSheets:
    """Mimics service.spreadsheets().get/batchUpdate/values().get/update/append/clear."""

    def __init__(self, title: str = "Finance records"):
        self.title = title
        self.tabs: dict[str, list[list]] = {}
        self.calls = 0

    def spreadsheets(self):
        return self

    def values(self):
        return _Values(self)

    def get(self, spreadsheetId, fields=""):
        self.calls += 1
        return _Req(lambda: {"properties": {"title": self.title},
                             "sheets": [{"properties": {"title": t}} for t in self.tabs]})

    def batchUpdate(self, spreadsheetId, body):
        def go():
            for req in body["requests"]:
                title = req["addSheet"]["properties"]["title"]
                self.tabs.setdefault(title, [])
            return {}
        self.calls += 1
        return _Req(go)


class _Values:
    def __init__(self, sheets: FakeSheets):
        self.s = sheets

    def get(self, spreadsheetId, range, valueRenderOption=None):
        self.s.calls += 1
        return _Req(lambda: {"values": copy.deepcopy(self.s.tabs.get(_tab_of(range), []))})

    def clear(self, spreadsheetId, range, body):
        def go():
            self.s.tabs[_tab_of(range)] = []
            return {}
        self.s.calls += 1
        return _Req(go)

    def update(self, spreadsheetId, range, valueInputOption, body):
        def go():
            tab = self.s.tabs.setdefault(_tab_of(range), [])
            start = (_cell_row(range) or 1) - 1
            for i, row in enumerate(body["values"]):
                while len(tab) <= start + i:
                    tab.append([])
                tab[start + i] = list(row)
            return {}
        self.s.calls += 1
        return _Req(go)

    def append(self, spreadsheetId, range, valueInputOption, insertDataOption, body):
        def go():
            self.s.tabs.setdefault(_tab_of(range), []).extend(list(r) for r in body["values"])
            return {}
        self.s.calls += 1
        return _Req(go)


# ----------------------------------------------------------------------------- DynamoDB
class _BatchWriter:
    def __init__(self, table):
        self.t = table

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def put_item(self, Item):
        self.t.put_item(Item=Item)

    def delete_item(self, Key):
        self.t.delete_item(Key=Key)


class FakeDynamoTable:
    def __init__(self, resource, name):
        self.resource, self.name = resource, name

    @property
    def _items(self):
        if self.name not in self.resource.tables:
            from botocore.exceptions import ClientError
            raise ClientError({"Error": {"Code": "ResourceNotFoundException", "Message": "not found"}}, "op")
        return self.resource.tables[self.name]

    def load(self):
        self._items  # noqa: B018 - raises when missing

    def wait_until_exists(self):
        pass

    def put_item(self, Item):
        from decimal import Decimal
        for v in Item.values():
            assert not isinstance(v, float), "floats must be Decimal for DynamoDB"
            assert v is None or isinstance(v, (str, int, Decimal)), f"bad type {type(v)}"
        self._items[Item["id"]] = copy.deepcopy(Item)

    def get_item(self, Key):
        item = self._items.get(Key["id"])
        return {"Item": copy.deepcopy(item)} if item else {}

    def delete_item(self, Key):
        self._items.pop(Key["id"], None)

    def scan(self, ExclusiveStartKey=None, Limit=None):
        ids = sorted(self._items)
        start = ids.index(ExclusiveStartKey["id"]) + 1 if ExclusiveStartKey else 0
        page = ids[start:start + self.resource.page_size]
        res = {"Items": [copy.deepcopy(self._items[i]) for i in page]}
        if start + self.resource.page_size < len(ids):
            res["LastEvaluatedKey"] = {"id": page[-1]}
        return res

    def batch_writer(self):
        return _BatchWriter(self)


class FakeDynamoResource:
    def __init__(self, page_size: int = 2):
        self.tables: dict[str, dict] = {}
        self.page_size = page_size     # tiny pages so pagination is exercised

        class _Client:
            def list_tables(_self, Limit=1):
                return {"TableNames": list(self.tables)[:Limit]}

        class _Meta:
            client = _Client()

        self.meta = _Meta()

    def Table(self, name):  # noqa: N802 - boto3 naming
        return FakeDynamoTable(self, name)

    def create_table(self, TableName, **kw):
        self.tables.setdefault(TableName, {})
        return FakeDynamoTable(self, TableName)
