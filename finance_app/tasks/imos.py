"""IMOS pages: their addresses, how to pick from their dropdowns, and readers for the lists they show.

IMOS changes its pages from time to time. The readers here work on a page's HTML (Playwright's
``page.content()`` or Selenium's ``driver.page_source``), so they are tested on copies of the pages
without a browser. Last checked against the pages as they were in December 2026:

* Journal entry form (``journals/#!/create-new``): rebuilt in React. Every line has
  ``data-testid="journal-account-line-N"`` / ``journal-description-line-N`` / ``journal-amount-line-N``
  (N from 1), a line description takes at most 30 characters, the form opens with two lines and an
  "Add" button adds more. Account options read '1388 400 5862 Rent – Young Missionaries'.
* Journal list (``journals/#!/list``): Reference # ('1388J 1454', a link to ``#!/view/<id>``),
  Description, Status, Status Date.
* Dynamic roster (``dynamic-roster/#/list/<view>``): the Download button is in
  ``<imos-dynamic-reports-download-button>``.
* Vendor list (``vendor-management/#!/vendors-list``): Name ('Adisc Limited (12680)'), Description,
  Remit to Address, Type (General / Landlord / Utility).
"""
from __future__ import annotations

import re
import time
import unicodedata
from html.parser import HTMLParser
from typing import Any, Iterable

from ..core.runner import TaskContext

BASE = "https://imos.churchofjesuschrist.org/"
JOURNAL_URL = BASE + "journals/#!/create-new"
JOURNAL_LIST_URL = BASE + "journals/#!/list"
VENDORS_URL = BASE + "vendor-management/#!/vendors-list"

LINE_TEXT_LIMIT = 30        # longest line description the journal and e-payment forms take
VENDOR_SOURCE = "IMOS vendor list"


# =============================================================================== dropdown options
def _norm(text: Any) -> str:
    t = str(text or "").replace("–", "-").replace("—", "-").replace("\xa0", " ")
    return " ".join(t.split()).lower()


def pick_option(options: Iterable[str], *, label: str = "", numbers: str = "", loose: str = "",
                name: str = "") -> int | None:
    """Index of the dropdown option to choose, or None when nothing fits.

    Tried in order: the exact ``label``; the first option starting with ``numbers`` ('1388 400 5862');
    the only option holding ``loose`` ('400 5862') as whole numbers, so a different GLBU or a renamed
    account is still found; the only option containing ``name``."""
    opts = [_norm(o) for o in options]
    if label:
        want = _norm(label)
        for i, o in enumerate(opts):
            if o == want:
                return i
    if numbers:
        want = _norm(numbers)
        for i, o in enumerate(opts):
            if o.startswith(want) and not o[len(want):len(want) + 1].isdigit():
                return i
    if loose:
        rx = re.compile(r"(?<!\d)" + re.escape(_norm(loose)) + r"(?!\d)")
        hits = [i for i, o in enumerate(opts) if rx.search(o)]
        if len(hits) == 1:
            return hits[0]
    if name:
        want = _norm(name)
        hits = [i for i, o in enumerate(opts) if want in o]
        if len(hits) == 1:
            return hits[0]
    return None


def account_choice(account, ledger_prefix: str = "") -> dict[str, str]:
    """What to look for in the journal account list for an account of the accounts table."""
    glbu = account.ledger(ledger_prefix)
    return {"label": account.journal_label(ledger_prefix),
            "numbers": f"{glbu} {account.dept} {account.acct}".strip(),
            "loose": f"{account.dept} {account.acct}"}


def bank_choice(setting: str) -> dict[str, str]:
    """What to look for in the journal account list for the mission bank account setting.

    '1388 900 1020-B01320 Mission Bank Account', '1389 900 1020 Mission Bank Account', '900 1020' and
    '1020' all find '1388 900 1020-B01320 Mission Bank Account'; blank looks for 'Mission Bank Account'."""
    text = " ".join(str(setting or "").split())
    m = re.match(r"\d+(?:\s+\d+)*", text)
    nums = m.group(0) if m else ""
    parts = nums.split()
    return {"label": text, "numbers": nums,
            "loose": " ".join(parts[1:]) if len(parts) >= 3 else nums,
            "name": "" if nums else (text or "Mission Bank Account")}


