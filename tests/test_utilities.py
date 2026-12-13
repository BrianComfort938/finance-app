import datetime as dt
import itertools
import random
from decimal import Decimal

import pytest

from finance_app.core.config import Config
from finance_app.core.runner import run_sync
from finance_app.store import Store
from finance_app.tasks import payments as pay
from finance_app.tasks import utilities as U
from finance_app.tasks.utilities import Bill


def B(name, amount, meter, due="12/11/25", kind=U.POWER):
    return Bill(name, amount, meter, due, kind)


@pytest.fixture
def cfg(tmp_path):
    c = Config(path=tmp_path / "c.json", use_keyring=False)
    c.set("finance.unit_code", "IVC01")
    c.set("finance.utility_prf_dept", "1389400")
    c.set("finance.utility_prf_account", "5868")
    c.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    return c


@pytest.fixture
def store(cfg, tmp_path):
    s = Store(cfg, data_dir=tmp_path)
    yield s
    s.close()


# ----------------------------------------------------------------------------- amounts / ids
def test_to_int_amount():
    assert U.to_int_amount(112270) == 112270
    assert U.to_int_amount(Decimal("112270.00")) == 112270
    assert U.to_int_amount("112270.00") == 112270
    assert U.to_int_amount("112,270 XOF") == 112270
    assert U.to_int_amount("1 234 500 FCFA") == 1234500
    with pytest.raises(ValueError):
        U.to_int_amount("n/a")


def test_format_meter_id():
    assert U.format_meter_id("031258311") == "031-258-311"
    assert U.format_meter_id("251312084000") == "251-312-084-000"
    assert U.format_meter_id("12345") == "12345"          # unknown length left alone
    assert U.quick_pay_lines([B("a", 5000, "031258311")]) == ["031-258-311 | 5000"]


def test_meters_from_rows_filters_and_dedupes():
    rows = [
        {"appt_name": "Cocody/Riviera ", "appt_code": 178, "power_meter_id": "044927342000", "water_meter_id": "031014393"},
        {"appt_name": "Dup", "appt_code": 179, "power_meter_id": "044927342000", "water_meter_id": "031014393"},
        {"appt_name": "Prepaid", "appt_code": 233, "power_meter_id": "PRE", "water_meter_id": "N/A"},
        {"appt_name": "Short", "appt_code": 1, "power_meter_id": "12345", "water_meter_id": "12345"},
        {"appt_name": "None", "appt_code": 2, "power_meter_id": None, "water_meter_id": None},
    ]
    power = U.meters_from_rows(rows, U.POWER)
    assert [m.meter_id for m in power] == ["044927342000"]
    assert power[0].label == "COCODY/RIVIERA #178"
    water = U.meters_from_rows(rows, U.WATER)
    assert [m.meter_id for m in water] == ["031014393", "12345"]       # water has no minimum length


def test_meters_from_the_apartments_table(store):
    store.insert("apartments", {"code": "178", "name": "COCODY/RIVIERA", "power_meter": "044927342000",
                                "water_meter": "031014393", "active": True})
    store.insert("apartments", {"code": "200", "name": "CLOSED", "power_meter": "044927342999", "active": False})
    store.insert("apartments", {"code": "201", "name": "NO METER"})
    power = U.load_meters(store, U.POWER)
    assert [(m.label, m.meter_id) for m in power] == [("COCODY/RIVIERA #178", "044927342000")]   # inactive skipped
    assert [m.meter_id for m in U.load_meters(store, U.WATER)] == ["031014393"]


def test_vendor_for_uses_the_vendors_table(store):
    assert U.vendor_for(None, U.POWER) == (U.VENDORS[U.POWER], "03")
    assert U.vendor_for(store, U.WATER) == ("SODECI", "03")              # nothing set up yet
    store.insert("vendors", {"name": "Sodeci Abidjan", "kind": "SODECI", "default_account": "23"})
    assert U.vendor_for(store, U.WATER) == ("SODECI ABIDJAN", "23")


