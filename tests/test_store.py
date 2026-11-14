import pytest

from finance_app.core import accounts
from finance_app.core.config import Config
from finance_app.store import Store
from finance_app.store.backends import BackendError
from finance_app.store.schema import TABLES
from finance_app.store.seed import seed_if_empty


@pytest.fixture
def cfg(tmp_path):
    c = Config(path=tmp_path / "config.json", use_keyring=False)
    c.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "main.db"), "enabled": True},
        {"id": "copy", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "mirror.db"), "enabled": True},
    ]})
    c.set("backup.folder", str(tmp_path / "backups"))
    return c


@pytest.fixture
def store(cfg, tmp_path):
    s = Store(cfg, data_dir=tmp_path)
    yield s
    s.close()
    accounts.bind(None)


def test_insert_list_update_mirror(store):
    row = store.insert("transactions", {"date": "05/03/2026", "period": "007", "beneficiary": "Elder X",
                                        "amount": "12 500", "account_code": "02", "method": "cash"})
    assert row["id"] and row["date"] == "2026-03-05" and row["amount"] == 12500 and row["voided"] is False
    assert [r["id"] for r in store.list("transactions", where={"period": "007"})] == [row["id"]]
    store.update("transactions", row["id"], {"amount": 15000})
    assert store.get("transactions", row["id"])["amount"] == 15000
    mrows = store.backends["copy"].all_rows(TABLES["transactions"])
    assert len(mrows) == 1 and mrows[0]["amount"] == 15000


def test_void_and_undo(store):
    row = store.insert("transactions", {"date": "2026-03-05", "period": "007", "beneficiary": "A", "amount": 1})
    assert store.delete("transactions", row["id"]) == "voided"
    assert store.list("transactions") == []
    assert len(store.list("transactions", include_voided=True)) == 1
    assert "Restored" in store.undo()
    assert len(store.list("transactions")) == 1
    store.undo()  # undo the insert
    assert store.list("transactions", include_voided=True) == []
    actions = [a["action"] for a in store.list("audit_log")]
    assert "insert" in actions and "void" in actions and "undo-insert" in actions


def test_hard_delete_settings_table_and_undo(store):
    a = store.insert("apartments", {"code": "178", "name": "COCODY/RIVIERA", "monthly_rent": "250,000"})
    assert a["monthly_rent"] == 250000
    assert store.delete("apartments", a["id"]) == "deleted"
    assert store.list("apartments") == []
    store.undo()
    assert store.list("apartments")[0]["name"] == "COCODY/RIVIERA"


def test_validation(store):
    with pytest.raises(ValueError):
        store.insert("transactions", {"date": "2026-01-01", "period": "1", "amount": 5})  # beneficiary missing
    with pytest.raises(ValueError):
        store.insert("transactions", {"date": "not a date", "period": "1", "beneficiary": "x", "amount": 5})
    with pytest.raises(ValueError):
        store.insert("transactions", {"date": "2026-01-01", "period": "1", "beneficiary": "x", "amount": 5,
                                      "method": "bitcoin"})
    with pytest.raises(KeyError):
        store.list("transactions", where={"nope": 1})


def test_mirror_failure_is_queued_and_retried(store, monkeypatch):
    mirror = store.backends["copy"]
    real = mirror.upsert_many

    def boom(*a, **k):
        raise BackendError("offline")

    monkeypatch.setattr(mirror, "upsert_many", boom)
    store.insert("vendors", {"name": "SODECI"})
    assert len(store.queue.pending("copy")) >= 1
    monkeypatch.setattr(mirror, "upsert_many", real)
    done, left = store.retry_queue()
    assert done >= 1 and left == 0
    assert [r["name"] for r in mirror.all_rows(TABLES["vendors"])] == ["SODECI"]


def test_replace_all_and_push_pull(store):
    store.replace_all("missionaries", [{"missionary_id": "1", "full_name": "A"},
                                       {"missionary_id": "2", "full_name": "B"}])
    assert store.count("missionaries") == 2
    assert store.push_all("copy", tables=["missionaries"])["missionaries"] == 2
    store.replace_all("missionaries", [])          # mirrored: the copy is emptied too
    assert store.backends["copy"].count(TABLES["missionaries"]) == 0
    store.replace_all("missionaries", [{"missionary_id": "3", "full_name": "C"}])
    store.primary.replace_all(TABLES["missionaries"], [])   # lose the primary only
    store.pull_all("copy", tables=["missionaries"])
    assert store.count("missionaries") == 1
    store.replace_all("missionaries", [{"missionary_id": "1", "full_name": "A"},
                                       {"missionary_id": "2", "full_name": "B"}])
    assert store.count("missionaries") == 2


def test_seed_and_accounts_binding(store, cfg):
    cfg.set("finance.ledger_prefix", "1389")
    assert set(seed_if_empty(store, cfg)) == {"accounts", "zones", "vendors"}
    assert seed_if_empty(store, cfg) == []
    accounts.bind_store(store)
    a = accounts.get("20")
    assert a.acct == "5461" and a.glbu == "1389"
    assert a.journal_label() == "1389 000 5461 Bank Service Charges and Fees (Admin)"
    row = store.find_one("accounts", code="20")
    store.update("accounts", row["id"], {"name": "Bank Fees (Admin)"})
    assert accounts.get("20").name == "Bank Fees (Admin)"      # cache invalidated by the store event
    store.insert("accounts", {"code": "60", "dept_id": "000", "account": "5999", "name": "Test"})
    assert accounts.is_valid("60") and "60" in accounts.ACCOUNTS


def test_backup(store):
    store.insert("vendors", {"name": "X"})
    dest = store.backup("test")
    assert dest and (dest / "local" / "main.db").exists()
