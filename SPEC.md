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

## Paper records (decided 2026-12-12, requests from the North mission)
- Every transaction gets a **number** (No.) when it is recorded: 1, 2, 3... within its period (WF 012 No. 1
  to 150), never reused (voided rows keep theirs, so nothing shifts). A row moved to another period takes the
  next number there. Older rows are numbered once at start-up, oldest first. The number is printed large in
  the top right corner of every page of the record (with WF period), on the paper request form (F1), and on
  every cover sheet, so a signed cover sheet points to each page of the stack. On the paper request form it
  prints large and bold in the top right corner.
- **Receipt status**: Review > Approve prints and marks it *complete* with the time printed; Review > Save
  records it as *waiting* (receipt still to come). Waiting rows are highlighted in the Data Editor and the
  Transactions tab. Receipts can be added later (Receipts...) and the record printed or reprinted (Print)
  from either place; printing marks it complete.
- The printed record: a compact request form on the top third, receipts filling the rest; receipts after
  the first two and zone fund sheets go on following pages. Cover sheets (every `cloud.csv_batch_size`
  approvals, the Close tab list, Data Editor > Cover) list the numbers and carry signature boxes for the
  finance secretary and the mission president.
- **Checks**: Excel cannot choose a paper tray, and the templates' paper size (302 / 269) exists only on the
  printer they were made on, so checks no longer print through Excel: Excel draws the filled template (PDF),
  the check is cut out of the top left corner at its real size, and it is sent to the check printer through
  Windows with a check-sized paper (Width x Height, default 175 x 80 mm, fed short edge first) or a named
  Paper, from the check Tray (blank = the hand-fed slot, else the second tray). Left/Top move it on the check,
  Flip turns it upside down, Prompt asks for the check to be put in after the PRF has printed, and Test prints
  a sample. Open/save modes still give the workbook. Month-first date formats in templates print day first.
- An account's long (IMOS) name is optional; IMOS dropdowns fall back to matching the account numbers.

## IMOS pages (checked 2026-12-14 against saved copies of the North mission's pages)
Selectors and page readers live in `tasks/imos.py`; its docstring lists what each page looks like.
- **Journal entry** (`journals/#!/create-new`) was rebuilt in React. Lines are found by
  `data-testid="journal-account|description|amount-line-N"`; the form opens with two lines and "Add" adds
  more; a line description takes 30 characters (longer text is cut, with a warning first). Accounts are
  picked by label, else by GLBU + Dept + account, else by Dept + account alone (another GLBU, renamed
  accounts). The bank line uses Settings > Bank account: a label, its numbers ("900 1020") or blank for the
  "Mission Bank Account" option. Check numbers are written `CHQ#3886230`, as the mission does by hand.
- **Journal list** (`journals/#!/list`): after the journal is submitted the app reads its Reference #
  ("1388J 1454") and saves it in the check's Journal column (Payment Processor and Checks > Journal).
- **Roster** (`dynamic-roster`): Download is found by its `imos-dynamic-reports-download-button`; if the
  file does not arrive the user is asked to finish the download. The export no longer has CIE / SODECI
  Identifier: columns missing from an export keep the values already saved.
- **Vendors** (`vendor-management/#!/vendors-list`): Settings > Vendors > Get from IMOS reads the list; a
  vendor with the same name gets its exact IMOS name ("Adisc Limited (12680)"), the others are added, nothing
  is deleted. E-transfers choose the payee by that IMOS name, else by the name with case, punctuation, "&"
  and the vendor number ignored.
- Not re-checked (no saved copy): the one-time e-payment form, presets / missionary payments (Sacred
  Funds), the old one-time payment form (Zone Refills), and the sign-in page.
