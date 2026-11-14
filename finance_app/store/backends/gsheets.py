"""Google Sheets backend: one tab per table in one spreadsheet, header row = column names.

spec: {"kind": "gsheets", "spreadsheet_id": "<id from the sheet URL>"}
Sign-in uses the Google credentials.json from Settings (google.credentials_file); the token is kept
in its own file (token_sheets.pkl next to the credentials) so it does not clash with other sign-ins.

Values are written RAW (so meter numbers like 044927342000 stay text). Inserts append a row; any
other change rewrites that tab. Reads are cached for a few seconds to save API calls.
"""
from __future__ import annotations

import pickle
import threading
import time
from pathlib import Path
from typing import Any

from ..schema import Table
from .base import Backend, BackendError

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
CACHE_SECONDS = 15


def _col_letter(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s or "A"


def sheets_service(cfg):
    """Authorised Google Sheets API service (opens a browser the first time)."""
    try:
        from google.auth.transport.requests import Request
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError as e:
        raise BackendError("The Google API packages are not installed.") from e
    cred_file = cfg.resolve_path("google.credentials_file")
    if not cred_file.exists():
        raise BackendError(f"Google credentials file not found: {cred_file}. Set it in Settings -> Cloud.")
    token_file = Path(cred_file).with_name("token_sheets.pkl")
    creds = None
    if token_file.exists():
        try:
            with open(token_file, "rb") as f:
                creds = pickle.load(f)
        except Exception:  # noqa: BLE001 - corrupt token: sign in again
            creds = None
    if creds and getattr(creds, "expired", False) and getattr(creds, "refresh_token", None):
        try:
            creds.refresh(Request())
        except Exception:  # noqa: BLE001
            creds = None
    if not creds or not getattr(creds, "valid", False):
        flow = InstalledAppFlow.from_client_secrets_file(str(cred_file), SCOPES)
        creds = flow.run_local_server(port=0)
        with open(token_file, "wb") as f:
            pickle.dump(creds, f)
    return build("sheets", "v4", credentials=creds, cache_discovery=False)


class GoogleSheetsBackend(Backend):
    kind = "gsheets"
    kind_label = "Google Sheets"

    def __init__(self, spec: dict, cfg, service: Any = None):
        super().__init__(spec, cfg)
        self.spreadsheet_id = (spec.get("spreadsheet_id") or "").strip()
        self._service = service
        self._lock = threading.RLock()
        self._tabs: set[str] | None = None
        self._cache: dict[str, tuple[float, list[str], list[dict]]] = {}

    # ------------------------------------------------------------------ API plumbing
    @property
    def service(self):
        with self._lock:
            if self._service is None:
                if not self.spreadsheet_id:
                    raise BackendError(f"{self.label}: enter the spreadsheet ID.")
                self._service = sheets_service(self.cfg)
            return self._service

    def _call(self, request):
        try:
            return request.execute()
        except BackendError:
            raise
        except Exception as e:  # noqa: BLE001 - HttpError, network
            raise BackendError(f"{self.label}: {e}") from e

    def _tab_names(self, refresh: bool = False) -> set[str]:
        if self._tabs is None or refresh:
            meta = self._call(self.service.spreadsheets().get(
                spreadsheetId=self.spreadsheet_id, fields="sheets.properties.title"))
            self._tabs = {s["properties"]["title"] for s in meta.get("sheets", [])}
        return self._tabs

    def _tab(self, t: Table) -> str:
        return t.name[:100]

    def _range(self, t: Table, cell: str = "A1") -> str:
        return f"'{self._tab(t)}'!{cell}"

    def _read(self, t: Table, force: bool = False) -> tuple[list[str], list[dict]]:
        hit = self._cache.get(t.name)
        if hit and not force and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1], hit[2]
        if self._tab(t) not in self._tab_names():
            return [], []
        res = self._call(self.service.spreadsheets().values().get(
            spreadsheetId=self.spreadsheet_id, range=f"'{self._tab(t)}'", valueRenderOption="UNFORMATTED_VALUE"))
        values = res.get("values", [])
        header = [str(h).strip() for h in (values[0] if values else [])]
        rows = []
        for vals in values[1:]:
            row = {header[i]: (None if vals[i] == "" else vals[i]) for i in range(min(len(header), len(vals)))
                   if header[i]}
            if row.get("id") in (None, ""):
                continue
            row["id"] = str(row["id"])
            rows.append(row)
        self._cache[t.name] = (time.time(), header, rows)
        return header, rows

    def _header_for(self, t: Table, have: list[str]) -> list[str]:
        return [h for h in have if h] + [c for c in t.column_names if c not in have]

    def _rewrite(self, t: Table, rows: list[dict], header: list[str] | None = None) -> None:
        have, _ = self._read(t)
        header = header or self._header_for(t, have)
        values = [header] + [["" if r.get(h) is None else r.get(h) for h in header] for r in rows]
        self._call(self.service.spreadsheets().values().clear(
            spreadsheetId=self.spreadsheet_id, range=f"'{self._tab(t)}'", body={}))
        self._call(self.service.spreadsheets().values().update(
            spreadsheetId=self.spreadsheet_id, range=self._range(t), valueInputOption="RAW",
            body={"values": values}))
        self._cache[t.name] = (time.time(), list(header), [dict(r) for r in rows])

    # ------------------------------------------------------------------ Backend API
    def test(self) -> str:
        with self._lock:
            meta = self._call(self.service.spreadsheets().get(
                spreadsheetId=self.spreadsheet_id, fields="properties.title"))
        return f"Connected (Google Sheet '{meta.get('properties', {}).get('title', self.spreadsheet_id)}')"

    def ensure_table(self, t: Table) -> None:
        with self._lock:
            if self._tab(t) not in self._tab_names():
                self._call(self.service.spreadsheets().batchUpdate(
                    spreadsheetId=self.spreadsheet_id,
                    body={"requests": [{"addSheet": {"properties": {"title": self._tab(t)}}}]}))
                self._tab_names(refresh=True)
                self._rewrite(t, [], list(t.column_names))
                return
            header, rows = self._read(t, force=True)
            if any(c not in header for c in t.column_names):
                self._rewrite(t, rows)

    def all_rows(self, t: Table) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._read(t)[1]]

    def count(self, t: Table) -> int:
        with self._lock:
            return len(self._read(t)[1])

    def insert(self, t: Table, row: dict) -> None:
        with self._lock:
            header, rows = self._read(t, force=True)
            if any(r["id"] == row["id"] for r in rows):
                raise BackendError(f"{t.name}: id {row['id']} already exists")
            if not header or any(c not in header for c in row):
                self._rewrite(t, rows + [dict(row)])
                return
            self._call(self.service.spreadsheets().values().append(
                spreadsheetId=self.spreadsheet_id, range=self._range(t), valueInputOption="RAW",
                insertDataOption="INSERT_ROWS",
                body={"values": [["" if row.get(h) is None else row.get(h) for h in header]]}))
            self._cache[t.name] = (time.time(), header, rows + [dict(row)])

    def update(self, t: Table, row_id: str, changes: dict) -> None:
        if not changes:
            return
        with self._lock:
            header, rows = self._read(t, force=True)
            rows = [dict(r) for r in rows]
            hit = next((i for i, r in enumerate(rows) if r["id"] == row_id), None)
            if hit is None:
                return
            rows[hit].update(changes)
            if all(k in header for k in changes):
                line = hit + 2  # header is row 1
                self._call(self.service.spreadsheets().values().update(
                    spreadsheetId=self.spreadsheet_id,
                    range=self._range(t, f"A{line}:{_col_letter(len(header))}{line}"), valueInputOption="RAW",
                    body={"values": [["" if rows[hit].get(h) is None else rows[hit].get(h) for h in header]]}))
                self._cache[t.name] = (time.time(), header, rows)
            else:
                self._rewrite(t, rows)

    def delete(self, t: Table, row_id: str) -> None:
        with self._lock:
            _, rows = self._read(t, force=True)
            self._rewrite(t, [r for r in rows if r["id"] != row_id])

    def upsert_many(self, t: Table, rows: list[dict]) -> None:
        if not rows:
            return
        with self._lock:
            _, current = self._read(t, force=True)
            current = [dict(r) for r in current]
            index = {r["id"]: i for i, r in enumerate(current)}
            for r in rows:
                if r["id"] in index:
                    current[index[r["id"]]].update(r)
                else:
                    index[r["id"]] = len(current)
                    current.append(dict(r))
            self._rewrite(t, current)

    def delete_all(self, t: Table) -> None:
        with self._lock:
            self._rewrite(t, [])

    def replace_all(self, t: Table, rows: list[dict]) -> None:
        with self._lock:
            self._rewrite(t, [dict(r) for r in rows])

    def describe(self) -> str:
        return f"{self.label}: {self.spreadsheet_id}"
