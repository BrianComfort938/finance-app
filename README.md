A desktop app that wraps the scripts written to automate the finance secretary's work.

### Missionary sacred funds
- Work out each missionary's allotment from the point in the payment cycle and their current HSBC card balance, then start the payments in IMOS.

### Working fund
- Approve transactions stored in the cloud and log both the paper and electronic records.
- Send a transaction filed under the wrong mission to the right one (Review > Mission).

### Office USD
- Keep a ledger of the office's US dollars: what was put in, who it was given to, and what is left.

### Zone fund refills
- Work out how much each zone fund is short and submit a transaction to the cloud.

### Checks
- Print checks and log them.

### E-transfers
- Start e-transfers in IMOS.

### IMOS data
- Sync the mission roster, apartments, and zones
- Fill journal entries and read back their IMOS reference number
- Get the vendor list (Settings > Vendors > Get from IMOS) so e-transfers pick the right payee

### Prepaid utilities
- Predict each apartment's energy use and add up the mission's prepaid energy costs.

### Postpaid utilities
- Find the power and water bills due across all missionary apartments.

### First-time setup
The first time the app opens, it asks for what it needs, one question at a time. Closing it partway keeps the answers so far. Records stay on the computer (SQLite), and a server can hold a second copy. To go through the questions again, open **Help > Setup**.

### Updating
The app looks for a new version once a day. When there is one, it asks: **Update now** closes the app, updates it and opens it again. **Later** asks again the next day. Records and settings are kept. To check at any time, use **Help > Update**.
