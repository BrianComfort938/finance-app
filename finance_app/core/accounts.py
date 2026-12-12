"""Account codes - user defined, stored in the ``accounts`` table.

The app binds this module to the Store at start-up (``bind_store``); every tab then sees the
user's accounts. Before that (and in tests) the built-in seed list is used.

The seed list is the South mission chart from the working-fund project (the newest source),
which settled the old disagreement on code 20: Bank fees = 000-5461.
"""
from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Callable, Iterator


@dataclass(frozen=True)
class Account:
    code: str          # short code typed on requests, e.g. "04"
    dept: str          # Dept ID: 400 / 000 / 480 / 600 / 900
    acct: str          # account number, e.g. 5862
    name: str          # IMOS account name (used to select dropdown options)
    wf_name: str = ""  # shorter name used on working-fund paper forms
    glbu: str = ""     # GL business unit, e.g. 1389 ('' = the mission default)
    category: str = ""

    @property
    def numbers(self) -> str:
        return f"{self.dept}-{self.acct}"

    @property
    def label(self) -> str:
        """Text form: '04   400-5862   Rent (Support)' (code, number and name kept apart)."""
        return f"{self.code}   {self.numbers}   {self.name}"

    @property
    def etransfer_label(self) -> str:
        """Option text in the IMOS e-payment account dropdown: '400-5862 - Rent (Support)'."""
        return f"{self.numbers} - {self.name}"

    def ledger(self, default_glbu: str = "") -> str:
        """GLBU for this account (its own, else the mission default)."""
        return self.glbu or default_glbu

    def journal_label(self, ledger_prefix: str = "") -> str:
        """Option text in the IMOS journal dropdown: '1389 400 5862 Rent (Support)'."""
        return f"{self.ledger(ledger_prefix)} {self.dept} {self.acct} {self.name}".strip()

    @property
    def wf_label(self) -> str:
        return f"{self.numbers} {self.wf_name or self.name}"


SEED: list[tuple[str, str, str, str, str, str]] = [
    # code, dept, account, IMOS name, working-fund name, category
    ("00", "400", "5102", "Travel - Baggage, Visa Other (Support)", "Travel In-field", "Support"),
    ("01", "400", "5700", "Furnishings (Support)", "Furnishings YM", "Support"),
    ("02", "400", "5930", "Food and Other Expenses (Support)", "Food and Personal Items", "Support"),
    ("03", "400", "5868", "Utilities (Support)", "Utilities YM", "Support"),
    ("04", "400", "5862", "Rent (Support)", "Rent YM", "Support"),
    ("05", "400", "5920", "Charitable Assistance (Support)", "Charitable Assistance", "Support"),
    ("06", "400", "5221", "Book of Mormon (IMOS orders only)", "Book of Mormon", "Support"),
    ("10", "000", "5102", "Travel - Baggage, Visa Other (Admin)", "Travel Admin", "Admin"),
    ("11", "000", "5496", "Luncheons, Socials, and Hosting (Admin)", "Luncheons, Socials & Hosting", "Admin"),
    ("12", "000", "5860", "Small Purch/Serv for Mission Home (Admin)", "Small Purchases/Services for Mission Home & Office", "Admin"),
    ("13", "000", "5500", "Miscellaneous (Admin)", "Miscellaneous", "Admin"),
    ("14", "000", "5370", "Telephone and Internet (Admin)", "Telephone and Internet", "Admin"),
    ("15", "000", "5221", "Teaching Literature and Supplies (Admin)", "Teaching Literature and Supplies", "Admin"),
    ("16", "000", "5200", "Operating Materials and Supplies (Admin)", "Operating materials and supplies", "Admin"),
    ("17", "000", "5170", "Vehicle Gasoline (Admin)", "Vehicle Gasoline", "Admin"),
    ("18", "000", "5379", "Postage and Mailing (Admin)", "Postage and Mailing", "Admin"),
    ("19", "000", "5700", "Furnishings (Admin)", "Small Office Equipment", "Admin"),
    ("20", "000", "5461", "Bank Service Charges and Fees (Admin)", "Bank Fees", "Admin"),
    ("21", "000", "5776", "Small Equipment Maintenance (Admin)", "Small Office Equipment and Maintenance", "Admin"),
    ("22", "000", "5862", "Rent (Admin)", "Rent Admin", "Admin"),
    ("23", "000", "5868", "Utilities (Admin)", "Utilities Admin", "Admin"),
    ("30", "480", "5862", "Rent (Couples)", "Rent SM", "Couples"),
    ("31", "480", "5700", "Furnishings (Couples)", "Furnishings SM", "Couples"),
    ("32", "480", "5868", "Utilities (Couples)", "Utilities SM", "Couples"),
    ("40", "600", "5480", "Vehicle Taxes and Fees (Vehicles)", "Vehicle Taxes and Fees", "Vehicles"),
    ("41", "600", "5700", "Furnishings (Vehicles)", "Vehicle Equipment", "Vehicles"),
    ("42", "600", "5772", "Vehicle Maintenance and Repairs (Vehicles)", "Vehicle Maintenance and Repairs", "Vehicles"),
    ("50", "900", "5102", "Travel - Baggage, Visa Other (Other)", "Travel, Baggage, Visa and Other", "Other"),
    ("51", "900", "5949", "Missionary Medical (Other)", "Missionary Medical", "Other"),
    ("52", "900", "1925", "Security Deposits (Other)", "Security Deposits", "Other"),
]

