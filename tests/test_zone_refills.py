import pytest

from finance_app.core.config import Config
from finance_app.core.runner import HeadlessBridge, TaskContext
from finance_app.tasks import zone_refills as z


def test_refill_standard_cases():
    # balance 50,000 -> diff 25,000 -> base 25,000 -> 6% buffer = 26,500; sheet then shows 75,000
    assert z.compute_refill(50000) == (26500, 75000)
    # 52,300 -> diff 22,700 -> base 20,000 -> 21,200 ; leftover 2,700 stays -> 75,000-2,700 = 72,300
    assert z.compute_refill(52300) == (21200, 72300)
    # just under the trigger: diff 5,100 -> base 5,000 -> 5,300
    assert z.compute_refill(69900) == (5300, 74900)


def test_refill_not_needed():
    assert z.compute_refill(70000) == (None, None)       # not below the trigger
    assert z.compute_refill(75000) == (None, None)
    assert z.compute_refill(0) == (None, None)           # zero = no data (legacy: 0 < balance)
    assert z.compute_refill(-500) == (None, None)
    assert z.compute_refill("abc") == (None, None)
    assert z.compute_refill(None) == (None, None)


def test_refill_accepts_strings_and_custom_params():
    assert z.compute_refill("50,000") == (26500, 75000)
    assert z.compute_refill(40000, target=60000, trigger_below=50000, round_to=1000, buffer_pct=0) == (20000, 60000)
    assert z.compute_refill(44000, target=60000, trigger_below=50000, round_to=10000, buffer_pct=10) == (11000, 54000)


def test_notes_text_and_labels():
    assert z.notes_text("COCODY", 26500) == "Cocody zone travel fund recharge of 26,500 XOF with 6% buffer"
    assert z.senior_comp_label("Kone", "Jean", 123) == "Kone, Jean (123)"


def test_xpath_literal():
    assert z.xpath_literal("Kone, Jean (1)") == "'Kone, Jean (1)'"
    assert z.xpath_literal("O'Neil") == '"O\'Neil"'
    both = z.xpath_literal("a'b\"c")
    assert both.startswith("concat(")


def test_build_zones_matches_sheets_case_insensitively():
    leaders = [
        {"missionary_last_name": "Kone", "missionary_first_name": "Jean", "zone": "Cocody", "missionary_id": 1},
        {"missionary_last_name": "Aka", "missionary_first_name": "Marie", "zone": "QUATRE ETAGE", "missionary_id": 2},
        {"missionary_last_name": "Zed", "missionary_first_name": "Ann", "zone": "Nowhere", "missionary_id": 3},
    ]
    zones, missing = z.build_zones(leaders, {"COCODY": "sheetA", "QUATRE ETAGE": "sheetB"})
    assert [x["zone"] for x in zones] == ["Cocody", "QUATRE ETAGE"]
    assert zones[0]["sheet_id"] == "sheetA" and zones[0]["senior_comp"] == "Kone, Jean (1)"
    assert missing == ["Nowhere"]


def test_parse_script_response():
    assert z.parse_script_response({"response": {"result": {"travel": 5}}}) == {"travel": 5}
    assert z.parse_script_response({"response": {}}) is None
    with pytest.raises(RuntimeError, match="boom"):
        z.parse_script_response({"error": {"details": [{"errorMessage": "boom"}]}})
    with pytest.raises(RuntimeError, match="nope"):
        z.parse_script_response({"error": {"message": "nope"}})


