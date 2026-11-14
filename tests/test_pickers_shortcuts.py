"""Account search, account columns, shortcuts, hover zoom, inline map and the 'Printed' log line."""
import io
import tkinter as tk

import pytest

from finance_app.core.config import Config
from finance_app.ui.app import FinanceApp


@pytest.fixture
def app(tmp_path):
    cfg = Config(path=tmp_path / "c.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    try:
        a = FinanceApp(cfg, background=False)
    except tk.TclError as e:
        pytest.skip(f"no display: {e}")
    yield a
    a.destroy()


def test_account_search_by_code_number_and_name(app):
    from finance_app.ui.widgets import AccountCombo
    p = AccountCombo(app)
    assert p.matches("4")[0].code == "04"            # short code first
    assert p.matches("5862")[0].acct == "5862"        # account number
    assert any(a.code == "04" for a in p.matches("rent"))   # name
    assert p.matches("medic")[0].code == "51"


def test_account_picker_only_accepts_settings_accounts(app):
    from finance_app.ui.widgets import AccountCombo
    p = AccountCombo(app)
    p.var.set("4")
    p._commit()
    assert p.code == "04" and p.number_lbl.cget("text") == "400-5862" and "Rent" in p.name_lbl.cget("text")
    p.var.set("my own account")
    p._commit()
    assert p.code == "04" and p.var.get() == "04"     # rejected, previous choice kept
    p.var.set("")
    p._commit()
    assert p.code == ""


def test_table_editor_rejects_custom_account_and_locks_accounts(app):
    from finance_app.ui.table_editor import TableEditor
    app.store.insert("transactions", {"date": "2026-01-02", "period": "007", "beneficiary": "A", "amount": 5,
                                      "account_code": "02"})
    ed = TableEditor(app, app, "transactions")
    for _ in range(50):
        app.update()
        if ed.grid.all_rows():
            break
    iid = ed.grid.tree.get_children()[0]
    assert ed.grid.row_data(iid)["account_code__number"] == "400-5930"
    with pytest.raises(ValueError):
        ed._on_edit(iid, "account_code", "77")
    ed._on_edit(iid, "account_code", "4")
    assert app.store.list("transactions")[0]["account_code"] == "04"
    assert TableEditor(app, app, "accounts").read_only
    assert not TableEditor(app, app, "accounts", edit_accounts=True).read_only


def test_review_shortcuts_are_shown_and_work(app, monkeypatch):
    tab = app.show_tab("wf_review")
    app.update()
    keys = app._shortcut_map["wf_review"]
    assert keys["a"] is tab.approve_btn and keys["r"] is tab.reject_btn and keys["n"] is tab.next_btn
    assert str(tab.approve_btn.cget("underline")) == "0"           # the A of Approve is underlined
    pressed = []
    tab.approve_btn.configure(state="normal", command=lambda: pressed.append("a"))
    app.focus_set()
    app.update()
    ev = type("E", (), {"state": 0, "char": "a"})()
    assert app._on_shortcut_key(ev) == "break" and pressed == ["a"]


def test_hover_zoom_and_map(app):
    from PIL import Image
    from finance_app.ui.widgets import HoverZoom, MapPanel
    buf = io.BytesIO()
    Image.new("RGB", (800, 600), "white").save(buf, "PNG")
    thumb = tk.Label(app, text="x")
    thumb.place(x=10, y=10)
    app.update()
    z = HoverZoom(app)
    z.show(thumb, buf.getvalue())
    assert z.label is not None and z.label.winfo_manager() == "place"
    z.hide()
    assert z.label.winfo_manager() == ""
    m = MapPanel(app)
    m.show_points([])
    m.show_points([{"lat": 5.35, "lon": -3.99, "label": "Elder A"}])


def test_print_is_announced(monkeypatch):
    from finance_app.core import printing
    seen = []
    printing.set_sink(seen.append)
    monkeypatch.setattr(printing, "_gdi_print", lambda images, title, rotate=False: "Office printer")
    from PIL import Image
    import tempfile, pathlib
    p = pathlib.Path(tempfile.mkdtemp()) / "x.png"
    Image.new("RGB", (10, 10)).save(p)
    printing.print_image(p, "Bill images")
    printing.set_sink(None)
    assert seen == ["Printed Bill images on Office printer"]