# =============================================================================== page readers
class _Rows(HTMLParser):
    """The rows of every table on a page: the text of each cell and the links in the row."""

    SKIP = {"script", "style", "svg", "select"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: list[dict] = []
        self._row: dict | None = None
        self._cell: list[str] | None = None
        self._link: list | None = None
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "tr":
            self._row = {"cells": [], "links": []}
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "a" and self._row is not None:
            self._link = [dict(attrs).get("href") or "", []]

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag == "a" and self._link is not None and self._row is not None:
            self._row["links"].append((self._link[0], " ".join("".join(self._link[1]).split())))
            self._link = None
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row["cells"].append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None

    def handle_data(self, data):
        if self._skip:
            return
        if self._cell is not None:
            self._cell.append(data)
        if self._link is not None:
            self._link[1].append(data)


def table_rows(html: str) -> list[dict]:
    p = _Rows()
    p.feed(html or "")
    p.close()
    return p.rows


def journal_rows(html: str) -> list[dict]:
    """The journal list: [{'ref': '1388J 1454', 'id': '425891698', 'description', 'status', 'date'}]."""
    out = []
    for r in table_rows(html):
        link = next(((h, t) for h, t in r["links"] if "/view/" in h and t), None)
        cells = r["cells"]
        if not link or len(cells) < 3:
            continue
        out.append({"ref": link[1], "id": link[0].rstrip("/").rsplit("/", 1)[-1], "description": cells[1],
                    "status": cells[2], "date": cells[3] if len(cells) > 3 else ""})
    return out


def _ref_number(ref: str) -> int:
    m = re.search(r"(\d+)\s*$", ref or "")
    return int(m.group(1)) if m else -1


def find_journal_ref(html: str, check_number: str) -> str:
    """Reference # of the newest journal whose description names the check ('... - CHQ#3886230'), or ''."""
    n = str(check_number or "").strip()
    if not n:
        return ""
    rx = re.compile(r"\bCH(?:Q|K|EQUE|ECK)\s*(?:#|N[O°]\.?)?\s*" + re.escape(n) + r"(?!\d)", re.I)
    hits = [r for r in journal_rows(html) if rx.search(r["description"])]
    return max(hits, key=lambda r: _ref_number(r["ref"]))["ref"] if hits else ""


_VENDOR_NO = re.compile(r"\s*\((\d+)\)\s*$")


def vendor_rows(html: str) -> list[dict]:
    """The vendor list: [{'label': 'Adisc Limited (12680)', 'name': 'Adisc Limited', 'number': '12680',
    'description', 'address', 'kind': 'General'}]."""
    out = []
    for r in table_rows(html):
        c = r["cells"]
        m = _VENDOR_NO.search(c[0]) if len(c) >= 4 else None
        if not m:
            continue
        out.append({"label": c[0], "name": c[0][:m.start()].strip(), "number": m.group(1),
                    "description": c[1], "address": c[2], "kind": c[3]})
    return out


def name_key(text: Any) -> str:
    """A vendor name to compare: 'SHELEM CONSULTING & SERVICES' and 'Shelem Consulting and Services (11558)'
    both give 'shelem consulting and services'."""
    t = _VENDOR_NO.sub("", str(text or "")).replace("&", " and ")
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def vendor_choice(options: Iterable[str], name: str, imos_name: str = "") -> int | None:
    """Index of the vendor to choose in a payee dropdown: the IMOS name saved for the vendor, else the
    option with the same name (case, punctuation and the vendor number aside), else the only one containing it."""
    options = list(options)
    if imos_name:
        i = pick_option(options, label=imos_name)
        if i is not None:
            return i
    keys = [name_key(o) for o in options]
    for want in (name_key(imos_name), name_key(name)):
        if want and want in keys:
            return keys.index(want)
    for want in (name_key(imos_name), name_key(name)):
        hits = [i for i, k in enumerate(keys) if want and want in k]
        if len(hits) == 1:
            return hits[0]
    return None


# =============================================================================== vendors
def imos_name_for(store, beneficiary: str) -> str:
    """The IMOS name saved in the vendors table for a payee ('' when there is none)."""
    want = name_key(beneficiary)
    if store is None or not want:
        return ""
    try:
        for v in store.list("vendors"):
            if want in (name_key(v.get("name")), name_key(v.get("imos_name"))) and v.get("imos_name"):
                return str(v["imos_name"]).strip()
    except Exception:  # noqa: BLE001 - the dropdown is then searched by the payee name
        pass
    return ""


def sync_vendors(store, rows: Iterable[dict]) -> dict[str, int]:
    """Bring the IMOS vendor list into the vendors table. A vendor already linked (same IMOS name) is left
    alone; one with the same name gets its exact IMOS name; the others are added. Nothing is deleted or
    renamed. Two IMOS vendors with the same name stay two vendors."""
    rows = list(rows)
    local = store.list("vendors")
    linked = {str(v.get("imos_name") or "").strip() for v in local} - {""}
    unlinked: dict[str, dict] = {}
    for v in local:
        if not str(v.get("imos_name") or "").strip() and name_key(v.get("name")):
            unlinked.setdefault(name_key(v.get("name")), v)
    names = {str(v.get("name") or "").strip().upper() for v in local}
    changes: dict[str, dict] = {}
    new_rows: list[dict] = []
    for r in rows:
        if r["label"] in linked:
            continue
        linked.add(r["label"])
        v = unlinked.pop(name_key(r["label"]), None)
        if v is not None:
            changes[v["id"]] = {"imos_name": r["label"]}
            continue
        name = r["name"].upper()
        if name in names:                       # two IMOS vendors with the same name: keep them apart
            name = f"{name} ({r['number']})"
        names.add(name)
        new_rows.append({"name": name, "kind": r.get("kind") or "", "imos_name": r["label"],
                         "notes": r.get("description") or ""})
    if changes:
        store.bulk_update("vendors", changes, note=VENDOR_SOURCE)
    if new_rows:
        store.insert_many("vendors", new_rows)
    return {"linked": len(changes), "added": len(new_rows), "on_imos": len(rows)}


def fetch_vendors(ctx: TaskContext, cfg) -> list[dict]:
    """Sign in to IMOS in a browser of its own and read the vendor list."""
    from ..core.browser import IMOS_HOME, chrome_driver, imos_login, safe_quit, wait_for

    ctx.log("Starting the browser...")
    driver = chrome_driver(cfg)
    try:
        imos_login(driver, ctx, cfg, IMOS_HOME)
        ctx.log("Opening the IMOS vendor list...")
        driver.get(VENDORS_URL)
        try:
            wait_for(driver, ".vendors-list-table a", "css", timeout=45)
        except Exception:  # noqa: BLE001 - slow page or a new layout: let the user get there
            ctx.pause("Open the vendor list (Vendor Management > Vendors) in the browser, then Continue.",
                      title="Vendors")
        time.sleep(1.5)                          # let the whole list render
        rows = vendor_rows(driver.page_source)
    finally:
        safe_quit(driver)
    if not rows:
        raise ValueError("No vendors were found on the IMOS vendor list.")
    ctx.log(f"{len(rows)} vendor(s) on IMOS.")
    return rows


def update_vendors(ctx: TaskContext, cfg, store) -> dict[str, int]:
    """Read the IMOS vendor list and bring it into the vendors table."""
    if store is None:
        raise RuntimeError("Storage is not available.")
    result = sync_vendors(store, fetch_vendors(ctx, cfg))
    ctx.ok(f"Vendors: {result['added']} added, {result['linked']} linked to their IMOS name.")
    return result
