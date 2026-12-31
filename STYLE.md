# Interface copy rules (decided with the user, 2026-11-14)

1. **No help text.** No tab descriptions, hints under fields, intro paragraphs, explanatory muted
   labels, notes, or "(double-click...)" asides in titles. Only exceptions: the descriptions next to
   the Quick start buttons on Home, and the first-time setup, which assumes nothing is known.
   Keep: titles, field labels, button labels, column headings, data, and dialog messages that ask a
   question or report an error (short).
2. **One word whenever one word works.** Save, Print, Approve, Reject, Refresh, Search, Add, Delete,
   Export, Import, Run, Test, Open, Close, Clear, Back, Next. "..." only when a dialog or file picker opens.
3. **Sentence case.** Never ALL CAPS on screen (text printed on forms/checks is not affected).
4. **No "&".** Use one word, or "and" if two words are truly needed.
5. **No chips, dots, bullets or marks.** No banner status items, no ● • ✔ ✖, no coloured status
   labels. `StatusLabel.show(text, "info")` shows plain text (use only for counts/totals);
   `show(..., "ok"|"warn"|"error")` goes to the activity log automatically - so delete status calls that only
   echo success. No foreground colours for status text. (Row colours inside tables may stay.)
6. No units or extra words in labels: "Amount", not "Amount (XOF)"; "Rent", not "Monthly rent".

## Names
Sidebar groups: Payments, Working fund, Utilities, Missionaries, Data, Tools.

| Old | New |
|---|---|
| Payment Processor | Processor |
| Checks & Journals | Checks |
| Review Queue | Review |
| Payment Request | Request |
| Fund Dashboard | Dashboard |
| Cash & Wave | Balances |
| Period Close | Close |
| Transactions | Transactions |
| Utility Bills | Bills |
| Prepaid Power | Prepaid |
| Transfer Instance | Roster |
| Sacred Funds | Allotments |
| Zone Fund Refills | Refills |
| Food Orders | Food |
| Data Editor | Data Editor (user's name) |
| Reports | Reports |
| Portal Keep-Alive | Portal |

Settings pages: Mission, Accounts, Apartments, Zones, Wave accounts, Vendors, Storage, Cloud, Logins,
Printing, Amounts, Legacy.

"Wave account" (not "Wave") wherever the field means which Wave account.

Mission page people: **Mission president** and **Finance secretary** only (the finance secretary is
printed on PRFs; mission secretary, finance officer and default requester are gone).

View menu theme choices: Light, Dark, System default.

## Accounts
- Accounts are created and changed only in Settings > Accounts. Everywhere else an account is chosen
  with the account search (short code, number or name); anything not in Settings is rejected.
- Wherever an account is shown, its short code, number and name appear as separate fields/columns.

## Keyboard
- Every button gets an underlined letter; pressing it (when not typing in a field) presses the button.
  Esc leaves a field. Review: A Approve, S Save, N Next, R Reject, U Undo.

## Printing
- Print mode never shows a preview or window; each print is logged as "Printed <form> on <printer>".
- Photos enlarge on hover inside the window; maps are shown inline by default.
