"""The office's US dollars: money put in, money given out (for example to missionaries going home), what is left."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

TABLE = "usd_transactions"


def parse_usd(value: Any) -> Decimal:
    """'$1,250.50' -> 1250.50. Raises ValueError for anything that is not an amount above zero."""
    text = str(value or "").replace("$", "").replace(",", "").replace(" ", "")
    try:
        n = Decimal(text)
    except InvalidOperation:
        raise ValueError("Enter an amount in dollars, like 20 or 20.50.") from None
    if not n.is_finite() or n <= 0:
        raise ValueError("Amount must be more than zero.")
    if n != n.quantize(Decimal("0.01")):
        raise ValueError("Amount can have two decimals at most.")
    return n.quantize(Decimal("0.01"))


def fmt_usd(n: Any) -> str:
    return f"{n:,.2f}"


def summary(rows: Iterable[dict]) -> dict[str, Decimal]:
    """{'in', 'out', 'balance'} of the rows that are not voided, added up in cents."""
    totals = {"in": Decimal(0), "out": Decimal(0)}
    for r in rows:
        if not r.get("voided") and r.get("direction") in totals:
            totals[r["direction"]] += Decimal(str(r.get("amount") or 0)).quantize(Decimal("0.01"))
    return {**totals, "balance": totals["in"] - totals["out"]}


def clean(direction: str, person: str, amount: Any, date: dt.date, description: str = "") -> dict:
    """The row for a new entry. Raises ValueError with a message fit for the user."""
    if direction not in ("in", "out"):
        raise ValueError("Choose In or Out.")
    person = " ".join((person or "").split())
    if not person:
        raise ValueError("Enter the person.")
    return {"date": date, "direction": direction, "person": person, "amount": float(parse_usd(amount)),
            "description": (description or "").strip()}
