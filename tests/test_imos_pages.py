"""The IMOS pages as they were in December 2026: dropdown matching, the journal and vendor list readers,
the vendor sync, and (when Chrome is installed) the journal filler on a copy of the new form's markup.
The markup below is a small hand-made copy of the real pages' structure, with made-up names."""
import pytest

from finance_app.core import accounts
from finance_app.core.config import Config
from finance_app.core.runner import HeadlessBridge, TaskContext
from finance_app.store import Store
from finance_app.tasks import imos
from finance_app.tasks import payments as pay
from finance_app.tasks import transfer

ACCOUNTS = ["Select an account", "1388 000 5102 Travel – Admin", "1388 000 5461 Bank Fees",
            "1388 400 5102 Travel – In field", "1388 400 5862 Rent – Young Missionaries",
            "1388 480 5862 Rent – Senior Missionaries", "1388 900 1020-B01320 Mission Bank Account",
            "1388 900 1925 Security Deposits", "1388 900 19250 Not A Real Account"]


# ----------------------------------------------------------------------------- dropdowns
def test_pick_option_order():
    assert imos.pick_option(ACCOUNTS, label="1388 400 5862 Rent - Young Missionaries") == 4    # dash kinds alike
    assert imos.pick_option(ACCOUNTS, numbers="1388 900 1925") == 7                         # not ...19250
    assert imos.pick_option(ACCOUNTS, label="1389 400 5862 Rent (Support)", numbers="1389 400 5862",
                            loose="400 5862") == 4                                          # other GLBU and name
    assert imos.pick_option(ACCOUNTS, loose="5102") is None                                 # two of them: ask
    assert imos.pick_option(ACCOUNTS, name="bank fees") == 2
    assert imos.pick_option(ACCOUNTS, numbers="1388 600 5772", loose="600 5772") is None


def test_every_seed_account_is_found_in_the_new_journal_list():
    full = ACCOUNTS + ["1388 000 5170 Vehicle Gasoline", "1388 000 5200 Operating Materials and Supplies",
                       "1388 000 5221 Teaching Literature and Supplies", "1388 000 5370 Telephone and Internet",
                       "1388 000 5379 Postage and Mailing", "1388 000 5496 Luncheons, Socials, and Hosting",
                       "1388 000 5500 Miscellaneous", "1388 000 5700 Small Office Equipment",
                       "1388 000 5776 Small Office Equipment Maintenance",
                       "1388 000 5860 Small Purchases/Services for Mission Home and Offi",
                       "1388 000 5862 Rent – Admin", "1388 000 5868 Utilities – Admin",
                       "1388 400 5221 Book of Mormon (IMOS orders only)",
                       "1388 400 5700 Furnishings – Young Missionaries",
                       "1388 400 5868 Utilities – Young Missionaries", "1388 400 5920 Charitable Assistance",
                       "1388 400 5930 Food and Personal Items", "1388 480 5700 Furnishings – Senior Missionaries",
                       "1388 480 5868 Utilities – Senior Missionaries", "1388 600 5480 Vehicle Taxes and Fees",
                       "1388 600 5700 Vehicle Equipment", "1388 600 5772 Vehicle Maintenance and Repairs",
                       "1388 900 5102 Travel – Baggage, Visa and Other", "1388 900 5949 Missionary Medical"]
    for a in accounts.all_accounts():                         # the built-in chart, with the default GLBU 1389
        i = imos.pick_option(full, **imos.account_choice(a, "1389"))
        assert i is not None and f" {a.dept} {a.acct} " in f" {full[i]}".replace("-", " "), a.code


def test_bank_choice_from_any_setting():
    for setting in ("1388 900 1020-B01320 Mission Bank Account", "1389 900 1020 Mission Bank Account",
                    "900 1020", "1020", "", "Mission Bank Account"):
        assert imos.pick_option(ACCOUNTS, **imos.bank_choice(setting)) == 6, setting
    assert imos.pick_option(ACCOUNTS, **imos.bank_choice("1388 900 9999")) is None


