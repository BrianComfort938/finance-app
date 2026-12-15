import pytest
from finance_app.core import accounts
from finance_app.core.config import Config
from finance_app.core.db import safe_ident
from finance_app.core.office import parse_amount, amount_in_words, fmt_amount, parse_dmy
from finance_app.core.runner import TaskContext, HeadlessBridge, TaskCancelled


def test_accounts():
    a = accounts.get("04")
    assert a.numbers == "400-5862"
    assert a.etransfer_label == "400-5862 - Rent (Support)"
    assert a.journal_label("1389") == "1389 400 5862 Rent (Support)"
    assert accounts.code_from_label(a.label) == "04"
    assert accounts.code_from_label("4") == "04"
    assert not accounts.is_valid("99")


def test_amounts():
    assert parse_amount("12 500 XOF") == 12500
    assert parse_amount(12500.0) == 12500
    with pytest.raises(ValueError):
        parse_amount("abc")
    assert fmt_amount(1234567) == "1,234,567"
    assert amount_in_words(1234) == "Mille deux cent trente-quatre francs"
    assert amount_in_words(80).startswith("Quatre-vingt")


def test_dates():
    assert parse_dmy("05/03/2026").isoformat() == "2026-03-05"
    assert parse_dmy("2026-03-05").day == 5
    with pytest.raises(ValueError):
        parse_dmy("32/13/2026")


def test_safe_ident():
    assert safe_ident("transactions_2026") == "transactions_2026"
    for bad in ("a;drop table x", "", "a b", None):
        with pytest.raises(ValueError):
            safe_ident(bad)


def test_config_roundtrip(tmp_path):
    p = tmp_path / "c.json"
    c = Config(path=p, use_keyring=False)
    c.set("db.host", "dbhost")
    c.set("db.password", "pw")           # no keyring -> stored in file
    c.save()
    c2 = Config(path=p, use_keyring=False)
    assert c2.get("db.host") == "dbhost" and c2.get("db.password") == "pw"
    assert c2.get("working_fund.table") == "transactions_2026"   # defaults merged
    assert c2.table() == "transactions_2026"


def test_old_chromedriver_setting_is_dropped(tmp_path):
    """An old chromedriver.exe path broke Chrome after every update; Selenium now finds the driver itself."""
    import json
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"browser": {"chromedriver": r"C:\old\chromedriver.exe", "profile_dir": r"C:\prof"}}),
                 encoding="utf-8")
    c = Config(path=p, use_keyring=False)
    assert c.get("browser.chromedriver") is None
    assert c.get("browser.profile_dir") == r"C:\prof"        # the other browser setting is kept
    c.save()
    assert "chromedriver" not in p.read_text(encoding="utf-8")


def test_context_cancel_on_none():
    class B(HeadlessBridge):
        def ask(self, *a, **k):
            return None
    ctx = TaskContext(B())
    with pytest.raises(TaskCancelled):
        ctx.ask("x")


def test_blank_account_is_not_valid():
    assert not accounts.is_valid("")
    assert not accounts.is_valid("  ")
    assert not accounts.is_valid(None)
    assert accounts.is_valid("4") and accounts.is_valid("04")
    with pytest.raises(KeyError):
        accounts.get("")
