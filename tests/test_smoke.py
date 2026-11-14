import tkinter as tk
import pytest

from finance_app.core.config import Config
from finance_app.ui.app import FinanceApp, TABS


@pytest.fixture
def app(tmp_path):
    cfg = Config(path=tmp_path / "config.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    try:
        a = FinanceApp(cfg, background=False)
    except tk.TclError as e:  # no display
        pytest.skip(f"no display: {e}")
    yield a
    a.destroy()


def test_every_tab_loads(app):
    failures = []
    for _group, title, module in TABS:
        app.show_tab(module)
        app.update()
        if app.tabs.get(module) is None:
            failures.append(module)
    print("not loaded:", failures)
    assert "home" not in failures and "settings" not in failures
