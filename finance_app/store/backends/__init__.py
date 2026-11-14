"""Backend registry. ``make_backend(spec, cfg)`` builds a backend from its settings dict."""
from __future__ import annotations

import importlib

from .base import Backend, BackendError

# kind -> (module, class, label shown to the user)
KINDS: dict[str, tuple[str, str, str]] = {
    "sql": ("sql", "SQLBackend", "SQL database (SQLite, MySQL, PostgreSQL, SQL Server, Oracle...)"),
    "excel": ("excel", "ExcelBackend", "Excel workbook (one sheet per table)"),
    "csv": ("csv_folder", "CSVBackend", "CSV files (one file per table)"),
    "mongodb": ("mongodb", "MongoBackend", "MongoDB / Atlas"),
    "gsheets": ("gsheets", "GoogleSheetsBackend", "Google Sheets (one tab per table)"),
    "dynamodb": ("dynamodb", "DynamoBackend", "AWS DynamoDB"),
}


def make_backend(spec: dict, cfg) -> Backend:
    kind = spec.get("kind", "sql")
    if kind not in KINDS:
        raise BackendError(f"Unknown storage type '{kind}'")
    module, cls, _label = KINDS[kind]
    try:
        mod = importlib.import_module(f"{__name__}.{module}")
    except ModuleNotFoundError as e:
        raise BackendError(f"Storage type '{kind}' is not available: {e}") from e
    return getattr(mod, cls)(spec, cfg)


__all__ = ["Backend", "BackendError", "KINDS", "make_backend"]