def _store(tmp_path):
    from finance_app.store import Store
    cfg = Config(path=tmp_path / "c.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    return cfg, Store(cfg, data_dir=tmp_path)


def test_zone_leaders_from_the_missionary_list(tmp_path):
    cfg, store = _store(tmp_path)
    try:
        store.replace_all("missionaries", [
            {"missionary_id": "1", "last_name": "Kone", "first_name": "J", "zone": "COCODY", "status": "In-Field",
             "position_abbreviation": "ZLL"},
            {"missionary_id": "2", "last_name": "Ade", "first_name": "M", "zone": "COCODY", "status": "In-Field",
             "position_abbreviation": "ZL2"},                                     # junior companion
            {"missionary_id": "3", "last_name": "Bah", "first_name": "N", "zone": "ALEPE", "status": "in-field",
             "position_abbreviation": "zll"},
            {"missionary_id": "4", "last_name": "Old", "first_name": "X", "zone": "DOKUI", "status": "Released",
             "position_abbreviation": "ZLL"},
        ])
        leaders = z.fetch_zone_leaders(store)
        assert [(r["zone"], r["missionary_last_name"], r["missionary_id"]) for r in leaders] == \
            [("ALEPE", "Bah", "3"), ("COCODY", "Kone", "1")]
    finally:
        store.close()


def test_zone_sheets_table_first_then_settings(tmp_path):
    cfg, store = _store(tmp_path)
    try:
        cfg.set("google.zone_sheets", {"COCODY": "old", "MARCORY": "m1"})
        store.insert("zones", {"name": "Cocody", "sheet_id": "new", "active": True})
        store.insert("zones", {"name": "DOKUI", "sheet_id": "d1", "active": False})
        assert z.zone_sheets(store, cfg) == {"COCODY": "new", "MARCORY": "m1"}
    finally:
        store.close()


def test_refill_records(tmp_path):
    cfg, store = _store(tmp_path)
    try:
        zone = {"zone": "COCODY", "senior_comp": "K, J (1)", "travel": 50000, "health": 1, "refill": 26500,
                "new_balance": 75000}
        z.record_refill(store, zone, "paid")
        z.record_refill(store, zone, "sheet updated")
        rows = store.list("zone_refills")
        assert len(rows) == 1 and rows[0]["status"] == "sheet updated" and rows[0]["amount"] == 26500
        z.record_refill(None, zone, "failed")                    # no store: nothing happens
    finally:
        store.close()


def test_token_path_is_separate_from_receipts_token(tmp_path):
    cfg = Config(path=tmp_path / "c.json", use_keyring=False)
    assert z.token_path(cfg).name == "token_zone_refill.pkl"
    cfg.set("google.token_file", str(tmp_path / "x" / "my.tok"))
    assert z.token_path(cfg).name == "my_zone_refill.tok"


def test_refill_params_from_config(tmp_path):
    cfg = Config(path=tmp_path / "c.json", use_keyring=False)
    assert z.refill_params(cfg) == dict(target=75000, trigger_below=70000, round_to=5000, buffer_pct=6.0)
    cfg.set("zone_refill.buffer_pct", 0)
    assert z.refill_params(cfg)["buffer_pct"] == 0.0


def test_scan_zones_with_fake_google(tmp_path, monkeypatch):
    cfg, store = _store(tmp_path)
    cfg.set("google.zone_sheets", {"COCODY": "s1", "DOKUI": "s2", "ALEPE": "s3"})
    monkeypatch.setattr(z, "fetch_zone_leaders", lambda st: [
        {"missionary_last_name": "K", "missionary_first_name": "J", "zone": "Cocody", "missionary_id": 1},
        {"missionary_last_name": "A", "missionary_first_name": "M", "zone": "Dokui", "missionary_id": 2},
        {"missionary_last_name": "B", "missionary_first_name": "N", "zone": "Alepe", "missionary_id": 3},
    ])
    monkeypatch.setattr(z, "get_google_creds", lambda ctx, cfg: object())

    def fake_read(creds, script_id, sheet_id):
        if sheet_id == "s3":
            raise RuntimeError("sheet missing")
        return {"travel": 50000 if sheet_id == "s1" else 72000, "health": 10000}

    monkeypatch.setattr(z, "read_balances", fake_read)
    seen = []
    ctx = TaskContext(HeadlessBridge())
    out = z.scan_zones(ctx, cfg, on_zone=seen.append, store=store)
    store.close()
    by = {r["zone"]: r for r in out}
    assert by["Cocody"]["refill"] == 26500 and by["Cocody"]["new_balance"] == 75000
    assert by["Dokui"]["refill"] is None and by["Dokui"]["status"].startswith("OK")
    assert by["Alepe"]["status"].startswith("Error")
    assert len(seen) == 3


def test_update_sheets_writes_only_confirmed_rows(tmp_path, monkeypatch):
    cfg = Config(path=tmp_path / "c.json", use_keyring=False)
    cfg.set("google.apps_script_id", "SCRIPT")
    monkeypatch.setattr(z, "get_google_creds", lambda ctx, cfg: "creds")
    calls = []
    monkeypatch.setattr(z, "write_solde", lambda c, sid, sheet, bal: calls.append(("solde", sheet, bal)))
    monkeypatch.setattr(z, "clear_rows", lambda c, sid, sheet: calls.append(("clear", sheet)))
    zones = [{"zone": "A", "sheet_id": "s1", "new_balance": 75000}, {"zone": "B", "sheet_id": "s2", "new_balance": None}]
    n = z.update_sheets(TaskContext(HeadlessBridge()), cfg, zones, clear=True)
    assert n == 1 and calls == [("clear", "s1"), ("solde", "s1", 75000)]


def test_scan_needs_the_store(tmp_path):
    cfg = Config(path=tmp_path / "c.json", use_keyring=False)
    with pytest.raises(RuntimeError, match="Storage"):
        z.scan_zones(TaskContext(HeadlessBridge()), cfg)


def test_balance_after_matches_compute_refill():
    for bal in (50000, 52300, 69900, 61234):
        amount, new = z.compute_refill(bal)
        assert z.balance_after(bal, amount) == new or abs(z.balance_after(bal, amount) - new) <= 1


def test_fill_payment_types_amount_and_notes():
    from unittest.mock import MagicMock
    driver = MagicMock()
    zone = {"zone": "COCODY", "senior_comp": "Kone, Jean (1)", "refill": 26500}
    assert z.fill_payment(driver, zone, 6) is True
    typed = [c.args[0] for c in driver.find_element.return_value.send_keys.call_args_list if isinstance(c.args[0], str)]
    assert "ZONE TRAVEL FUND RECHARGE" in typed and "26500" in typed
    assert "Cocody zone travel fund recharge of 26,500 XOF with 6% buffer" in typed
