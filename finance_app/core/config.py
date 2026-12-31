"""Application settings.

Plain settings live in ``config.json`` (next to the app). Passwords are kept in the
Windows Credential Manager through ``keyring`` when it is available, and only fall
back to ``config.json`` if it is not.
"""
from __future__ import annotations

import copy
import json
import threading
from pathlib import Path
from typing import Any

import os

from .. import HOME_DIR

CONFIG_PATH = HOME_DIR / "config.json"
KEYRING_SERVICE = "finance_app"

# Names of settings that are secrets (stored via keyring).
SECRET_KEYS = ("db.password", "imos.password", "wave.pin", "cloud.mongodb_uri")

# Settings that no longer exist; dropped from config.json the next time it is saved.
# browser.chromedriver: Selenium downloads the chromedriver that matches Chrome, and an old
# chromedriver.exe set here stopped working as soon as Chrome updated.
RETIRED_KEYS = ("browser.chromedriver",)

DEFAULTS: dict[str, Any] = {
    "mission": {
        "name": "",                         # e.g. Cote d'Ivoire Abidjan South Mission
        "cloud_key": "south",               # east | south | north - key used by the working-fund cloud
        "president": "",
        "finance_secretary": "",
        "bank_city": "Abidjan",
        "currency": "XOF",
        "words_language": "fr",             # check amounts in words
        "date_format": "dd/mm/yyyy",
        "conferences": [                    # food orders: zone conference locations
            {"name": "Aboisso", "date": "13/01"}, {"name": "Grand-Bassam", "date": "14/01"},
            {"name": "Cocody", "date": "15/01"}, {"name": "Dokui", "date": "16/01"},
        ],
    },
    "storage": {
        "primary": "local",
        "backends": [
            {"id": "local", "kind": "sql", "dialect": "sqlite", "path": "data/finance.db",
             "label": "This computer (SQLite)", "enabled": True},
        ],
    },
    "setup": {"done": False, "started": False, "step": "", "skipped": [], "answered": []},   # first-time questions
    "backup": {"enabled": True, "keep": 14, "folder": "data/backups", "last": ""},
    "view": {"theme": "light", "font_size": 10, "show_log": True, "show_sidebar": True},
    "cloud": {                              # working-fund portal (MongoDB Atlas) + old AWS flow
        "mongodb_db": "workingfund",        # the URI itself is a secret: cloud.mongodb_uri
        "portal_api": "https://working-fund.vercel.app/api",
        "use_mongodb": True,
        "use_aws": False,
        "fund_start_default": 7500000,
        "balance_mode": "recorded",         # recorded | all (include pending)
        "csv_batch_size": 100,
    },
    "db": {"host": "localhost", "port": 3306, "user": "root", "password": ""},
    "databases": {
        "mission": "mission_information",
        "working_fund": "working_fund_db",
        "checks": "checks_db",
        "utilities": "utilities",
    },
    "working_fund": {
        "table": "transactions_2026",       # transactions table for the current year
        "period": "007",                    # current working-fund period
        "bank_balance": 0,                  # actual cash/bank balance
        "float": 8500000,                   # working fund float
        "phone_prefix": "07152626",         # prefix used by the 'nn' phone shortcut
        "account_line": "",                 # closure form 'Working Fund' A4, e.g. unit + GL + account
    },
    "finance": {
        "unit_code": "IVC01",               # unit shown on PRF lines
        "ledger_prefix": "1389",            # first part of the ledger account
        "mission_bank_account": "",         # IMOS journal bank account: label, numbers ("900 1020") or blank = "Mission Bank Account"
        "checks_table": "checks_2025",      # checks_db table used by utility bills / checks register
        "payment_checks_table": "checks",   # working_fund_db table the payment processor logs checks to
        "utility_prf_dept": "1385400",      # utility PRF ledger dept  (legacy value - verify)
        "utility_prf_account": "5682",      # utility PRF account      (legacy value - verify)
        "optimizer_target": 1990000,        # max total for the bill optimiser
        "check_back_note": "",              # printed in A1 on the back of utility checks
    },
    "imos": {"username": "", "password": ""},
    "wave": {"phone": "", "pin": ""},
    "urls": {
        "transfer_roster": "",              # IMOS roster view used to download the transfer instance
        "soutien_roster": "",
    },
    "browser": {"profile_dir": ""},
    "printing": {"mode": "print",           # print | open | save
                 "check_pause": True,       # ask for the check to be put in before printing it
                 "check_width": "173",      # check size in mm (what lines up with the mission's checks)
                 "check_height": "84"},
    "aws": {
        "region": "eu-north-1",
        "table": "Expenses",
        "bucket": "working-fund-recipts",
    },
    "google": {
        "credentials_file": "creds/credentials.json",
        "token_file": "creds/token.pkl",
        "apps_script_id": "1InSnir485DEe8vXAqZ-Cm9_jIxm_57unjKIN2N8vXjQAGI-INzL_wHWH",
        "drive_receipts_folder": "1zBP9Pj0YYuJkMRXPFZtjHpjyybvIIaPd",
        "zone_sheets": {
            "ABOISSO": "1Jp4RffstqgIxuAb4CbBN0ikxA3nQO6tGv_p8J1bfrF4",
            "ALEPE": "1HZcQGjeLpC0F63PWoml_UaLfmwnv1MOCUHW71XvjMng",
            "BINGERVILLE": "1Jx6putFazFdxYTLYwCoHS3nRQychHltsBN-4-760_PQ",
            "BONOUA": "1Cs-HVbIG3KN1RkxfGO445p07pwkzPKPbu1fW2feo9Uw",
            "COCODY": "1-OLP-X8jbQm4NHlGDU7Vj8AkogOyL7HaloJBbYF6pY0",
            "DOKUI": "1NEtjRwH4CRz1zXC5oVfFhvEvyaUDeJs478SoMz0As_U",
            "GRAND-BASSAM": "1104oolng2z9YJ5A3fkNAisaKl0ICdDIl2wieYtawXRQ",
            "KOUMASSI": "1ZC4ksK9xMx56_aTOE_HIXr7NW5eNqk25tapPRac_j3s",
            "MAFFERE": "1UKvvKByCMBaI0kgffLnjgSRXqmofp9jfBsa7RdQmY5w",
            "PORT BOUET": "1RUWhBEReDDza_KAOPzttHDLmt6QLklo5ix3-RVn70_Q",
            "QUATRE ETAGE": "1rZkSwu2LYTCCQaPyf3XuhFBksfx6gk7t2yqY9aPFYwI",
        },
    },
    "sacred_fund": {
        "workers": 2,
        "base_allotment": 56000,            # standard amount incl. 12% fee buffer
        "sister_allotment": 62000,
        "departing_allotment": 28000,
        "departing_weeks": 4,
    },
    "zone_refill": {
        "travel_target": 75000,
        "trigger_below": 70000,
        "round_to": 5000,
        "buffer_pct": 6,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


try:  # optional dependency
    import keyring as _keyring
except Exception:  # pragma: no cover
    _keyring = None


class Config:
    """Dotted-path access to settings: ``cfg.get("db.host")``."""

    def __init__(self, path: Path = CONFIG_PATH, use_keyring: bool | None = None):
        if use_keyring is None:  # FINANCE_APP_NO_KEYRING=1 keeps tests out of the real Credential Manager
            use_keyring = not os.environ.get("FINANCE_APP_NO_KEYRING")
        self.path = path
        self._use_keyring = use_keyring and _keyring is not None
        self._lock = threading.RLock()
        self._data: dict[str, Any] = copy.deepcopy(DEFAULTS)
        self.load()

    # -- persistence -------------------------------------------------------
    def load(self) -> None:
        with self._lock:
            self._data = copy.deepcopy(DEFAULTS)
            if self.path.exists():
                try:
                    stored = json.loads(self.path.read_text(encoding="utf-8"))
                    self._data = _deep_merge(DEFAULTS, stored)
                    for key in RETIRED_KEYS:
                        self._pop(self._data, key)
                    # v2.1: the finance officer printed on PRFs is now the mission's finance secretary
                    officer = (stored.get("finance") or {}).get("finance_officer")
                    if officer and not self._data["mission"].get("finance_secretary"):
                        self._data["mission"]["finance_secretary"] = officer
                except (OSError, ValueError):
                    pass  # corrupt file -> defaults

    def save(self) -> None:
        with self._lock:
            data = copy.deepcopy(self._data)
            if self._use_keyring:  # never write secrets to disk when keyring works
                for key in SECRET_KEYS:
                    self._pop(data, key)
            self.path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    # -- access ------------------------------------------------------------
    @staticmethod
    def _pop(data: dict, dotted: str) -> None:
        *parents, last = dotted.split(".")
        node = data
        for p in parents:
            node = node.get(p, {})
        if isinstance(node, dict):
            node.pop(last, None)

    def get(self, dotted: str, default: Any = None) -> Any:
        if dotted in SECRET_KEYS:
            return self.get_secret(dotted)
        with self._lock:
            node: Any = self._data
            for part in dotted.split("."):
                if not isinstance(node, dict) or part not in node:
                    return default
                node = node[part]
            return copy.deepcopy(node)

    def set(self, dotted: str, value: Any) -> None:
        if dotted in SECRET_KEYS:
            self.set_secret(dotted, value)
            return
        with self._lock:
            *parents, last = dotted.split(".")
            node = self._data
            for p in parents:
                node = node.setdefault(p, {})
            node[last] = value

    def get_secret(self, key: str) -> str:
        if self._use_keyring:
            try:
                val = _keyring.get_password(KEYRING_SERVICE, key)
                if val is not None:
                    return val
            except Exception:
                pass
        with self._lock:
            node: Any = self._data
            for part in key.split("."):
                node = node.get(part, {}) if isinstance(node, dict) else {}
            return node if isinstance(node, str) else ""

    def set_secret(self, key: str, value: str) -> None:
        if self._use_keyring:
            try:
                if value:
                    _keyring.set_password(KEYRING_SERVICE, key, value)
                else:
                    try:
                        _keyring.delete_password(KEYRING_SERVICE, key)
                    except Exception:
                        pass
                return
            except Exception:
                pass
        with self._lock:  # fallback: plain config file
            *parents, last = key.split(".")
            node = self._data
            for p in parents:
                node = node.setdefault(p, {})
            node[last] = value

    # -- helpers -----------------------------------------------------------
    def table(self, key: str = "working_fund.table") -> str:
        """A table name from settings, validated so it is safe to put in SQL."""
        from .db import safe_ident
        return safe_ident(self.get(key))

    def resolve_path(self, dotted: str) -> Path:
        """A path setting; relative paths are relative to the app folder."""
        p = Path(self.get(dotted) or "")
        return p if p.is_absolute() else HOME_DIR / p
