import csv

import pytest

from finance_app.core.config import Config
from finance_app.store import Store
from finance_app.tasks import prepaid as P

ROWS = [   # old MySQL rows (still accepted, e.g. from an export)
    {"id": 7, "appt_code": "178", "appt_name": "Cocody/Riviera ", "prepaid_power_bol": 1, "power_meter_id": "0123"},
    {"id": 8, "appt_code": "204", "appt_name": "Bonoua", "prepaid_power_bol": 1},      # no meter column
]


@pytest.fixture
def store(tmp_path):
    cfg = Config(path=tmp_path / "c.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    s = Store(cfg, data_dir=tmp_path)
    yield s
    s.close()


def test_apartments_from_rows_handles_missing_columns():
    apts = P.apartments_from_rows(ROWS + [{}])
    assert len(apts) == 2
    assert (apts[0].id, apts[0].code, apts[0].name, apts[0].meter) == ("7", "178", "Cocody/Riviera", "0123")
    assert apts[1].meter == ""
    # no columns at all except a first one
    only_id = P.apartments_from_rows([{"id": 3}])[0]
    assert only_id.id == "3" and only_id.name == "" and only_id.code == ""


def test_apartments_from_store_rows():
    a = P.apartments_from_rows([{"id": "ab12", "code": "178", "name": "COCODY/RIVIERA", "power_meter": "0444",
                                 "house_id": "H178"}])[0]
    assert (a.id, a.code, a.name, a.meter, a.house_id) == ("178", "178", "COCODY/RIVIERA", "0444", "H178")


def test_counts_match_house_id_then_first_column_then_code():
    apts = P.apartments_from_rows(ROWS)
    P.apply_counts(apts, {"178": 4, "8": 2})
    assert [a.occupants for a in apts] == [4, 2]      # '7' absent -> falls back to code 178; '8' matches id
    a = P.apartments_from_rows([{"code": "178", "name": "X", "house_id": "H1"}])
    P.apply_counts(a, {"H1": 3, "178": 9})
    assert a[0].occupants == 3


def test_math():
    assert P.default_weekly(4, 3000) == 12000
    assert P.default_weekly(4, None) is None
    assert P.period_total(12000, 6) == 72000
    assert P.period_total(None, 6) is None
    apts = P.apartments_from_rows(ROWS)
    apts[0].occupants, apts[1].occupants = 4, 2
    P.recalc(apts, 3000)
    assert [a.weekly for a in apts] == [12000, 6000]
    apts[1].weekly, apts[1].manual = 9999, True        # typed by the user - kept on recalculation
    P.recalc(apts, 4000)
    assert [a.weekly for a in apts] == [16000, 9999]
    assert P.grand_total(apts, 6) == (16000 + 9999) * 6
    P.recalc(apts, None)                                # blank rate clears the estimate, manual stays
    assert [a.weekly for a in apts] == [None, 9999]
    assert P.grand_total(apts, 6) == 9999 * 6


def test_occupant_counts():
    assert P.occupant_counts([{"house_id": "178"}, {"house_id": " 178 "}, {"house_id": None}, {"house_id": "204"}]) \
        == {"178": 2, "204": 1}


def test_fetch_from_the_store(store):
    store.insert("apartments", {"code": "178", "name": "COCODY/RIVIERA", "prepaid_power": True, "active": True,
                                "power_meter": "0123"})
    store.insert("apartments", {"code": "204", "name": "BONOUA", "prepaid_power": False})
    store.insert("apartments", {"code": "300", "name": "CLOSED", "prepaid_power": True, "active": False})
    store.replace_all("missionaries", [{"missionary_id": "1", "house_id": "178"}, {"missionary_id": "2", "house_id": "178"},
                                       {"missionary_id": "3", "house_id": "204"}])
    apts = P.fetch_prepaid(store)
    assert [(a.code, a.occupants, a.meter) for a in apts] == [("178", 2, "0123")]


def test_csv_written_once_with_all_rows(tmp_path):
    apts = P.apartments_from_rows(ROWS)
    apts[0].occupants = 4
    P.recalc(apts, 3000)
    out = tmp_path / "p.csv"
    assert P.write_csv(out, apts, 6) == 2
    rows = list(csv.DictReader(open(out, encoding="utf-8")))
    assert list(rows[0].keys()) == P.CSV_FIELDS
    assert rows[0]["ID"] == "7" and rows[0]["estimated_weekly_energy_cost"] == "12000"
    assert rows[0]["total_period_cost"] == "72000" and rows[0]["meter_number"] == "0123"
    assert rows[1]["estimated_weekly_energy_cost"] == "0" or rows[1]["estimated_weekly_energy_cost"] == ""
    assert P.to_tsv(apts, 6).splitlines()[0].split("\t") == P.CSV_FIELDS
