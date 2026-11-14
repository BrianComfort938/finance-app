# Finance App

One desktop app for every mission finance task: the old command-line scripts **and** the
working-fund Review Page, with your own records storage and a Data Editor.

## Start it
Double-click **run_finance_app.bat**. The first run creates a private Python environment and installs
everything (a few minutes). After that it just opens the app.

## First-time setup (Settings in the top banner)
1. **Mission** - mission name, working-fund cloud key (east/south/north), president, secretary,
   finance officer, default GLBU, unit code, IMOS bank-account label, bank city (Abidjan).
2. **Accounts / Apartments / Zones / Wave accounts / Vendors** - your own lists (edit like a
   spreadsheet; import from Excel/CSV). Accounts start from the South mission chart.
3. **Record storage** - where records are kept. SQLite on this computer is the default primary.
   Add mirrors (Excel workbook, CSV folder, OneDrive/SharePoint folder, MySQL, PostgreSQL,
   SQL Server, Oracle, MongoDB/Atlas, Google Sheets, AWS DynamoDB). Every save goes to the primary
   and is copied to each mirror; mirror writes that fail are retried (Sync menu).
4. **Cloud & phone portal** - MongoDB URI of the working-fund portal, AWS settings for the old flow.
5. **Logins** - Church account and Wave. Passwords are kept in Windows Credential Manager.
6. **File > Import old data** - bring in the old MySQL tables and the working-fund local data.

Set **Printing** to `save` to try things without a printer, `open` to review each form in Excel.

## The banner
File (backup, restore, export/import settings, import old data) - Settings - View (light/dark/
follow Windows, text size, show/hide log and sidebar) - Tasks - Records (open any table) -
Reports - Sync (sync now, storage status, copy to/import from a store) - Tools (Data Editor,
SQL console, audit log, publish to phone portal) - Help.

## Sections
| Group | Section | Replaces |
|---|---|---|
| Payments | Payment Processor, Checks & Journals | payment_processer, check_creator, journal_entry |
| Working Fund | Review Queue, Payment Request, Fund Dashboard, Cash & Wave, Period Close, Transactions | working-fund Review Page, working_fund_cli, working_fund_cloud |
| Utilities | Utility Bills, Prepaid Power | utility_bill_checker, prepaid_power_calc |
| Missionaries | Transfer Instance, Sacred Funds, Zone Fund Refills, Food Orders | transfer_instance, soutien, zone_fund_refills, food_commands |
| Data | Data Editor, Reports | (new) |
| Tools | Portal Keep-Alive | missionary_portal |

## Safety
Every change is written to the **audit log**. **Ctrl+Z** undoes the last change. Financial records
are **voided**, never deleted. Local data is **backed up daily** (File > Back up now / Restore).

## Phone portal
Tools > *Publish settings to the phone portal* writes your accounts, zones and Wave balance to the
portal's MongoDB. The portal reads them once the change on branch `feature/desktop-app-config` of
the working-fund repo (new `api/config.js`, updated `docs/app.js`) is reviewed, committed and deployed.

## Folders
`finance_app/store` storage engine - `finance_app/core` settings/printing/browser helpers -
`finance_app/tasks` finance logic - `finance_app/ui` windows - `templates` Excel forms -
`data` records, backups, logs, receipts - `tests` (`venv\Scripts\python -m pytest tests`).
Design decisions are in SPEC.md.