# ----------------------------------------------------------------------------- journal list
JOURNAL_LIST = """<html><body><h1 class="eden-headings-h1">Journal Entries</h1>
<table role="grid"><thead><tr><th>Reference #</th><th>Description</th><th>Status</th><th>Status Date</th>
<th>Cover Sheet</th><th>Delete</th></tr>
<tr><td><input aria-label="Reference #"></td><td><input aria-label="Description"></td>
<td><select aria-label="Status"><option>Submitted</option><option>Posted</option></select></td><td></td><td></td>
<td></td></tr></thead><tbody>
<tr><td><a href="https://imos.churchofjesuschrist.org/journals/#!/view/9003">1388J 1454</a></td>
<td>LANDLORD ONE - 3 MONTHS RENT APT - CHQ#3886230</td><td>Submitted</td><td>12 Dec 2026</td>
<td><a aria-label="Print Cover Sheet 1388J 1454" href="https://imos.churchofjesuschrist.org/journals/#!/coversheet/9003"></a></td><td></td></tr>
<tr><td><a href="https://imos.churchofjesuschrist.org/journals/#!/view/9002">1388J 1453</a></td>
<td>COMPANY TWO - BUSES - CHQ#38862301</td><td>Submitted</td><td>12 Dec 2026</td><td></td><td></td></tr>
<tr><td><a href="https://imos.churchofjesuschrist.org/journals/#!/view/9001">1388J 1399</a></td>
<td>LANDLORD ONE - OLD TRY - CHQ3886230</td><td>Posted</td><td>01 Dec 2026</td><td></td><td></td></tr>
<tr><td><a href="https://imos.churchofjesuschrist.org/journals/#!/view/9000">1388J 1398</a></td>
<td>WORKING FUND REPLENISH</td><td>Posted</td><td>30 Nov 2026</td><td></td><td></td></tr>
</tbody></table></body></html>"""


def test_journal_list_reader():
    rows = imos.journal_rows(JOURNAL_LIST)
    assert [r["ref"] for r in rows] == ["1388J 1454", "1388J 1453", "1388J 1399", "1388J 1398"]
    assert rows[0] == {"ref": "1388J 1454", "id": "9003", "description": "LANDLORD ONE - 3 MONTHS RENT APT - CHQ#3886230",
                       "status": "Submitted", "date": "12 Dec 2026"}
    assert imos.find_journal_ref(JOURNAL_LIST, "3886230") == "1388J 1454"     # newest, not ...2301
    assert imos.find_journal_ref(JOURNAL_LIST, "38862301") == "1388J 1453"
    assert imos.find_journal_ref(JOURNAL_LIST, "1") == "" and imos.find_journal_ref(JOURNAL_LIST, "") == ""


# ----------------------------------------------------------------------------- vendors
VENDOR_LIST = """<html><body><table class="vendors-list-table imos-table">
<tr><th>Name<span>vendors.vendors-list.table-header.vendor-name-short</span></th><th>Description</th>
<th>Remit to Address</th><th>Type <select><option>All</option><option>General</option></select></th>
<th>Presets</th><th></th></tr>
<tr><td><a ng-click="$ctrl.vendorNameClick(vendor)">Adisc Limited (12680)</a></td><td></td>
<td>Yopougon Abidjan,</td><td>General</td><td></td><td></td></tr>
<tr><td><a ng-click="$ctrl.vendorNameClick(vendor)">Landlord One (13319)</a></td><td>TOWN 5 APT</td>
<td>Cocody Abidjan, 1</td><td>Landlord</td><td></td><td></td></tr>
<tr><td><a ng-click="$ctrl.vendorNameClick(vendor)">Sodeci (2001)</a></td><td></td><td>Abidjan</td>
<td>Utility</td><td></td><td></td></tr>
<tr><td><a ng-click="$ctrl.vendorNameClick(vendor)">Landlord One (13320)</a></td><td>TOWN 6 APT</td>
<td>Cocody Abidjan, 2</td><td>Landlord</td><td></td><td></td></tr>
</table></body></html>"""


def test_vendor_list_reader_and_names():
    rows = imos.vendor_rows(VENDOR_LIST)
    assert [(r["label"], r["name"], r["number"], r["kind"]) for r in rows] == [
        ("Adisc Limited (12680)", "Adisc Limited", "12680", "General"),
        ("Landlord One (13319)", "Landlord One", "13319", "Landlord"),
        ("Sodeci (2001)", "Sodeci", "2001", "Utility"),
        ("Landlord One (13320)", "Landlord One", "13320", "Landlord")]
    assert rows[1]["description"] == "TOWN 5 APT"
    assert imos.name_key("SHELEM CONSULTING & SERVICES") == imos.name_key("Shelem Consulting and Services (11558)")
    assert imos.name_key("ADISC-LIMITED") == imos.name_key("Adisc Limited (12680)") == "adisc limited"
    labels = [r["label"] for r in rows]
    assert imos.vendor_choice(labels, "ADISC-LIMITED") == 0
    assert imos.vendor_choice(labels, "LANDLORD ONE") == 1                  # same name twice: the first
    assert imos.vendor_choice(labels, "x", imos_name="Landlord One (13320)") == 3
    assert imos.vendor_choice(labels, "ADISC") == 0                         # the only one containing it
    assert imos.vendor_choice(labels, "NOBODY") is None


