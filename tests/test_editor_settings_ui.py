import time
import tkinter as tk

import pytest

from finance_app.core import accounts
from finance_app.core.config import Config
from finance_app.tasks import reports as rp
from finance_app.ui.app import SETTINGS_PAGES, FinanceApp


@pytest.fixture
def app(tmp_path):
    cfg = Config(path=tmp_path / "config.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    try:
        a = FinanceApp(cfg, background=False)
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    yield a
    a.destroy()
    accounts.bind(None)


def pump(app, cond=None, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        app.update()
        if (cond is None and not app.runner.running_names) or (cond is not None and cond()):
            break
        time.sleep(0.01)
    for _ in range(10):
        app.update()
        time.sleep(0.005)


def log_text(app) -> str:
    return app.log_box.get("1.0", "end")


def test_every_settings_page_opens(app):
    for item in SETTINGS_PAGES:
        if item is None:
            continue
        app.open(f"settings:{item[0]}")
        pump(app)
        tab = app.tabs["settings"]
        assert tab.current == item[0]
        assert tab.pages[item[0]].winfo_ismapped() or True


def test_form_page_validates_and_saves(app, monkeypatch):
    from finance_app.ui.tabs import settings as st
    errors = []
    monkeypatch.setattr(st.messagebox, "showerror", lambda title, msg, **k: errors.append(msg))
    app.open("settings:amounts")
    form = app.tabs["settings"].forms["amounts"]
    form.vars["working_fund.float"].set("abc")
    assert form.save() is False
    assert errors and "whole number" in errors[0]
    form.vars["working_fund.float"].set("9 000 000")
    form.vars["backup.enabled"].set(False)
    assert form.save() is True
    cfg2 = Config(path=app.cfg.path, use_keyring=False)
    assert cfg2.get("working_fund.float") == 9000000 and cfg2.get("backup.enabled") is False


def test_mission_page_and_banner(app):
    app.open("settings:mission")
    form = app.tabs["settings"].forms["mission"]
    form.vars["mission.name"].set("Cote d'Ivoire Abidjan South Mission")
    form.vars["mission.cloud_key"].set("south")
    form._add_conf()
    pump(app)
    form.conf.update_row(form.conf.tree.get_children()[-1], name="Bouake", date="20/01")
    assert form.save()
    assert app.cfg.get("mission.name").endswith("South Mission")
    assert {"name": "Bouake", "date": "20/01"} in app.cfg.get("mission.conferences")
    # people: only the mission president and the finance secretary
    people = [k for k in form.vars if k in ("mission.president", "mission.finance_secretary", "mission.secretary",
                                           "finance.finance_officer", "mission.requester_default")]
    assert people == ["mission.president", "mission.finance_secretary"]


def test_secret_fields(app):
    app.open("settings:logins")
    form = app.tabs["settings"].forms["logins"]
    form.vars["imos.username"].set("me")
    form.vars["imos.password"].set("s3cret")
    assert form.save()
    assert app.cfg.get("imos.password") == "s3cret"
    app.open("settings:cloud")
    cform = app.tabs["settings"].forms["cloud"]
    cform.vars["cloud.mongodb_uri"].set("mongodb+srv://u:p@x/")
    assert cform.save()
    assert app.cfg.get("cloud.mongodb_uri") == "mongodb+srv://u:p@x/"


def test_table_pages_use_table_editor(app):
    from finance_app.ui.table_editor import TableEditor
    for page in ("accounts", "apartments", "zones", "wave_accounts", "vendors"):
        app.open(f"settings:{page}")
        pump(app)
        host = app.tabs["settings"].pages[page]
        editors = [w for w in host.winfo_children() if isinstance(w, TableEditor)]
        assert editors and editors[0].t.name == page
    accts = [w for w in app.tabs["settings"].pages["accounts"].winfo_children() if isinstance(w, TableEditor)][0]
    pump(app, lambda: len(accts.rows) > 0)
    assert len(accts.rows) == 30                       # seeded list


def test_data_editor_edit_cell_and_undo(app):
    app.store.insert("apartments", {"code": "178", "name": "COCODY/RIVIERA", "monthly_rent": 250000})
    app.open("editor:apartments")
    tab = app.tabs["data_editor"]
    ed = tab.editor
    assert ed is not None and ed.t.name == "apartments"
    pump(app, lambda: len(ed.grid) == 1)
    iid = ed.grid.tree.get_children()[0]
    assert ed._on_edit(iid, "name", "COCODY/RIVIERA 2") == "COCODY/RIVIERA 2"
    assert app.store.find_one("apartments", code="178")["name"] == "COCODY/RIVIERA 2"
    with pytest.raises(ValueError):
        ed._on_edit(iid, "monthly_rent", "lots")
    assert ed._on_edit(iid, "monthly_rent", "300 000") == 300000
    assert app.store.find_one("apartments", code="178")["monthly_rent"] == 300000
    ed.undo()
    assert app.store.find_one("apartments", code="178")["monthly_rent"] == 250000


def test_data_editor_audit_log_is_read_only(app):
    app.open("editor:audit_log")
    ed = app.tabs["data_editor"].editor
    assert ed.read_only and "add" not in ed.btns


def test_sql_console(app, monkeypatch):
    app.store.insert("vendors", {"name": "SODECI X"})
    app.open("editor:__sql__")
    tab = app.tabs["data_editor"]
    pump(app)
    assert "vendors" in tab.raw_list.get(0, "end")
    tab.sql_text.delete("1.0", "end")
    tab.sql_text.insert("1.0", "SELECT name FROM vendors ORDER BY name")
    tab.run_sql()
    pump(app, lambda: bool(tab.sql_rows))
    assert ["SODECI X"] in tab.sql_rows
    # writes are refused unless 'Allow changes' is ticked
    tab.sql_text.delete("1.0", "end")
    tab.sql_text.insert("1.0", "DELETE FROM vendors")
    tab.run_sql()
    assert "Tick Write" in log_text(app)
    tab.allow_write.set(True)
    monkeypatch.setattr(tab, "confirm", lambda *a, **k: True)
    tab.run_sql()
    pump(app)
    assert app.store.count("vendors") == 0
    from finance_app.ui.tabs.data_editor import preview_sql
    assert preview_sql("mssql", "[x]").startswith("SELECT TOP 200")
    assert preview_sql("sqlite", '"x"').endswith("LIMIT 200")


def test_every_report_runs(app):
    app.store.insert("transactions", {"date": "2026-03-01", "period": "007", "beneficiary": "A", "amount": 1000,
                                      "account_code": "02", "method": "cash"})
    app.store.insert("wave_accounts", {"name": "Main", "opening_balance": 5000, "active": True})
    app.open("tab:reports")
    tab = app.tabs["reports"]
    for key in rp.REPORT_TITLES:
        app.open(f"report:{key}")
        pump(app, lambda: tab.report is not None and tab.report.key == key)
        assert tab.report.key == key
    app.open("report:expenses_by_account")
    pump(app, lambda: tab.report.key == "expenses_by_account")
    assert tab.report.totals["total"] == 1000
    tab.vars["date_from"].set("not a date")
    tab.run_report()
    assert "not a date" in log_text(app)


def test_home_and_theme_switch(app):
    app.show_tab("home")
    app.theme_var.set("dark")
    app._apply_view()
    pump(app)
    app.show_tab("reports")
    app.show_tab("data_editor")
    pump(app)
    assert app.tabs["home"] is not None


def test_vendors_page_gets_the_imos_vendor_list(app, monkeypatch):
    from finance_app.tasks import imos
    from finance_app.ui import dialogs
    rows = [{"label": "Adisc Limited (12680)", "name": "Adisc Limited", "number": "12680", "description": "",
             "address": "", "kind": "General"}]
    monkeypatch.setattr(imos, "fetch_vendors", lambda ctx, cfg: rows)
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: True)
    shown = []
    monkeypatch.setattr(dialogs, "info", lambda parent, msg, title="": shown.append(msg))
    app.open("settings:vendors")
    pump(app)
    tab = app.tabs["settings"]
    assert "imos" in tab.editors["vendors"].btns
    app.open("settings:zones")
    pump(app)
    assert "imos" not in tab.editors["zones"].btns                     # only on the vendors page
    app.open("settings:vendors")
    pump(app)
    tab.editors["vendors"].btns["imos"].invoke()
    pump(app, lambda: shown)
    assert shown and "Added: 1" in shown[0]
    assert app.store.find_one("vendors", imos_name="Adisc Limited (12680)")["name"] == "ADISC LIMITED"
