"""First-time setup: when it opens, the answers it takes, servers, and the whole flow on screen."""
import time
import tkinter as tk
from tkinter import messagebox

import pytest

from finance_app.core.config import Config
from finance_app.core.runner import run_sync
from finance_app.store import Store
from finance_app.store.seed import seed_if_empty
from finance_app.tasks import setup as S
from finance_app.tasks import working_fund as wf
from finance_app.ui import setup as ui
from finance_app.ui.app import FinanceApp


def make_cfg(folder):
    folder.mkdir(exist_ok=True)
    cfg = Config(path=folder / "config.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(folder / "t.db"), "enabled": True}]})
    return cfg


def make_store(folder):
    cfg = make_cfg(folder)
    store = Store(cfg, data_dir=folder)
    seed_if_empty(store, cfg)
    return cfg, store


def test_opens_only_on_a_new_computer(tmp_path):
    cfg, store = make_store(tmp_path / "a")
    cfg.set("mission.cloud_key", "north")           # all the installer sets
    assert S.needed(cfg, store)
    cfg.set("mission.name", "X")                    # someone who set the app up before this existed
    assert not S.needed(cfg, store)
    cfg.set("setup.started", True)                  # closed partway
    assert S.needed(cfg, store)
    cfg.set("setup.done", True)
    assert not S.needed(cfg, store)
    cfg2, store2 = make_store(tmp_path / "b")
    store2.insert("usd_transactions", {"date": "2026-12-01", "direction": "in", "amount": 5, "person": "X"})
    assert not S.needed(cfg2, store2)


def test_answers():
    assert S.period("WF 7") == S.period("007") == "007"
    assert S.amount("7,500,000") == S.amount("7 500 000 XOF") == S.amount("7.500.000") == 7500000
    assert S.phone("+225 07 01 02 03 04") == S.phone("2250701020304") == "0701020304"
    for fn, bad in ((S.period, "0"), (S.period, "abc"), (S.amount, "12.50"), (S.amount, ""), (S.phone, "123"),
                    (S.uri, "https://x"), (S.uri, "mongodb+srv://USER:PASSWORD@x"), (S.text, "  ")):
        with pytest.raises(ValueError):
            fn(bad)


def spec_for(folder, name="copy"):
    return {"id": name, "kind": "sql", "dialect": "sqlite", "path": str(folder / "server.db"), "label": "Server"}


def test_server_is_never_overwritten(tmp_path):
    cfg, store = make_store(tmp_path / "old")
    store.insert("apartments", {"code": "A1", "name": "Cocody 1"})
    n = store.count("accounts")
    run_sync(S.connect_server, store, cfg, spec_for(tmp_path))                 # empty server: gets a copy
    assert store.backend("copy").count(ui_table("apartments")) == 1

    cfg2, new = make_store(tmp_path / "new")                                   # the next secretary's computer
    with pytest.raises(S.ServerHasRecords):
        run_sync(S.connect_server, new, cfg2, spec_for(tmp_path))
    assert store.backend("copy").count(ui_table("apartments")) == 1 and len(new.backends) == 1
    run_sync(S.connect_server, new, cfg2, spec_for(tmp_path), True)
    assert new.count("apartments") == 1 and new.count("accounts") == n         # no second set of accounts
    assert store.backend("copy").count(ui_table("accounts")) == n

    cfg3, both = make_store(tmp_path / "both")
    both.insert("apartments", {"code": "B1", "name": "Dokui"})
    with pytest.raises(RuntimeError, match="Both"):
        run_sync(S.connect_server, both, cfg3, spec_for(tmp_path), True)
    assert store.backend("copy").count(ui_table("apartments")) == 1


def ui_table(name):
    from finance_app.store.schema import table
    return table(name)


@pytest.fixture
def app(tmp_path):
    try:
        a = FinanceApp(make_cfg(tmp_path), background=False)
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    yield a
    a.destroy()


def wait(app):
    end = time.time() + 10
    while app.setup.busy and time.time() < end:
        app.update()
        time.sleep(0.01)
    assert not app.setup.busy


ANSWERS = {"mission": "north", "name": None, "president": "Jean Kouassi", "secretary": "Elder Smith", "unit": None,
           "glbu": "1388", "bank": "900 1020", "storage": "server", "another": "no", "portal": "mongodb+srv://a:b@c.net/",
           "username": "esmith", "password": " pa ss ", "phone": "0701020304", "pin": "1234", "period": "8",
           "start": "6,000,000", "wave": "152 000"}


def test_whole_flow(app, tmp_path, monkeypatch):
    monkeypatch.setattr(S, "check_portal", lambda uri, db: None)
    app.open_setup()
    f = app.setup
    f.next()
    seen = []
    while f.current != "done":
        app.update()
        name = f.current
        seen.append(name)
        assert len(seen) < 40, seen
        if name == "server":
            f.spec, f.fields = spec_for(tmp_path), {}
            f.next()
            wait(app)
        elif name in ANSWERS:
            if ANSWERS[name] is not None:
                f.value.set("")
                f.next()
                assert f.current == name                    # an empty answer never gets through
                f.value.set(ANSWERS[name])
            f.next()
            if f.busy:
                wait(app)
        else:
            f.skip()
    assert seen == list(ui.STEPS)
    cfg = app.cfg
    assert cfg.get("mission.name") == "Côte d'Ivoire Abidjan North Mission"
    assert cfg.get("imos.password") == " pa ss " and cfg.get("cloud.mongodb_uri").startswith("mongodb")
    assert {a["glbu"] for a in app.store.list("accounts")} == {"1388"}
    assert wf.current_period(cfg) == "008" and wf.fund_start(app.store, cfg, "008") == 6000000
    assert app.store.list("wave_accounts")[0]["opening_balance"] == 152000
    assert app.store.backend("copy").count(ui_table("wave_accounts")) == 1  # later answers reach the server too
    assert cfg.get("setup.skipped") == ["printer", "apartments"]
    f.finish()
    app.update()
    assert app.setup is None and app.banner.winfo_ismapped() and not S.needed(cfg, app.store)
    assert not S.needed(Config(path=cfg.path, use_keyring=False), app.store)


def test_carries_on_and_opens_again(app):
    app.cfg.set("cloud.mongodb_uri", "mongodb+srv://from-the-installer")
    app.open_setup()
    f = app.setup
    f.next()
    for answer in ("east", "Name", "President"):
        f.value.set(answer)
        f.next()
    assert f.current == "secretary" and "portal" not in f.order()
    app._close_setup()
    app.open_setup()
    assert app.setup.current == "secretary"
    app.setup.back()
    assert app.setup.value.get() == "President"
    app.cfg.set("setup.done", True)
    app._close_setup()
    app.open_setup()                                        # Help > Setup
    assert app.setup.current == "" and "portal" in app.setup.order()
    app.setup.show("portal")
    app.setup.next()                                        # left empty: the saved one stays
    assert app.setup.current == "username" and app.cfg.get("cloud.mongodb_uri").endswith("installer")


def test_server_with_records_asks_first(app, tmp_path, monkeypatch):
    cfg, old = make_store(tmp_path / "old")
    old.insert("apartments", {"code": "A1", "name": "Cocody 1"})
    run_sync(S.connect_server, old, cfg, spec_for(tmp_path))
    answers = [False, True]
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: answers.pop(0))
    app.open_setup()
    f = app.setup
    f.server_wanted = True
    f.show("server")
    for expected in ("server", "another"):
        f.spec, f.fields = spec_for(tmp_path), {}
        f.next()
        wait(app)
        while f.busy:
            app.update()
        assert f.current == expected
    assert app.store.count("apartments") == 1
