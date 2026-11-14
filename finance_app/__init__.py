"""Finance App - one-stop GUI for the mission finance tasks."""
import os
from pathlib import Path

APP_NAME = "Finance App"
APP_VERSION = "2.0.0"
APP_DIR = Path(__file__).resolve().parent.parent      # .../finance_app (code, templates)
# Where config.json and data/ live. Normally the app folder; FINANCE_APP_HOME points it elsewhere
# (the test suite uses this so it never touches real records, logs or settings).
HOME_DIR = Path(os.environ["FINANCE_APP_HOME"]) if os.environ.get("FINANCE_APP_HOME") else APP_DIR
DATA_DIR = HOME_DIR / "data"
OUTPUT_DIR = DATA_DIR / "output"
LOG_DIR = DATA_DIR / "logs"
TEMPLATE_DIR = APP_DIR / "templates"

for _d in (DATA_DIR, OUTPUT_DIR, LOG_DIR):
    _d.mkdir(parents=True, exist_ok=True)