# ----------------------------------------------------------------------------- optimiser
def _brute(amounts, target):
    best = 0
    for r in range(len(amounts) + 1):
        for combo in itertools.combinations(amounts, r):
            s = sum(combo)
            if best < s <= target:
                best = s
    return best


def test_closest_subset_matches_brute_force():
    rng = random.Random(7)
    for _ in range(60):
        amounts = [rng.randint(1, 60) for _ in range(rng.randint(0, 9))]
        target = rng.randint(1, 150)
        bills = [B(f"a{i}", a, f"m{i}") for i, a in enumerate(amounts)]
        total, chosen = U.closest_subset(bills, target)
        assert total == _brute(amounts, target)
        assert sum(b.amount for b in chosen) == total
        assert len({id(b) for b in chosen}) == len(chosen)


def test_closest_subset_realistic_size_is_fast():
    amounts = [112270, 37340, 55610, 129110, 141620, 7485, 13845, 65420, 153710, 76875, 214030, 352135,
               62405, 16430, 189725, 99000, 45000, 23000, 87000, 150000]
    bills = [B(f"a{i}", a, f"m{i}") for i, a in enumerate(amounts)]
    total, chosen = U.closest_subset(bills, 1_990_000)
    assert total <= 1_990_000 and total == sum(b.amount for b in chosen)
    assert total >= 1_900_000


def test_closest_subset_edge_cases():
    assert U.closest_subset([], 1000) == (0, [])
    assert U.closest_subset([B("a", 5000, "m")], 1000) == (0, [])       # too big
    assert U.closest_subset([B("a", 5, "m")], 0) == (0, [])
    total, chosen = U.closest_subset([B("a", 1000, "m")], 1000)
    assert total == 1000 and len(chosen) == 1


# ----------------------------------------------------------------------------- documents
def test_chunk_pairs():
    bills = [B(str(i), 1, str(i)) for i in range(5)]
    chunks = U.chunk_pairs(bills)
    assert [len(c) for c in chunks] == [2, 2, 1]
    assert U.chunk_pairs([]) == []


def test_prf_cells():
    chunk = [B("Cocody/Riviera #178", 141620, "044927342000"), B("Mission Home #190", 352135, "044035339000")]
    cells = U.prf_cells(chunk, U.POWER, "IVC01", "1389400", "5868")
    assert cells["I18"] == "COMPAGNIE IVOIRIENNE D'ELECTRICITE"
    assert cells["B39"] == 1 and cells["B40"] == 2
    assert cells["C39"] == "IVC01" and cells["D40"] == "1389400" and cells["E39"] == "5868"
    assert cells["L39"] == "POWER BILL PAYMENT FOR COCODY/RIVIERA #178"
    assert cells["S40"] == 352135
    water = U.prf_cells(chunk[:1], U.WATER, "IVC01", "d", "a")
    assert water["I18"] == "SODECI" and water["L39"].startswith("WATER BILL PAYMENT FOR")
    assert "B40" not in water


def test_info_cells():
    chunk = [B("A #1", 100, "111", "01/01/26"), B("B #2", 200, "222", "02/01/26")]
    cells = U.info_cells(chunk, U.WATER)
    assert cells == {"A2": "WATER", "B2": "111", "C2": "A #1", "D2": 100, "E2": "01/01/26",
                     "A3": "WATER", "B3": "222", "C3": "B #2", "D3": 200, "E3": "02/01/26"}


def test_check_words_short_and_long():
    first, second = U.check_words(1234)
    assert first == "Mille deux cent trente-quatre francs" and second is None
    long_total = 987_654_321          # long French wording
    first, second = U.check_words(long_total)
    assert second is not None
    assert len(first) <= U.CHECK_WORDS_WIDTH
    assert second.endswith("francs")
    assert (first + " " + second).startswith("Neuf cent quatre-vingt-sept millions")


def test_check_cells():
    d = dt.date(2026, 3, 5)
    cells = U.check_cells(154_020, U.POWER, d)
    assert cells["A1"] == "#154,020#"
    assert cells["E1"] == "COMPAGNIE IVOIRIENNE D'ELECTRICITE"
    assert cells["F1"] == "05/03/2026"
    assert cells["C1"].endswith("francs") and "D1" not in cells
    assert "D1" in U.check_cells(987_654_321, U.WATER, d)


