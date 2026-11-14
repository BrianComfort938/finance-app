# Finance App v2 - design decisions

Decided with the user on 2026-11-14. Every part of the app follows this.

## Scope
- **One mission per install.** Mission settings include the mission's cloud key (`east` / `south` / `north`).
  The app only pulls, reviews and records that mission's working-fund transactions.
- The **working-fund project** (`Documents\finance\working-fund`) is fully incorporated:
  - Its local Flask "Review Page" is rebuilt natively: Review Queue, Fund Dashboard, Cash & Wave, Period Close.
  - The phone portal (GitHub Pages) and API (Vercel + MongoDB Atlas) stay online. The app becomes the
    single source of accounts, zones and Wave balances and **publishes** them to MongoDB `system_settings`,
    and the portal reads them (portal/API change on a branch of that repo - user deploys).
  - Pending transactions come from **both** sources: MongoDB (working-fund portal) and AWS DynamoDB/S3 (old flow).

## Records storage ("record methods")
- Backends: SQLite (always available, default primary), any SQL server through SQLAlchemy
  (MySQL/MariaDB, PostgreSQL, SQL Server, Oracle, custom URL), Excel workbook (one sheet per table),
  CSV folder (one .csv per table), MongoDB (Atlas), Google Sheets (one tab per table), AWS DynamoDB,
  OneDrive/SharePoint (Excel or CSV in a OneDrive-synced folder).
- **One primary + mirrors.** The app reads from the primary. Every write goes to the primary first (must
  succeed), then is copied to each enabled mirror. A failed mirror write is queued and retried
  (Sync menu: status, retry, "copy everything to mirror", "import from a store into primary").
- **New clean schema** (`finance_app/store/schema.py`), identical in every backend. Ids are 32-char hex
  strings so mirrors share ids. Money is an integer (XOF). Dates are ISO text `YYYY-MM-DD`,
  timestamps ISO `YYYY-MM-DDTHH:MM:SS`. JSON columns are stored as JSON text.
- One-time **import** of the old MySQL tables (transactions_2025/2026, checks_2025, checks,
  transfer_instance_table, apartment_utility_information, utility-bills) and of working-fund local data.
- Safety: **audit log** of every insert/update/delete/void, **undo** (Ctrl+Z) of Data Editor changes,
  **confirm deletes** (financial tables are *voided*, not removed), **automatic daily backup** of local
  files (SQLite db, Excel, CSV) keeping N copies.
- No app lock (Windows login is the protection). Secrets live in Windows Credential Manager (keyring).

## Settings (user-defined, nothing hard-coded)
- **Mission**: mission name, cloud key, mission president, mission secretary, finance officer/secretary,
  default requester, bank city (default *Abidjan*), currency (XOF), amount-in-words language (fr),
  date format, default GLBU (e.g. 1389), unit code (IVC01), IMOS bank-account label,
  conference locations/dates (food orders).
- **Accounts** (table, starts from the current list): code, GLBU, Dept ID, account, name, working-fund
  name, category, active. Import/export Excel/CSV.
- **Apartments** (table): name, code, zone/area/city, power & water meters, prepaid power, monthly rent,
  landlord/agency + phone, lease start/end, deposit, capacity, house id (link to transfer instance), active.
- **Zones** (table): name, Google Sheet id, SANTE gid, conference group, active.
- **Wave accounts** (table): name, phone, purpose, opening balance, active. Payments by Wave pick the
  account; balances per account; transfers between accounts/cash; reconciliation with the fund.
- **Vendors** (table): name, kind (CIE, SODECI, agency...), phone, IMOS name, default account.
- **Config -> Record storage**: add/enable backends, choose primary, test, create tables.

## Window
- **Top banner** (themed menu buttons): File, Settings, View, Tasks, Records, Reports, Sync, Tools, Help,
  plus mission name, current period and storage status on the right.
- **View**: theme Light / Dark / Follow Windows (hand-made palettes, no extra package), font size,
  show/hide activity log and sidebar.
- **Data Editor** (not "explorer"): spreadsheet-like editing of every table - browse, search, filter,
  sort, edit cells in place, add/delete rows, import/export Excel/CSV, SQL console (read-only by
  default) for SQL backends, audit log viewer.
- **Reports**: expenses by account (period / month), check register, Wave & cash balances, utility
  history, sacred-fund history, period summary - on screen and exported to Excel.

## Code layout
- `finance_app/store/` - schema, backends, Store manager (mirrors, sync queue, audit, undo, backup)
- `finance_app/core/` - config, accounts (store-backed), office (Excel/print), browser, runner
- `finance_app/tasks/` - finance logic, no GUI
- `finance_app/ui/` - app window, banner/menus, theme, widgets, TableEditor, tabs
- Tabs read and write records **only through `app.store`** (never raw MySQL), except the legacy importer.
