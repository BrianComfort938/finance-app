import time
import tkinter as tk

import pytest

from finance_app.core import accounts
from finance_app.core.config import Config
from finance_app.store import Store
from finance_app.store.schema import TABLES
from finance_app.ui import settings_storage as ss
from finance_app.ui import sync


# ----------------------------------------------------------------------------- pure helpers
def test_new_spec_and_fields():
    spec = ss.new_spec("PostgreSQL", set())
    assert spec["kind"] == "sql" and spec["dialect"] == "postgresql" and spec["port"] == 5432
    assert [f[0] for f in ss.fields_for(spec)][:3] == ["host", "port", "database"]
    assert ss.choice_label(spec) == "PostgreSQL"
    mssql = ss.new_spec("SQL Server", {spec["id"]})
    assert "odbc_driver" in [f[0] for f in ss.fields_for(mssql)]
    xl = ss.new_spec("Excel", set())
    assert xl["path"].endswith(".xlsx") and ss.choice_label(xl).startswith("Excel")
    od = ss.new_spec("OneDrive CSV", set())
    assert od["kind"] == "csv" and od["onedrive"] is True and ss.choice_label(od).startswith("OneDrive")
    assert ss.where({"kind": "sql", "dialect": "url", "url": "mysql://bob:pw@h/db"}) == "mysql://***@h/db"


def test_validate():
    ok = {"primary": "a", "backends": [{"id": "a", "kind": "sql", "dialect": "sqlite", "path": "x.db", "enabled": True}]}
    assert ss.validate(ok) == []
    assert "Keep one store." in ss.validate({"primary": "a", "backends": []})
    bad = {"primary": "a", "backends": [{"id": "a", "kind": "sql", "dialect": "sqlite", "path": "x.db", "enabled": False}]}
    assert any("must be on" in e for e in ss.validate(bad))
    missing = {"primary": "a", "backends": [{"id": "a", "kind": "csv", "folder": "", "enabled": True, "label": "C"}]}
    assert any("Folder" in e for e in ss.validate(missing))
    nopri = {"primary": "zz", "backends": ok["backends"]}
    assert any("Primary" in e for e in ss.validate(nopri))


# ----------------------------------------------------------------------------- store helpers
@pytest.fixture
def cfg(tmp_path):
    c = Config(path=tmp_path / "config.json", use_keyring=False)
    c.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "main.db"), "enabled": True,
         "label": "Local"},
        {"id": "book", "kind": "excel", "path": str(tmp_path / "copy.xlsx"), "enabled": True, "label": "Book"},
    ]})
    c.set("backup.folder", str(tmp_path / "backups"))
    return c


@pytest.fixture
def store(cfg, tmp_path):
    s = Store(cfg, data_dir=tmp_path)
    yield s
    s.close()
    accounts.bind(None)


def test_import_from_file_spec(store, tmp_path, cfg):
    from finance_app.store.backends.csv_folder import CSVBackend
    from finance_app.store import codec
    src = CSVBackend({"id": "x", "folder": str(tmp_path / "old")}, cfg)
    t = TABLES["vendors"]
    src.ensure_table(t)
    src.insert(t, codec.encode_row(t, {"id": "v1", "name": "SODECI", "created_at": "2026-01-01T00:00:00",
                                       "updated_at": "2026-01-01T00:00:00"}))
    out = sync.import_from_spec(store, {"id": "_import", "kind": "csv", "folder": str(tmp_path / "old")}, cfg)
    assert out == {"vendors": 1}
    assert store.get("vendors", "v1")["name"] == "SODECI"
    assert sync.import_from_spec(store, {"id": "_import", "kind": "csv", "folder": str(tmp_path / "old")}, cfg) == \
        {"vendors": 1}        # same id again -> updated, not duplicated
    assert store.count("vendors") == 1


def test_backup_restore_roundtrip(store, tmp_path):
    store.insert("vendors", {"name": "Before"})
    dest = store.backup("test")
    store.insert("vendors", {"name": "After"})
    assert store.count("vendors") == 2
    plan = sync.restore_plan(store, dest)
    assert {p[1].name for p in plan} == {"main.db", "copy.xlsx"}
    assert sync.apply_restore(store, plan) == 2
    assert [r["name"] for r in store.list("vendors")] == ["Before"]
    store.insert("vendors", {"name": "Works after restore"})
    assert store.count("vendors") == 2


# ----------------------------------------------------------------------------- GUI smoke
@pytest.fixture
def app(cfg, tmp_path, monkeypatch):
    from finance_app.ui.app import FinanceApp
    try:
        a = FinanceApp(cfg, background=False)
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    from tkinter import messagebox
    monkeypatch.setattr(messagebox, "showinfo", lambda *a, **k: None)
    monkeypatch.setattr(messagebox, "showerror", lambda *a, **k: None)
    monkeypatch.setattr(messagebox, "showwarning", lambda *a, **k: None)
    yield a
    a.destroy()


def pump(app, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        app.update()
        if not app.runner.running_names:
            break
        time.sleep(0.01)
    for _ in range(5):
        app.update()
        time.sleep(0.01)


def test_storage_page_add_mirror_and_switch_primary(app, tmp_path, monkeypatch):
    from tkinter import messagebox
    page = ss.build_storage_page(app, app)
    assert len(page.conf["backends"]) == 2
    spec = ss.new_spec("CSV", {"local", "book"})
    spec["folder"] = str(tmp_path / "csvstore")
    page.conf["backends"].append(spec)
    app.store.insert("vendors", {"name": "Carried over"})
    page.conf["primary"] = spec["id"]
    monkeypatch.setattr(messagebox, "askyesnocancel", lambda *a, **k: True)   # copy records first
    page.save()
    pump(app)
    assert app.store.primary_id == spec["id"]
    assert "Carried over" in [r["name"] for r in app.store.list("vendors")]
    assert app.store.count("accounts") > 20          # seeded settings came across too
    assert app.cfg.get("storage")["primary"] == spec["id"]
    # cannot remove the primary or the last store
    page._fill()
    page.table.tree.selection_set(page.table.tree.get_children()[-1])
    errors = []
    monkeypatch.setattr(messagebox, "showerror", lambda title, msg, **k: errors.append(msg))
    page.remove()
    assert errors and "primary" in errors[0]
    page.destroy()


def test_status_window_and_import_window_open(app):
    w = sync.StatusWindow(app)
    app.update()
    assert len(w.stores.all_rows()) == 2
    w.retry()
    pump(app)
    w.destroy()
    from finance_app.ui.legacy import ImportWindow
    iw = ImportWindow(app)
    app.update()
    iw.use_mysql.set(False)
    iw.use_wf.set(False)
    iw.use_hist.set(False)
    iw.do_preview()
    assert "Select a source" in app.log_box.get("1.0", "end")
    iw.destroy()