def test_check_back_and_description():
    one = [B("A #1", 1, "111")]
    two = one + [B("B #2", 2, "222")]
    assert U.check_back_cells(one) == {"A3": "111"}
    assert U.check_back_cells(two) == {"A3": "111", "A5": "222"}
    assert U.check_description(two) == "POST PAID BILL PAYMENT FOR A #1 & B #2"


def test_check_record():
    rec = U.check_record([B("A #1", 1000, "111"), B("B #2", 500, "222", kind=U.POWER)], "CIE", 42, "03",
                         dt.date(2026, 3, 5))
    assert rec["check_number"] == "42" and rec["amount"] == 1500 and rec["date"] == "2026-03-05"
    assert rec["payment_type"] == "utility" and rec["status"] == "drafted" and rec["vendor"] == "CIE"
    assert [(l["amount"], l["account"]) for l in rec["lines"]] == [(1000, "03"), (500, "03")]
    assert rec["description"] == "POST PAID BILL PAYMENT FOR A #1 & B #2"


def test_csv_export(tmp_path):
    p = tmp_path / "PRF.csv"
    n = U.write_bills_csv(p, [B("COCODY/RIVIERA #178", 141620, "044927342000", "12/11/25")])
    assert n == 1
    lines = p.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "PRF_LINE,AMOUNT,METER_NUMBER"
    assert lines[1] == "POST-PAID POWER BILL PAYMENT - COCODY/RIVIERA #178 DATED 12/11/25,141620,044927342000"


# ----------------------------------------------------------------------------- stored bills
def test_save_bills_skips_existing_and_duplicates(store):
    store.insert("utility_bills", {"kind": "power", "meter": "111", "due_date": "01/01/26", "amount": 100,
                                   "status": "unpaid"})
    bills = [B("A", 150, "111", "01/01/26"),          # already stored -> amount refreshed
             B("B", 200, "222", "01/01/26"),
             B("B", 200, "222", "01/01/26")]          # duplicate in the same batch
    assert U.save_bills(store, bills) == 1
    rows = {r["meter"]: r for r in store.list("utility_bills")}
    assert set(rows) == {"111", "222"} and rows["111"]["amount"] == 150
    assert rows["222"]["status"] == "unpaid" and rows["222"]["kind"] == "power"
    assert all(b.record_id for b in bills)


def test_load_unpaid_and_ignore(store):
    U.save_bills(store, [B("A #1", 5000, "111", "x", U.WATER), B("P #2", 7000, "999", "x", U.POWER)])
    bills = U.load_unpaid_bills(store, U.WATER)
    assert [(b.apartment, b.amount, b.kind) for b in bills] == [("A #1", 5000, U.WATER)]
    assert U.remove_bills(store, bills) == 1
    assert U.load_unpaid_bills(store, U.WATER) == []
    assert store.find_one("utility_bills", meter="111")["status"] == "ignored"      # kept, never deleted


def test_set_bill_status_stores_an_unsaved_bill(store):
    b = B("A", 10, "555", "y")
    U.set_bill_status(store, [b], "paid", 77)
    r = store.find_one("utility_bills", meter="555")
    assert r["status"] == "paid" and r["check_number"] == "77" and b.record_id == r["id"]


# ----------------------------------------------------------------------------- images
def test_combine_bill_images_saves_both_orientations(tmp_path):
    from PIL import Image

    img_dir = tmp_path / "imgs"
    img_dir.mkdir()
    Image.new("RGB", (200, 300), "white").save(img_dir / "111.jpg")
    Image.new("RGB", (100, 150), "white").save(img_dir / "222.jpg")

    single = U.combine_bill_images(["111"], tmp_path / "one.jpg", image_dir=img_dir)
    assert Image.open(single).size == (200, 300)

    horiz = U.combine_bill_images(["111", "222"], tmp_path / "h.jpg", "horizontal", image_dir=img_dir)
    w, h = Image.open(horiz).size            # second image scaled to height 300 -> width 200
    assert (w, h) == (200 + 200 + 20, 300)

    vert = U.combine_bill_images(["111", "222"], tmp_path / "v.jpg", "vertical", image_dir=img_dir)
    assert Image.open(vert).size == (200, 300 + 300 + 20)

    with pytest.raises(FileNotFoundError):
        U.combine_bill_images(["999"], tmp_path / "x.jpg", image_dir=img_dir)


