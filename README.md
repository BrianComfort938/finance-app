A GUI wrapper of multiple scripts written to automate finance secretary processes

### Missionary Sacred Fund distrubution
- Calculate per missionary fund allocation based on payment cycle timing and current missionary HSBC card balance. Initiate payments via IMOS.
  
### Working Fund tracking
- Approve transactions stored in the cloud and log both physical and electornic records.

### Zone Fund refills
- Calculate zone fund difference and submit a transaction to the cloud

### Physical check payout tracking
- Print physical checks and log them 

### Electronic transfer payout tracking
- Initiate electronic transfer via IMOS

### IMOS data
- Sync the mission roster, apartments, and zones
- Fill journal entries and read back their IMOS reference number
- Get the vendor list (Settings > Vendors > Get from IMOS) so e-transfers pick the right payee

### Prepaid Utilties
- Predict energy consumption per apartmnet and sum the mission's prepaid energy costs.

### Postpaid
- Detect due power and water bills accross all missionary apartmnets

### Updating
Close the Finance App, then in a terminal in the app's folder:
```
git pull
venv\Scripts\python.exe -m pip install -r requirements.txt
```
Start the app again with `run_finance_app.bat`.
