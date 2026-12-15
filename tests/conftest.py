"""Keep the test suite away from the real app data, logs, settings and Credential Manager."""
import os
import tempfile

os.environ.setdefault("FINANCE_APP_HOME", tempfile.mkdtemp(prefix="finance_app_tests_"))
os.environ.setdefault("FINANCE_APP_NO_KEYRING", "1")


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_printer_tray_queries(monkeypatch):
    """Tests never ask the real printers for their trays (some drivers raise COM errors when asked)."""
    from finance_app.core import printing
    monkeypatch.setattr(printing, "paper_trays", lambda printer="": [])
