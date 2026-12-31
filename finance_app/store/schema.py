"""The record schema - identical in every storage backend.

Every table automatically gets the system columns ``id`` (32-char hex), ``created_at`` and
``updated_at``. Financial tables also get ``voided`` (they are voided, never deleted).

Column types:
  text, int, money (integer XOF), float, bool, date (YYYY-MM-DD), datetime (YYYY-MM-DDTHH:MM:SS),
  json (stored as JSON text), choice (text limited to ``choices``)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

TYPES = ("text", "int", "money", "float", "bool", "date", "datetime", "json", "choice")


@dataclass(frozen=True)
class Column:
    name: str
    type: str = "text"
    label: str = ""
    required: bool = False
    choices: tuple[str, ...] = ()
    ref: str = ""             # name of a table this column points at (by its natural key)
    width: int = 120          # default grid width (pixels)
    hidden: bool = False      # hidden in the grid by default
    readonly: bool = False    # not editable in the grid
    help: str = ""
    auto: bool = False        # int column numbered 1, 2, 3... by the Store when a row is added without one
    auto_scope: str = ""      # ...counted separately for each value of this column (e.g. each period)

    @property
    def title(self) -> str:
        return self.label or self.name.replace("_", " ").capitalize()


@dataclass(frozen=True)
class Table:
    name: str
    label: str
    group: str
    columns: tuple[Column, ...]
    financial: bool = False          # voided instead of deleted
    natural_key: tuple[str, ...] = ()  # used to detect duplicates on import
    order_by: str = "created_at"
    descending: bool = False
    description: str = ""

    @property
    def all_columns(self) -> tuple[Column, ...]:
        sys_cols = [Column("id", "text", "ID", width=90, hidden=True, readonly=True)]
        tail = [Column("created_at", "datetime", "Created", width=140, hidden=True, readonly=True),
                Column("updated_at", "datetime", "Updated", width=140, hidden=True, readonly=True)]
        if self.financial:
            tail.insert(0, Column("voided", "bool", "Voided", width=60))
        return tuple(sys_cols) + self.columns + tuple(tail)

    @property
    def column_names(self) -> list[str]:
        return [c.name for c in self.all_columns]

    def column(self, name: str) -> Column:
        for c in self.all_columns:
            if c.name == name:
                return c
        raise KeyError(f"{self.name} has no column {name!r}")


def C(name: str, type: str = "text", label: str = "", **kw: Any) -> Column:  # noqa: N802 - short helper
    if isinstance(kw.get("choices"), list):
        kw["choices"] = tuple(kw["choices"])
    return Column(name, type, label, **kw)


METHODS = ("cash", "wave", "orange", "check", "transfer", "other")
CHECK_STATUS = ("drafted", "receipted", "journaled", "void")
RECEIPT_STATUS = ("waiting", "complete", "none")   # waiting = receipt still to come / record not printed yet;
#                                                    none = too small to need a receipt or a printed record

_TABLES: Sequence[Table] = (
    # ------------------------------------------------------------------ settings tables
    Table("accounts", "Accounts", "Settings", (
        C("code", "text", "Code", required=True, width=60),
        C("glbu", "text", "GLBU", width=70),
        C("dept_id", "text", "Dept ID", width=70),
        C("account", "text", "Account", required=True, width=80),
        C("name", "text", "Name", width=300),
        C("wf_name", "text", "Short name", width=220),
        C("category", "text", "Category", width=90),
        C("active", "bool", "Active", width=60),
    ), natural_key=("code",), order_by="code"),
    Table("apartments", "Apartments", "Settings", (
        C("code", "text", "Code", required=True, width=60),
        C("name", "text", "Name", required=True, width=200),
        C("zone", "text", "Zone", width=110, ref="zones"),
        C("area", "text", "Area", width=110),
        C("city", "text", "City", width=100),
        C("power_meter", "text", "Power meter", width=120),
        C("water_meter", "text", "Water meter", width=120),
        C("prepaid_power", "bool", "Prepaid", width=70),
        C("monthly_rent", "money", "Rent", width=100),
        C("landlord", "text", "Landlord", width=160),
        C("landlord_phone", "text", "Phone", width=110),
        C("lease_start", "date", "Start", width=95),
        C("lease_end", "date", "End", width=95),
        C("deposit_paid", "money", "Deposit", width=100),
        C("capacity", "int", "Beds", width=55),
        C("house_id", "text", "House ID", width=90),
        C("active", "bool", "Active", width=60),
        C("notes", "text", "Notes", width=200),
    ), natural_key=("code",), order_by="name"),
    Table("zones", "Zones", "Settings", (
        C("name", "text", "Zone", required=True, width=140),
        C("sheet_id", "text", "Sheet", width=320),
        C("sante_gid", "text", "Gid", width=100),
        C("conference_group", "text", "Conference", width=130),
        C("active", "bool", "Active", width=60),
    ), natural_key=("name",), order_by="name"),
    Table("wave_accounts", "Wave accounts", "Settings", (
        C("name", "text", "Name", required=True, width=160),
        C("phone", "text", "Phone", width=120),
        C("purpose", "text", "Purpose", width=200),
        C("opening_balance", "money", "Opening", width=110),
        C("opening_date", "date", "Opened", width=100),
        C("active", "bool", "Active", width=60),
    ), natural_key=("name",), order_by="name"),
    Table("vendors", "Vendors", "Settings", (
        C("name", "text", "Name", required=True, width=240),
        C("kind", "text", "Kind", width=110),
        C("phone", "text", "Phone", width=110),
        C("imos_name", "text", "IMOS name", width=220),
        C("default_account", "text", "Account", width=90, ref="accounts"),
        C("notes", "text", "Notes", width=200),
    ), natural_key=("name",), order_by="name"),

    # ------------------------------------------------------------------ working fund
    Table("transactions", "Transactions", "Working fund", (
        C("number", "int", "No.", width=50, readonly=True, auto=True, auto_scope="period"),
        C("date", "date", "Date", required=True, width=95),
        C("period", "text", "Period", required=True, width=60),
        C("beneficiary", "text", "Beneficiary", required=True, width=180),
        C("description", "text", "Description", width=240),
        C("amount", "money", "Amount", required=True, width=95),
        C("account_code", "text", "Account", width=70, ref="accounts"),
        C("method", "choice", "Method", choices=METHODS, width=70),
        C("wave_account", "text", "Wave account", width=110, ref="wave_accounts"),
        C("receipt_status", "choice", "Receipt", choices=RECEIPT_STATUS, width=75),
        C("printed_at", "datetime", "Printed", width=125),
        C("notes", "text", "Notes", width=160),
        C("source", "text", "Source", width=80),
        C("cloud_id", "text", "Cloud", width=120, hidden=True),
        C("recorded_at", "datetime", "Recorded", width=140, hidden=True),
        C("signed", "bool", "Signed", width=55, hidden=True),
        C("location", "json", "Location", width=120, hidden=True),
        C("receipts", "json", "Receipts", width=120, hidden=True),
        C("zone_fund", "json", "Zone", width=120, hidden=True),
    ), financial=True, natural_key=("cloud_id",), order_by="date", descending=True),
    Table("fund_periods", "Periods", "Working fund", (
        C("period", "text", "Period", required=True, width=70),
        C("start_amount", "money", "Start", width=120),
        C("opened_on", "date", "Opened", width=95),
        C("closed_on", "date", "Closed", width=95),
        C("prf_file", "text", "File", width=260),
        C("notes", "text", "Notes", width=200),
    ), natural_key=("period",), order_by="period", descending=True),
    Table("cash_counts", "Counts", "Working fund", (
        C("period", "text", "Period", width=70),
        C("counted_at", "datetime", "Counted", width=140),
        C("counts", "json", "Denominations", width=200),
        C("cash_total", "money", "Cash", width=100),
        C("wave", "json", "Wave", width=200),
        C("wave_total", "money", "Wave", width=100),
        C("orange", "money", "Orange", width=100),
        C("total", "money", "Total", width=110),
        C("notes", "text", "Notes", width=200),
    ), order_by="counted_at", descending=True),
    Table("wave_transfers", "Transfers", "Working fund", (
        C("date", "date", "Date", required=True, width=95),
        C("period", "text", "Period", width=60),
        C("from_account", "text", "From", required=True, width=140),
        C("to_account", "text", "To", required=True, width=140),
        C("amount", "money", "Amount", required=True, width=100),
        C("fee", "money", "Fee", width=80),
        C("description", "text", "Description", width=220),
    ), financial=True, order_by="date", descending=True),
    Table("balance_log", "History", "Working fund", (
        C("date", "date", "Date", width=95),
        C("period", "text", "Period", width=60),
        C("balance", "money", "Balance", width=110),
        C("expenses", "money", "Expenses", width=110),
        C("difference", "money", "Difference", width=110),
        C("notes", "text", "Notes", width=200),
    ), order_by="date", descending=True),

    # ------------------------------------------------------------------ office dollars
    Table("usd_transactions", "USD", "Working fund", (
        C("number", "int", "No.", width=50, readonly=True, auto=True),
        C("date", "date", "Date", required=True, width=95),
        C("direction", "choice", "Type", required=True, choices=("in", "out"), width=60),
        C("person", "text", "Person", required=True, width=200),
        C("amount", "float", "Amount", required=True, width=100),
        C("description", "text", "Description", width=280),
        C("notes", "text", "Notes", width=200),
    ), financial=True, order_by="date", descending=True),

    # ------------------------------------------------------------------ payments
    Table("checks", "Checks", "Payments", (
        C("check_number", "text", "Check", width=80),
        C("date", "date", "Date", width=95),
        C("vendor", "text", "Payee", required=True, width=200),
        C("description", "text", "Description", width=260),
        C("amount", "money", "Amount", required=True, width=100),
        C("account_code", "text", "Account", width=70, ref="accounts"),
        C("payment_type", "choice", "Type", width=80,
          choices=("check", "etransfer", "apartment", "utility", "manual")),
        C("status", "choice", "Status", choices=CHECK_STATUS, width=80),
        C("lines", "json", "Lines", width=200, hidden=True),
        C("requester", "text", "Requester", width=120, hidden=True),
        C("journal_ref", "text", "Journal", width=100),
    ), financial=True, natural_key=("check_number",), order_by="date", descending=True),

    # ------------------------------------------------------------------ utilities
    Table("utility_bills", "Bills", "Utilities", (
        C("kind", "choice", "Kind", choices=("power", "water"), width=60),
        C("apartment_code", "text", "Code", width=70, ref="apartments"),
        C("apartment", "text", "Apartment", width=200),
        C("meter", "text", "Meter", width=120),
        C("amount", "money", "Amount", width=95),
        C("due_date", "text", "Due", width=90),
        C("status", "choice", "Status", choices=("unpaid", "paid", "ignored"), width=70),
        C("check_number", "text", "Check", width=80),
        C("found_at", "datetime", "Found", width=140),
    ), natural_key=("meter", "due_date"), order_by="found_at", descending=True),

    # ------------------------------------------------------------------ missionaries
    Table("missionaries", "Missionaries", "Missionaries", (
        C("missionary_id", "text", "ID", width=100),
        C("full_name", "text", "Missionary", width=200),
        C("first_name", "text", "First", width=110),
        C("last_name", "text", "Last", width=110),
        C("middle_name", "text", "Middle", width=100, hidden=True),
        C("official_name", "text", "Official", width=180, hidden=True),
        C("type", "text", "Type", width=70),
        C("status", "text", "Status", width=80),
        C("position", "text", "Position", width=140),
        C("position_abbreviation", "text", "Abbreviation", width=60),
        C("zone", "text", "Zone", width=110),
        C("district", "text", "District", width=110),
        C("area", "text", "Area", width=120),
        C("area_phone", "text", "Phone", width=110),
        C("area_email", "text", "Area email", width=160, hidden=True),
        C("email", "text", "Email", width=160, hidden=True),
        C("companions", "text", "Companions", width=200, hidden=True),
        C("age", "int", "Age", width=50, hidden=True),
        C("medical_id", "text", "Medical", width=90, hidden=True),
        C("assignment", "text", "Assignment", width=140, hidden=True),
        C("arrival_date", "date", "Arrival", width=95),
        C("birthday", "date", "Birthday", width=95, hidden=True),
        C("citizenship", "text", "Citizenship", width=100, hidden=True),
        C("languages", "text", "Languages", width=120, hidden=True),
        C("mtc_date", "date", "MTC", width=95, hidden=True),
        C("release_date", "date", "Release", width=95),
        C("cie_identifier", "text", "CIE", width=100, hidden=True),
        C("sodeci_identifier", "text", "SODECI", width=100, hidden=True),
        C("house_id", "text", "House ID", width=80),
        C("house_name", "text", "House", width=150),
        C("balance", "money", "Balance", width=95),
    ), natural_key=("missionary_id",), order_by="last_name"),
    Table("sacred_fund_payments", "Allotments", "Missionaries", (
        C("date", "date", "Date", width=95),
        C("missionary_id", "text", "ID", width=100),
        C("name", "text", "Missionary", width=200),
        C("category", "text", "Category", width=100),
        C("balance_before", "money", "Before", width=110),
        C("amount", "money", "Amount", width=100),
        C("status", "choice", "Status", choices=("planned", "paid", "failed", "skipped"), width=70),
        C("final_transfer", "bool", "Final", width=70),
        C("note", "text", "Note", width=280),
    ), financial=True, order_by="date", descending=True),
    Table("zone_refills", "Refills", "Missionaries", (
        C("date", "date", "Date", width=95),
        C("zone", "text", "Zone", width=120, ref="zones"),
        C("senior_comp", "text", "Companion", width=200),
        C("travel_balance", "money", "Travel", width=110),
        C("health_balance", "money", "Health", width=110),
        C("amount", "money", "Refill", width=100),
        C("new_balance", "money", "Sheet", width=120),
        C("status", "choice", "Status", choices=("planned", "paid", "sheet updated", "failed"), width=100),
    ), financial=True, order_by="date", descending=True),

    # ------------------------------------------------------------------ system
    Table("audit_log", "Audit", "System", (
        C("ts", "datetime", "When", width=140, readonly=True),
        C("user", "text", "User", width=90, readonly=True),
        C("table_name", "text", "Table", width=130, readonly=True),
        C("record_id", "text", "Record", width=120, readonly=True),
        C("action", "text", "Action", width=70, readonly=True),
        C("old", "json", "Before", width=260, readonly=True),
        C("new", "json", "After", width=260, readonly=True),
    ), order_by="ts", descending=True,
),
)

TABLES: dict[str, Table] = {t.name: t for t in _TABLES}

# tables the user edits as "settings"
SETTINGS_TABLES = ("accounts", "apartments", "zones", "wave_accounts", "vendors")


def table(name: str) -> Table:
    try:
        return TABLES[name]
    except KeyError:
        raise KeyError(f"Unknown table {name!r}") from None
