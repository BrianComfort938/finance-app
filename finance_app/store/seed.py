"""First-run data: fill empty settings tables from the built-in lists and old settings."""
from __future__ import annotations

import logging

from ..core import accounts

log = logging.getLogger("finance_app")

# Zone sheets from the working-fund portal (docs/zones.js) with the SANTE tab gids it knows.
WORKING_FUND_ZONES = [
    ("Aboisso", "1Jp4RffstqgIxuAb4CbBN0ikxA3nQO6tGv_p8J1bfrF4", "658531995"),
    ("Abobo East", "1cDYRJyi3Sqe5iDITLbDkOghEViAZlj5Z6RRWAexIoWM", "658531995"),
    ("Alepe", "1HZcQGjeLpC0F63PWoml_UaLfmwnv1MOCUHW71XvjMng", "658531995"),
    ("Bingerville", "1Jx6putFazFdxYTLYwCoHS3nRQychHltsBN-4-760_PQ", "658531995"),
    ("Cocody", "1-OLP-X8jbQm4NHlGDU7Vj8AkogOyL7HaloJBbYF6pY0", "658531995"),
    ("Dokui", "1NEtjRwH4CRz1zXC5oVfFhvEvyaUDeJs478SoMz0As_U", "658531995"),
    ("Faya", "1CHpqMSP1y7kEUoFCBZkLIIQ2_GPaxzBmtmImb5pcvL0", "658531995"),
    ("Maffere", "1UKvvKByCMBaI0kgffLnjgSRXqmofp9jfBsa7RdQmY5w", "658531995"),
    ("Quatre Etage", "1rZkSwu2LYTCCQaPyf3XuhFBksfx6gk7t2yqY9aPFYwI", "658531995"),
    ("Bonoua", "1Cs-HVbIG3KN1RkxfGO445p07pwkzPKPbu1fW2feo9Uw", "658531995"),
    ("Gonzagueville", "19fzo1Kzn391Ykftj328ryUZ-wWvdmHMZRGop0eip7aA", "658531995"),
    ("Grand-Bassam", "1104oolng2z9YJ5A3fkNAisaKl0ICdDIl2wieYtawXRQ", "2088481288"),
    ("Koumassi", "1ZC4ksK9xMx56_aTOE_HIXr7NW5eNqk25tapPRac_j3s", "658531995"),
    ("Marcory", "1_6O0avBkKAZuhQNURwcmgZq7ha5OLueFN0ImnToYjmQ", "658531995"),
    ("Port Bouet", "1RUWhBEReDDza_KAOPzttHDLmt6QLklo5ix3-RVn70_Q", "658531995"),
    ("Samo", "1nCtM76q-uXYQqBBzvM9WbVY_HS3yy-CEp7Y-2qdQzeE", "658531995"),
]

VENDORS = [
    {"name": "COMPAGNIE IVOIRIENNE D'ELECTRICITE", "kind": "CIE", "default_account": "03"},
    {"name": "SODECI", "kind": "SODECI", "default_account": "03"},
]


def seed_if_empty(store, cfg) -> list[str]:
    """Fill empty settings tables. Returns the names of the tables that were seeded."""
    done = []
    glbu = str(cfg.get("finance.ledger_prefix") or "")
    if store.count("accounts") == 0:
        store.insert_many("accounts", accounts.seed_rows(glbu), undoable=False)
        done.append("accounts")
    if store.count("zones") == 0:
        rows, seen = [], set()
        for name, sheet, gid in WORKING_FUND_ZONES:
            rows.append({"name": name.upper(), "sheet_id": sheet, "sante_gid": gid, "active": True})
            seen.add(sheet)
        for name, sheet in (cfg.get("google.zone_sheets") or {}).items():
            if sheet not in seen:
                rows.append({"name": str(name).upper(), "sheet_id": sheet, "active": True})
        store.insert_many("zones", rows, undoable=False)
        done.append("zones")
    if store.count("vendors") == 0:
        store.insert_many("vendors", VENDORS, undoable=False)
        done.append("vendors")
    if done:
        log.info("seeded tables: %s", ", ".join(done))
    return done