@pytest.fixture
def store(tmp_path):
    cfg = Config(path=tmp_path / "c.json", use_keyring=False)
    cfg.set("storage", {"primary": "local", "backends": [
        {"id": "local", "kind": "sql", "dialect": "sqlite", "path": str(tmp_path / "t.db"), "enabled": True}]})
    s = Store(cfg, data_dir=tmp_path)
    yield s
    s.close()


def test_sync_vendors_links_and_adds_without_touching_the_rest(store):
    store.insert_many("vendors", [{"name": "SODECI", "kind": "SODECI", "default_account": "03"},
                                  {"name": "MY PLUMBER", "kind": "General"}])
    rows = imos.vendor_rows(VENDOR_LIST)
    assert imos.sync_vendors(store, rows) == {"linked": 1, "added": 3, "on_imos": 4}
    by_name = {v["name"]: v for v in store.list("vendors")}
    assert set(by_name) == {"SODECI", "MY PLUMBER", "ADISC LIMITED", "LANDLORD ONE", "LANDLORD ONE (13320)"}
    sodeci = by_name["SODECI"]
    assert (sodeci["imos_name"], sodeci["kind"], sodeci["default_account"]) == ("Sodeci (2001)", "SODECI", "03")
    assert by_name["LANDLORD ONE"]["kind"] == "Landlord" and by_name["LANDLORD ONE"]["notes"] == "TOWN 5 APT"
    assert not by_name["MY PLUMBER"]["imos_name"]
    assert imos.sync_vendors(store, rows)["added"] == 0 and imos.sync_vendors(store, rows)["linked"] == 0
    assert imos.imos_name_for(store, "Adisc-Limited") == "Adisc Limited (12680)"
    assert imos.imos_name_for(store, "sodeci") == "Sodeci (2001)" and imos.imos_name_for(store, "MY PLUMBER") == ""


def test_utility_bills_still_find_their_vendor_after_a_sync(store):
    from finance_app.tasks import utilities
    store.insert("vendors", {"name": "SODECI", "kind": "SODECI", "default_account": "03"})
    imos.sync_vendors(store, imos.vendor_rows(VENDOR_LIST))
    assert utilities.vendor_for(store, utilities.WATER) == ("SODECI", "03")


# ----------------------------------------------------------------------------- in a real browser
JOURNAL_FORM = """<!DOCTYPE html><html><body>
<h1 class="eden-headings-h1">Add a Journal Entry</h1>
<label for="_r_8_">Currency/Country</label>
<select id="_r_8_"><option value="CIV:standard" label="XOF-Cote d'Ivoire"></option></select>
<label for="_r_b_">Description</label><textarea id="_r_b_" rows="5" maxlength="254"></textarea>
<table class="entry-table"><thead><tr><th>Line(s)</th><th>Account</th><th>Line Description</th><th>Amount</th><th></th>
</tr></thead><tbody></tbody>
<tfoot><tr><td colspan="2"><div class="line-actions"><button type="button" class="eden-button eden-button--secondary">
 Add</button><label class="line-count"><span>Line(s)</span><input type="number" min="1" max="97" value="1"></label>
</div></td><td>Total must equal zero:</td><td><strong class="total-amount">0.00</strong></td><td></td></tr></tfoot>
</table>
<button type="button" class="eden-button eden-button--secondary" disabled>Save Draft</button>
<button type="button" class="eden-button eden-button--primary" disabled>Submit</button>
<script>
const OPTIONS = %s;
function addLine() {
  const body = document.querySelector('tbody'), n = body.children.length + 1, tr = document.createElement('tr');
  tr.innerHTML = '<td>' + n + '</td><td><select data-testid="journal-account-line-' + n + '" aria-label="Account '
    + n + '"></select></td><td><input data-testid="journal-description-line-' + n + '" aria-label="Line Description '
    + n + '" maxlength="30"></td><td><input data-testid="journal-amount-line-' + n + '" aria-label="Amount ' + n
    + '" inputmode="decimal" placeholder="0.00"></td><td></td>';
  body.appendChild(tr);
  const sel = tr.querySelector('select');
  setTimeout(() => OPTIONS.forEach(t => sel.add(new Option(t))), 150);     // the list arrives a bit later
}
setTimeout(() => { addLine(); addLine(); }, 200);                           // the form opens with two lines
document.querySelector('.line-actions button').addEventListener('click', () => {
  const k = +document.querySelector('.line-count input').value || 1;
  for (let i = 0; i < k; i++) addLine();
});
</script></body></html>"""

