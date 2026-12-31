"""Tests for the checks register / journaling logic (a temp SQLite store; the browser is mocked)."""
import csv
import datetime as dt
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from finance_app.core.config import Config
from finance_app.core.runner import HeadlessBridge, TaskContext, run_sync
from finance_app.store import Store
from finance_app.tasks import checks as chk
from finance_app.tasks import payments as pay


@pytest.fixture
def cfg(tmp_path):
    c = Config(path=tmp_path / "c.json", use_keyring=False)
    c.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    return c


@pytest.fixture
def store(cfg, tmp_path):
    s = Store(cfg, data_dir=tmp_path)
    yield s
    s.close()


def _add(store, number, vendor="ACME", amount=100, status=chk.DRAFTED, lines=None, ptype="check", account=""):
    return store.insert("checks", {"check_number": number, "vendor": vendor, "description": f"desc {number}",
                                   "amount": amount, "status": status, "lines": lines, "payment_type": ptype,
                                   "account_code": account, "date": "2026-03-05"})


# ----------------------------------------------------------------------------- validation / records
def test_validate_new_check():
    vals, errs = chk.validate_new_check(" acme ", " plumbing ", "12 500", " 42 ")
    assert errs == [] and vals == {"vendor": "ACME", "description": "PLUMBING", "amount": 12500, "check_number": "42"}
    _, errs = chk.validate_new_check("", "", "abc", "")
    assert len(errs) == 4
    assert chk.validate_new_check("a", "b", "0", "1")[1] == ["Amount must be more than zero."]


def test_new_check_record():
    r = chk.new_check_record("ACME", "PLUMBING", 12500, "0042", chk.RECEIPTED, "42", dt.date(2026, 3, 5))
    assert r["date"] == "2026-03-05" and r["status"] == "receipted" and r["payment_type"] == "manual"
    assert r["lines"] == [{"description": "PLUMBING", "amount": 12500, "account": "42"}]
    assert chk.new_check_record("A", "B", 1, "1")["lines"] is None
    assert chk.new_check_record("A", "B", 1, "1", status="nonsense")["status"] == chk.DRAFTED


def test_normalise():
    r = chk.normalise({"id": "x", "vendor": "ACME", "description": "X", "amount": Decimal("12500.00"),
                       "check_number": 42, "status": "receipted", "date": "2026-03-05", "account_code": "04",
                       "payment_type": "utility"})
    assert r["amount"] == 12500 and r["check_number"] == "42" and r["status_text"] == "Receipted"
    assert r["account"] == "04" and r["type_text"] == "Utility"
    assert chk.normalise({"voided": True, "status": "drafted"})["status"] == chk.VOID


def test_filter_rows():
    rows = [chk.normalise(x) for x in ({"status": "drafted", "vendor": "A", "payment_type": "check"},
                                       {"status": "journaled", "vendor": "B", "payment_type": "utility"},
                                       {"status": "receipted", "vendor": "C"},
                                       {"status": "drafted", "voided": True, "vendor": "D"})]
    assert len(chk.filter_rows(rows, "all")) == 4
    assert [r["vendor"] for r in chk.filter_rows(rows, "pending")] == ["A", "C"]
    assert [r["vendor"] for r in chk.filter_rows(rows, chk.JOURNALED)] == ["B"]
    assert [r["vendor"] for r in chk.filter_rows(rows, chk.VOID)] == ["D"]
    assert [r["vendor"] for r in chk.filter_rows(rows, "all", payment_type="utility")] == ["B"]
    assert [r["vendor"] for r in chk.filter_rows(rows, "all", search="c")] == ["C"]


# ----------------------------------------------------------------------------- store round trips
def test_list_add_status_and_void(store):
    a = chk.add_check(store, "ACME", "PLUMBING", 12500, "42", account="42")
    _add(store, "43", status=chk.JOURNALED)
    assert chk.register_has_number(store, "42") and not chk.register_has_number(store, "99")
    assert [r["check_number"] for r in chk.list_checks(store, "pending")] == ["42"]
    chk.set_status(store, [a["id"]], chk.RECEIPTED)
    assert store.get("checks", a["id"])["status"] == "receipted"
    chk.set_status(store, [a["id"]], chk.VOID)
    assert store.list("checks", where={"check_number": "42"}) == []           # voided rows are not counted
    voided = chk.list_checks(store, chk.VOID)
    assert [r["check_number"] for r in voided] == ["42"] and voided[0]["status_text"] == "Void"
    chk.set_status(store, [a["id"]], chk.DRAFTED)                            # un-void
    assert [r["check_number"] for r in chk.list_checks(store, "pending")] == ["42"]
    with pytest.raises(ValueError):
        chk.set_status(store, [], chk.DRAFTED)
    with pytest.raises(ValueError):
        chk.set_status(store, [a["id"]], "bogus")