NOTES: list[str] = [
    "Accounts are now yours to edit: Settings -> Accounts (GLBU, Dept ID, account, name). "
    "They started from the South mission chart in the working-fund project.",
]


def seed_rows(glbu: str = "") -> list[dict]:
    """The built-in list as ``accounts`` table rows."""
    return [{"code": c, "glbu": glbu, "dept_id": d, "account": a, "name": n, "wf_name": w,
             "category": cat, "active": True} for c, d, a, n, w, cat in SEED]


_SEED_ACCOUNTS = {c: Account(c, d, a, n, w, "", cat) for c, d, a, n, w, cat in SEED}
_lock = threading.RLock()
_provider: Callable[[], list[dict]] | None = None
_cache: dict[str, Account] | None = None


def bind(provider: Callable[[], list[dict]] | None) -> None:
    """Use ``provider()`` (rows of the accounts table) as the source. None = built-in list."""
    global _provider, _cache
    with _lock:
        _provider = provider
        _cache = None


def bind_store(store) -> None:
    bind(lambda: store.list("accounts"))
    store.subscribe(lambda table: invalidate() if table == "accounts" else None)


def invalidate() -> None:
    global _cache
    with _lock:
        _cache = None


def _norm(code) -> str:
    """'4' -> '04'. Empty / non-numeric stays as typed (so blank is never valid)."""
    text = str(code if code is not None else "").strip()
    return text.zfill(2) if text.isdigit() else text


def _load() -> dict[str, Account]:
    global _cache
    with _lock:
        if _cache is not None:
            return _cache
        if _provider is None:
            _cache = dict(_SEED_ACCOUNTS)
            return _cache
        try:
            rows = _provider()
        except Exception:  # noqa: BLE001 - storage unavailable: keep working with the seed list
            return dict(_SEED_ACCOUNTS)
        out: dict[str, Account] = {}
        for r in sorted(rows, key=lambda r: _norm(r.get("code"))):
            if r.get("active") is False:
                continue
            code = _norm(r.get("code"))
            if not code:
                continue
            name = str(r.get("name") or "").strip()            # the long (IMOS) name is optional:
            short = str(r.get("wf_name") or "").strip()        # each name stands in for the other
            out[code] = Account(code, str(r.get("dept_id") or ""), str(r.get("account") or ""),
                                name or short, short or name,
                                str(r.get("glbu") or ""), str(r.get("category") or ""))
        _cache = out
        return out


class _AccountsView(Mapping):
    """Read-only live view: ``ACCOUNTS["04"]``, ``ACCOUNTS.get(code)``, iteration."""

    def __getitem__(self, key: str) -> Account:
        return _load()[_norm(key)]

    def __iter__(self) -> Iterator[str]:
        return iter(_load())

    def __len__(self) -> int:
        return len(_load())

    def __contains__(self, key: object) -> bool:
        return _norm(key) in _load()


ACCOUNTS = _AccountsView()


def get(code: str) -> Account:
    accts = _load()
    norm = _norm(code)
    if norm not in accts:
        raise KeyError(f"Unknown account code '{code}'")
    return accts[norm]


def is_valid(code: str) -> bool:
    return _norm(code) in _load()


def all_accounts() -> list[Account]:
    return list(_load().values())


def labels() -> list[str]:
    return [a.label for a in _load().values()]


def code_from_label(label: str) -> str:
    """'04 | 400-5862 Rent' -> '04' (a bare code also works)."""
    return _norm(str(label).strip().split(" ", 1)[0].split("|", 1)[0].strip())
