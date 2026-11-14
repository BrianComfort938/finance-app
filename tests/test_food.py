import math

import pytest

from finance_app.tasks import food as F


def test_quantities_match_legacy_ceil_math():
    for total in range(0, 400):
        o = F.order_quantities(total)
        assert o.tchep == math.ceil(total / 2)
        assert o.alloco == math.ceil(total / 2)
        assert o.bessap == math.ceil(total * 0.75)
        assert o.ment_au_lait == math.ceil(total * 0.25)
    with pytest.raises(ValueError):
        F.order_quantities(-1)


def test_message_text_is_exactly_the_legacy_format():
    msg = F.vendor_message(101, "13/01")
    assert msg == ("-- COMMANDE POUR LE 13/01 -- \n Tchep au poulet: 51 \n Alloco au poulet avec des frites: 51 \n "
                   "Bessap: 76 \n Ment-au-lait: 26 \n Nous pouvons la prendre à 11h00 pile le 13/01")
    assert "à 12h30 pile le 14/01" in F.vendor_message(10, "14/01", pickup="12h30")


def test_default_rows():
    zc = F.default_rows(F.ZONE_CONFERENCES)
    assert [(r["name"], r["date"]) for r in zc] == [
        ("Aboisso", "13/01"), ("Grand-Bassam", "14/01"), ("Cocody", "15/01"), ("Dokui", "16/01")]
    assert len(F.default_rows(F.MLC)) == 1 and len(F.default_rows(F.OTHER)) == 1


def test_parse_headcount():
    assert F.parse_headcount(" 42 ") == 42
    assert F.parse_headcount(7) == 7
    for bad in ("", "x", "-3", "4.5"):
        with pytest.raises(ValueError):
            F.parse_headcount(bad)


PEOPLE = [
    {"missionary_id": "1", "zone": "ABOISSO", "status": "In-Field", "position": "Zone Leader"},
    {"missionary_id": "2", "zone": "Maffere", "status": "In-field", "position": "Companion"},
    {"missionary_id": "3", "zone": "ABOISSO", "status": "Released", "position": "Companion"},
    {"missionary_id": "4", "zone": "QUATRE ETAGES", "status": "In-Field", "position": "Sister Training Leader"},
    {"missionary_id": "5", "zone": "QUATRE ETAGE", "status": "In-Field", "position": "District Leader"},
    {"missionary_id": "6", "zone": "COCODY", "status": "MTC", "position": "Zone Leader"},
]


def test_zone_conference_totals_follow_the_old_sql_rules():
    totals = F.fetch_zone_conference_totals(PEOPLE)
    # in-field only, + 15 (14 office + 1) - REGEXP was a case-insensitive substring match
    assert totals == {"Aboisso": 2 + 15, "Grand-Bassam": 15, "Cocody": 15, "Dokui": 2 + 15}


def test_mlc_total():
    assert F.mlc_total(PEOPLE) == 2 + 14          # zone leader + sister training leader, in the field


def test_conference_locations_from_settings_and_zone_groups():
    locs = F.conference_locations([{"name": "Aboisso", "date": "20/02"}, {"name": "Yamoussoukro", "date": ""}],
                                  [{"name": "ABOISSO", "conference_group": "Aboisso"},
                                   {"name": "MAFFERE", "conference_group": "aboisso", "active": False}])
    assert [(l.name, l.date) for l in locs] == [("Aboisso", "20/02"), ("Yamoussoukro", "")]
    totals = F.fetch_zone_conference_totals(PEOPLE, locs)
    assert totals["Aboisso"] == 1 + 15            # only the grouped (active) zone counts now
    assert F.default_rows(F.ZONE_CONFERENCES, locs)[0] == {"name": "Aboisso", "date": "20/02", "total": ""}
    assert [l.name for l in F.conference_locations([], [])] == ["Aboisso", "Grand-Bassam", "Cocody", "Dokui"]


def test_fetch_headcounts_from_the_store(tmp_path):
    from finance_app.core.config import Config
    from finance_app.store import Store
    cfg = Config(path=tmp_path / "c.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    store = Store(cfg, data_dir=tmp_path)
    try:
        with pytest.raises(ValueError, match="No missionaries"):
            F.fetch_headcounts(store, F.MLC, cfg)
        store.replace_all("missionaries", PEOPLE)
        assert F.fetch_headcounts(store, F.MLC, cfg) == {F.MLC: 16}
        assert F.fetch_headcounts(store, F.ZONE_CONFERENCES, cfg)["Aboisso"] == 17
        with pytest.raises(ValueError):
            F.fetch_headcounts(store, F.OTHER, cfg)
    finally:
        store.close()