def test_export_csv(tmp_path):
    out = tmp_path / "x.csv"
    n = chk.export_csv([{"check_number": "1", "vendor": "Café", "description": "d", "amount": 5,
                         "account": "", "status_text": "Drafted", "date": "2026-01-01", "type_text": "Check"}], out)
    assert n == 1
    rows = list(csv.reader(open(out, encoding="utf-8-sig")))
    assert rows[0][0] == "Check" and rows[1][2] == "Café"


# ----------------------------------------------------------------------------- journaling
def test_payment_from_row_uses_stored_lines():
    row = chk.normalise({"check_number": "1", "vendor": "ACME", "amount": 150, "date": "2026-03-05",
                         "lines": [{"description": "A", "amount": 100, "account": "4"},
                                   {"description": "B", "amount": 50, "account": "52"}]})
    p = chk.payment_from_row(row)
    assert p.total == 150 and [l.account for l in p.lines] == ["04", "52"] and p.date == "05/03/2026" and p.invoice_date == ""


def test_payment_from_row_without_lines_is_one_line():
    p = chk.payment_from_row(chk.normalise({"check_number": "9", "vendor": "ACME", "description": "PLUMBING",
                                            "amount": 12500, "account_code": ""}))
    assert [(l.description, l.amount, l.account) for l in p.lines] == [("PLUMBING", 12500, "")]
    p = chk.payment_from_row(chk.normalise({"check_number": "9", "vendor": "X", "amount": 5, "account_code": "99"}))
    assert p.lines[0].account == ""                                          # unknown account -> pick by hand


def test_journal_selected_marks_done_after_user_continues(cfg, store, monkeypatch):
    done = []
    monkeypatch.setattr(pay, "fill_journal",
                        lambda ctx, page, cfg, spec, label="": done.append((spec.description, len(spec.lines), label)) or 0)
    monkeypatch.setattr(pay, "journal_reference", lambda page, number: "1388J 77" if number == "1" else "")
    svc = MagicMock(alive=True)
    svc.call.side_effect = lambda fn: fn(MagicMock())
    a = _add(store, "1", lines=[{"description": "A", "amount": 60, "account": "04"},
                                {"description": "B", "amount": 40, "account": "52"}])
    b = _add(store, "5", vendor="REG")
    rows = chk.list_checks(store, "pending")
    numbers, _ = run_sync(chk.journal_selected, cfg, svc, rows, store=store)
    assert sorted(numbers) == ["1", "5"]
    assert sorted((d[1], d[2]) for d in done) == [(1, "CHQ#5"), (2, "CHQ#1")]
    assert store.get("checks", a["id"])["status"] == "journaled" and store.get("checks", b["id"])["status"] == "journaled"
    assert store.get("checks", a["id"])["journal_ref"] == "1388J 77"         # read back from the IMOS list
    assert not store.get("checks", b["id"])["journal_ref"]


def test_journal_selected_needs_browser_and_selection(cfg):
    with pytest.raises(RuntimeError, match="Sign in"):
        run_sync(chk.journal_selected, cfg, None, [chk.normalise({"check_number": "1"})])
    with pytest.raises(ValueError):
        run_sync(chk.journal_selected, cfg, MagicMock(alive=True), [])


def test_status_save_failure_does_not_fail_journaling(cfg, monkeypatch):
    monkeypatch.setattr(pay, "fill_journal", lambda *a, **k: 0)
    svc = MagicMock(alive=True)
    svc.call.side_effect = lambda fn: fn(MagicMock())

    class Broken:
        def update(self, *a, **k):
            raise RuntimeError("db down")

    bridge = HeadlessBridge()
    out = chk.journal_selected(TaskContext(bridge), cfg, svc, [chk.normalise({"id": "x", "check_number": "5"})],
                               store=Broken())
    assert out == ["5"]
    assert any(level == "warn" and "could not be saved" in msg for level, msg in bridge.messages)