ROSTER = """<!DOCTYPE html><html><body><app-root><imos-page-wrapper><div id="imos-page-wrapper-body"><roster-list>
<imos-dynamic-reports-table-header><div><div><imos-dynamic-reports-current-view-dropdown><select>
<option>Default Roster</option></select></imos-dynamic-reports-current-view-dropdown>
<button>Save View</button><imos-dynamic-reports-download-button><button class="imos-library midsize
imos-dynamic-reports-desktop-view"> Download</button></imos-dynamic-reports-download-button></div></div>
</imos-dynamic-reports-table-header></roster-list></div></imos-page-wrapper></app-root></body></html>"""


@pytest.fixture(scope="module")
def browser():
    sync_api = pytest.importorskip("playwright.sync_api")
    pw = sync_api.sync_playwright().start()
    b = None
    for kwargs in ({"channel": "chrome"}, {}, {"channel": "msedge"}):
        try:
            b = pw.chromium.launch(headless=True, **kwargs)
            break
        except Exception:  # noqa: BLE001
            continue
    if b is None:
        pw.stop()
        pytest.skip("no browser for Playwright")
    yield b
    b.close()
    pw.stop()


def _serve(page, html):
    page.route("**/*", lambda r: r.fulfill(status=200, content_type="text/html", body=html)
               if r.request.url.startswith(imos.BASE) else r.abort())


def test_journal_filler_on_the_new_form_markup(browser, tmp_path):
    import json
    cfg = Config(path=tmp_path / "c.json", use_keyring=False)
    cfg.set("finance.ledger_prefix", "1389")
    cfg.set("finance.mission_bank_account", "")
    page = browser.new_page()
    _serve(page, JOURNAL_FORM % json.dumps(ACCOUNTS))
    bridge = HeadlessBridge()
    p = pay.Payment("LANDLORD ONE", [pay.Line("RENT", 300000, "04"), pay.Line("DEPOSIT", 100000, "52"),
                                     pay.Line("A DESCRIPTION LONGER THAN THIRTY LETTERS", 5000, "04")])
    assert pay.fill_journal(TaskContext(bridge), page, cfg, pay.journal_spec(p, "77"), "CHQ#77") == 0
    assert bridge.pauses == ["Review and submit the journal CHQ#77, then Continue."]
    assert pay.journal_line_count(page) == 4
    got = [(pay.journal_field(page, "account", n).evaluate("s => s.options[s.selectedIndex].text"),
            pay.journal_field(page, "description", n).input_value(),
            pay.journal_field(page, "amount", n).input_value()) for n in range(1, 5)]
    assert got == [("1388 400 5862 Rent – Young Missionaries", "RENT", "300000"),
                   ("1388 900 1925 Security Deposits", "DEPOSIT", "100000"),
                   ("1388 400 5862 Rent – Young Missionaries", "A DESCRIPTION LONGER THAN THIR", "5000"),
                   ("1388 900 1020-B01320 Mission Bank Account", "CHQ#77 LANDLORD ONE", "-405000")]
    assert page.locator("#_r_b_").input_value() == "LANDLORD ONE - RENT - CHQ#77"
    page.close()


def test_journal_reference_is_read_from_the_list(browser):
    page = browser.new_page()
    _serve(page, JOURNAL_LIST)
    assert pay.journal_reference(page, "3886230") == "1388J 1454"
    page.close()


def test_roster_download_button_is_found(browser):
    page = browser.new_page()
    _serve(page, ROSTER)
    page.goto(imos.BASE + "dynamic-roster/#/list/1")
    for by, where in transfer.ROSTER_DOWNLOAD_BUTTONS[:2]:
        loc = page.locator(where if by == "css" else f"xpath={where}")
        assert loc.count() == 1 and loc.inner_text().strip() == "Download", where
    page.close()
