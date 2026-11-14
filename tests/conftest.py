"""Keep the test suite away from the real app data, logs, settings and Credential Manager."""
import os
import tempfile

os.environ.setdefault("FINANCE_APP_HOME", tempfile.mkdtemp(prefix="finance_app_tests_"))
os.environ.setdefault("FINANCE_APP_NO_KEYRING", "1")