# ----------------------------------------------------------------------------- create flow (no Excel/printer)
def test_create_prf_and_checks_flow(monkeypatch, cfg, store):
    outputs = []
    monkeypatch.setattr(U, "render_and_output",
                        lambda cfg, template, cells, label, printer=None, **k: outputs.append((template.name, cells, label)))
    monkeypatch.setattr(pay, "print_check_template",
                        lambda ctx, cfg, excel, template, cells, label: outputs.append((template.name, cells, label)))
    printed = []
    monkeypatch.setattr(U, "print_bill_images", lambda cfg, ids: printed.append(list(ids)))
    bills = [B("A #1", 1000, "111"), B("B #2", 2000, "222"), B("C #3", 3000, "333")]
    U.save_bills(store, bills)

    # check 1 keeps the suggested number (default), check 2 was really number 205
    results, bridge = run_sync(U.create_prf_and_checks, cfg, bills, U.POWER, 100,
                               store=store, printer=object(), answers=["100", "205"])
    assert [r["check_number"] for r in results] == [100, 205]
    assert [r["total"] for r in results] == [3000, 3000]
    assert printed == [["111", "222"], ["333"]]

    templates = [o[0] for o in outputs]
    assert templates == ["prf_template.xlsx", "info.xlsx", "check_template.xlsx", "check-back-template.xlsx"] * 2
    prf = outputs[0][1]
    assert prf["D39"] == "1389400" and prf["E39"] == "5868" and prf["C39"] == "IVC01"
    assert prf["I18"] == "COMPAGNIE IVOIRIENNE D'ELECTRICITE" and outputs[2][1]["E1"] == prf["I18"]

    checks = sorted(store.list("checks"), key=lambda r: r["check_number"])
    assert [(c["check_number"], c["amount"], c["payment_type"]) for c in checks] == \
        [("100", 3000, "utility"), ("205", 3000, "utility")]
    assert checks[0]["vendor"] == "COMPAGNIE IVOIRIENNE D'ELECTRICITE" and checks[0]["date"] == dt.date.today().isoformat()
    assert checks[0]["description"] == "POST PAID BILL PAYMENT FOR A #1 & B #2" and len(checks[0]["lines"]) == 2
    paid = {r["meter"]: (r["status"], r["check_number"]) for r in store.list("utility_bills")}
    assert paid == {"111": ("paid", "100"), "222": ("paid", "100"), "333": ("paid", "205")}


def test_create_flow_survives_store_error_and_missing_screenshot(monkeypatch, cfg, store):
    monkeypatch.setattr(U, "render_and_output", lambda *a, **k: None)
    monkeypatch.setattr(pay, "print_check_template", lambda *a, **k: None)

    def no_image(cfg, ids):
        raise FileNotFoundError("Bill screenshot not found: 111.jpg")
    monkeypatch.setattr(U, "print_bill_images", no_image)

    def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr(store, "insert", boom)

    results, bridge = run_sync(U.create_prf_and_checks, cfg, [B("A", 1, "111")], U.WATER, 7,
                               store=store, printer=object())
    assert results[0]["check_number"] == 7
    levels = [lvl for lvl, _ in bridge.messages]
    assert "error" in levels and "warn" in levels


def test_create_flow_validates_before_printing(monkeypatch, cfg, store):
    called = []
    monkeypatch.setattr(U, "render_and_output", lambda *a, **k: called.append(1))
    with pytest.raises(ValueError):
        run_sync(U.create_prf_and_checks, cfg, [], U.POWER, 1, store=store, printer=object())
    with pytest.raises(RuntimeError, match="Storage"):
        run_sync(U.create_prf_and_checks, cfg, [B("A", 1, "1")], U.POWER, 1, printer=object())
    assert called == []                       # nothing was printed
