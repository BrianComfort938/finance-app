"""Publishing accounts / zones / Wave balance to the phone portal's MongoDB."""
import mongomock
import pytest

from finance_app.core import accounts
from finance_app.core.config import Config
from finance_app.store import Store
from finance_app.store.seed import seed_if_empty
from finance_app.tasks import publish as pub
from finance_app.tasks import wf_close


@pytest.fixture
def cfg(tmp_path):
    c = Config(path=tmp_path / "config.json", use_keyring=False)
    c.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    c.set("mission.cloud_key", "south")
    c.set("working_fund.period", "007")
    return c


@pytest.fixture
def store(cfg, tmp_path):
    s = Store(cfg, data_dir=tmp_path)
    seed_if_empty(s, cfg)
    accounts.bind_store(s)
    yield s
    s.close()
    accounts.bind(None)


def test_build_config(store, cfg):
    p = pub.build_config(store, cfg)
    assert p["_id"] == "config_south" and p["mission"] == "south"
    a04 = next(a for a in p["accounts"] if a["code"] == "04")
    assert a04["name"] == "400-5862 Rent (Support)"              # the portal's "SERIES-ACCOUNT name" shape
    aboisso = next(z for z in p["zones"] if z["name"] == "Aboisso")
    assert aboisso["id"].startswith("1Jp4") and aboisso["santeGid"] == 658531995
    row = store.find_one("zones", name="ABOISSO")
    store.update("zones", row["id"], {"active": False})
    assert all(z["name"] != "Aboisso" for z in pub.build_config(store, cfg)["zones"])


def test_mission_key_required(store, cfg):
    cfg.set("mission.cloud_key", "")
    with pytest.raises(ValueError, match="cloud key"):
        pub.build_config(store, cfg)


def test_wave_figures_prefers_the_cash_count(store, cfg):
    store.insert("wave_accounts", {"name": "Office", "opening_balance": 40000})
    w = pub.wave_figures(store, cfg)
    assert w["value"] == 40000 and "calculated" in w["source"]
    wf_close.save_cash_count(store, "007", {}, {"Office": 35000}, 0)
    w = pub.wave_figures(store, cfg)
    assert w["value"] == 35000 and "cash count" in w["source"] and w["accounts"] == [{"name": "Office", "balance": 35000}]


def test_publish_writes_the_documents_balance_js_reads(store, cfg):
    col = mongomock.MongoClient()["workingfund"]["system_settings"]
    payload = pub.build_config(store, cfg)
    done = pub.publish(None, cfg, payload, {"value": 12345, "accounts": [{"name": "Office", "balance": 12345}],
                                            "source": "x"}, collection=col)
    assert done == ["config_south", "wave_balance_south", "wave_accounts_south"]
    cfg_doc = col.find_one({"_id": "config_south"})
    assert len(cfg_doc["accounts"]) == len(payload["accounts"]) and cfg_doc["updatedAt"]
    assert col.find_one({"_id": "wave_balance_south"})["value"] == 12345     # api/balance.js reads doc.value
    pub.publish(None, cfg, payload, None, collection=col)                    # republish: upsert, no duplicates
    assert col.count_documents({}) == 3


def test_publish_wave_only(store, cfg):
    col = mongomock.MongoClient()["workingfund"]["system_settings"]
    store.insert("wave_accounts", {"name": "Office", "opening_balance": 1000})
    w = pub.publish_wave_only(None, cfg, store, collection=col)
    assert w["value"] == 1000 and col.find_one({"_id": "wave_balance_south"})["value"] == 1000
    assert "Accounts 30" in pub.summary_text(pub.build_config(store, cfg), w)
