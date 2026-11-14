"""Convert values between Python and the plain form every backend stores.

Stored form: text -> str, int/money -> int, float -> float, bool -> 0/1, date -> 'YYYY-MM-DD',
datetime -> 'YYYY-MM-DDTHH:MM:SS', json -> JSON text. Missing values are None.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import uuid
from decimal import Decimal
from typing import Any

from .schema import Table

_TRUE = {"1", "true", "yes", "y", "oui", "x", "on", "t"}
_FALSE = {"0", "false", "no", "n", "non", "off", "f", ""}


def new_id() -> str:
    return uuid.uuid4().hex


def now_iso() -> str:
    return dt.datetime.now().replace(microsecond=0).isoformat()


def today_iso() -> str:
    return dt.date.today().isoformat()


def _to_int(v: Any) -> int | None:
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int,)):
        return v
    if isinstance(v, (float, Decimal)):
        return int(round(float(v)))
    s = str(v).strip().replace(" ", "").replace("\xa0", "")
    neg = s.startswith("-") or (s.startswith("(") and s.endswith(")"))
    digits = re.sub(r"[^\d.]", "", s.replace(",", ""))
    if not digits or digits == ".":
        raise ValueError(f"'{v}' is not a whole number")
    n = int(round(float(digits)))
    return -n if neg else n


def _to_bool(v: Any) -> bool | None:
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    s = str(v).strip().lower()
    if s in _TRUE:
        return True
    if s in _FALSE:
        return False
    raise ValueError(f"'{v}' is not yes/no")


def _to_date(v: Any) -> str | None:
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%Y/%m/%d", "%d %b %Y", "%d %B %Y"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    try:  # ISO timestamp -> date
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        raise ValueError(f"'{v}' is not a date (use dd/mm/yyyy)") from None


def _to_datetime(v: Any) -> str | None:
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return v.replace(microsecond=0, tzinfo=None).isoformat()
    if isinstance(v, dt.date):
        return dt.datetime(v.year, v.month, v.day).isoformat()
    s = str(v).strip()
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        if d.tzinfo is not None:
            d = d.astimezone().replace(tzinfo=None)
        return d.replace(microsecond=0).isoformat()
    except ValueError:
        pass
    for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y", "%Y-%m-%d %H:%M"):
        try:
            return dt.datetime.strptime(s, fmt).isoformat()
        except ValueError:
            continue
    raise ValueError(f"'{v}' is not a date/time")


def encode_value(ctype: str, v: Any) -> Any:
    """Python value -> stored value. Raises ValueError for bad input."""
    if ctype in ("int", "money"):
        return _to_int(v)
    if ctype == "float":
        if v is None or v == "":
            return None
        return float(str(v).replace(",", "").strip()) if not isinstance(v, (int, float)) else float(v)
    if ctype == "bool":
        b = _to_bool(v)
        return None if b is None else int(b)
    if ctype == "date":
        return _to_date(v)
    if ctype == "datetime":
        return _to_datetime(v)
    if ctype == "json":
        if v is None or v == "":
            return None
        if isinstance(v, str):
            json.loads(v)  # validate
            return v
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"), default=str)
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v)


def decode_value(ctype: str, v: Any) -> Any:
    """Stored value (possibly typed oddly by Excel/CSV/Mongo) -> Python value. Never raises."""
    try:
        if v is None:
            return None
        if ctype in ("int", "money"):
            return _to_int(v)
        if ctype == "float":
            return None if v == "" else float(v)
        if ctype == "bool":
            return _to_bool(v)
        if ctype == "date":
            return _to_date(v)
        if ctype == "datetime":
            return _to_datetime(v)
        if ctype == "json":
            if v == "":
                return None
            return json.loads(v) if isinstance(v, str) else v
        if isinstance(v, float) and v.is_integer():
            v = int(v)
        return v if isinstance(v, str) else str(v)
    except (ValueError, TypeError):
        return v


def encode_row(t: Table, row: dict, partial: bool = False) -> dict:
    """Validate + encode. ``partial`` = only the keys present (for updates)."""
    out: dict = {}
    for col in t.all_columns:
        if partial and col.name not in row:
            continue
        try:
            out[col.name] = encode_value(col.type, row.get(col.name))
        except (ValueError, TypeError) as e:
            raise ValueError(f"{t.label} - {col.title}: {e}") from None
        if col.type == "choice" and out[col.name] and col.choices and out[col.name] not in col.choices:
            raise ValueError(f"{t.label} - {col.title}: '{out[col.name]}' must be one of {', '.join(col.choices)}")
    return out


def decode_row(t: Table, row: dict) -> dict:
    out = {}
    for col in t.all_columns:
        out[col.name] = decode_value(col.type, row.get(col.name))
    return out


def check_required(t: Table, row: dict) -> None:
    missing = [c.title for c in t.columns if c.required and (row.get(c.name) is None or row.get(c.name) == "")]
    if missing:
        raise ValueError(f"{t.label}: please fill in {', '.join(missing)}")
