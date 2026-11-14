"""Browser automation helpers.

* Selenium (``chrome_driver``) - used by the roster/balance downloads, sacred fund payments, zone refills,
  utility bills, the portal keep-alive and the receipt printer. Selenium Manager downloads a matching
  chromedriver automatically, so no ``chromedriver.exe`` path is needed (one can still be set in Settings).
* Playwright (``PlaywrightService``) - used by the payment processor, exactly as the legacy script did.
"""
from __future__ import annotations

import queue
import threading
import time
from pathlib import Path
from typing import Any, Callable

from ..core.runner import TaskContext

IMOS_HOME = "https://missionary.churchofjesuschrist.org/portal/home"
LOGIN_HOST = "id.churchofjesuschrist.org"


# =============================================================================== Selenium
def chrome_driver(cfg, *, download_dir: Path | None = None, kiosk_printing: bool = False,
                  use_profile: bool = False):
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options
    from selenium.webdriver.chrome.service import Service

    opts = Options()
    opts.add_argument("--log-level=3")
    opts.add_experimental_option("excludeSwitches", ["enable-logging"])
    if kiosk_printing:
        opts.add_argument("--kiosk-printing")  # print without the dialog
    prof = cfg.get("browser.profile_dir")
    if use_profile and prof:
        opts.add_argument(f"--user-data-dir={prof}")
        opts.add_argument("--profile-directory=Default")
    if download_dir:
        Path(download_dir).mkdir(parents=True, exist_ok=True)
        opts.add_experimental_option("prefs", {
            "download.default_directory": str(download_dir),
            "download.prompt_for_download": False,
            "download.directory_upgrade": True,
            "safebrowsing.enabled": True,
        })
    exe = cfg.get("browser.chromedriver")
    service = Service(exe, log_output="NUL") if exe and Path(exe).exists() else Service(log_output="NUL")
    return webdriver.Chrome(service=service, options=opts)


def wait_for(driver, locator: str, by: str = "xpath", timeout: float = 10, visible: bool = False):
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait

    by_map = {"xpath": By.XPATH, "id": By.ID, "css": By.CSS_SELECTOR, "name": By.NAME}
    cond = EC.visibility_of_element_located if visible else EC.presence_of_element_located
    return WebDriverWait(driver, timeout).until(cond((by_map[by.lower()], locator)))


def type_into(element, text: Any, clear: bool = True) -> None:
    """Replace the content of an input (select-all + delete works on the Angular IMOS inputs)."""
    from selenium.webdriver.common.keys import Keys
    if clear:
        element.send_keys(Keys.CONTROL, "a")
        element.send_keys(Keys.DELETE)
        time.sleep(0.3)
    element.send_keys(str(text))


def wait_for_download(folder: Path, existing: set[str], timeout: float = 90,
                      suffixes: tuple[str, ...] = (".xlsx", ".xls", ".csv", ".pdf")) -> Path:
    """Wait for a *new* finished file to show up in ``folder`` (ignores names in ``existing``)."""
    folder = Path(folder)
    end = time.time() + timeout
    while time.time() < end:
        for p in folder.iterdir():
            if p.name in existing or p.name.endswith((".crdownload", ".tmp")):
                continue
            if p.suffix.lower() in suffixes:
                time.sleep(1.0)  # let the browser finish writing
                if p.exists():
                    return p
        time.sleep(0.5)
    raise TimeoutError(f"No new download appeared in {folder} within {int(timeout)}s")


def imos_login(driver, ctx: TaskContext, cfg, url: str = IMOS_HOME) -> None:
    """Open ``url`` and sign in to the Church account if the login page appears.

    Credentials come from Settings; if they are empty the user is asked. Any extra
    verification step (2FA, captcha) is finished by hand - the task waits for it.
    """
    driver.get(url)
    try:
        user_box = wait_for(driver, "username-input", "id", timeout=10)
    except Exception:
        ctx.log("Already signed in.")
        return

    username = cfg.get("imos.username") or ctx.ask("Church account username:", title="IMOS sign-in")
    password = cfg.get("imos.password") or ctx.ask("Church account password:", title="IMOS sign-in", secret=True)

    type_into(user_box, username)
    wait_for(driver, "button-primary", "id").click()
    type_into(wait_for(driver, "password-input", "id", timeout=20), password)
    wait_for(driver, "button-primary", "id").click()
    ctx.log("Signing in...")

    end = time.time() + 25
    while time.time() < end and LOGIN_HOST in (driver.current_url or ""):
        time.sleep(1)
    if LOGIN_HOST in (driver.current_url or ""):
        ctx.pause("Finish signing in in the browser window (verification code, etc.), then click Continue.",
                  title="Finish IMOS sign-in")
    time.sleep(2)


def safe_quit(driver) -> None:
    try:
        driver.quit()
    except Exception:
        pass


# =============================================================================== Playwright
class PlaywrightService:
    """Owns ONE browser on ONE dedicated thread (Playwright's sync API is thread-bound).

    ``svc.start()``  -> opens the browser
    ``svc.call(fn)`` -> runs ``fn(page)`` on the browser thread and returns its result / raises its error
    ``svc.stop()``   -> closes it
    """

    def __init__(self):
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._start_error: BaseException | None = None
        self.alive = False

    # -- lifecycle ---------------------------------------------------------
    def start(self, timeout: float = 60) -> None:
        if self.alive:
            return
        self._ready.clear()
        self._start_error = None
        self._thread = threading.Thread(target=self._main, name="playwright", daemon=True)
        self._thread.start()
        if not self._ready.wait(timeout):
            raise TimeoutError("The browser did not start in time.")
        if self._start_error:
            raise RuntimeError(
                f"Could not start the browser: {self._start_error}\n"
                "If Chromium is not installed run:  venv\\Scripts\\python -m playwright install chromium"
            )

    def stop(self) -> None:
        if self._thread and self._thread.is_alive():
            self._jobs.put(None)
            self._thread.join(timeout=10)
        self.alive = False

    def _main(self) -> None:
        from playwright.sync_api import sync_playwright
        try:
            with sync_playwright() as pw:
                browser = None
                last: BaseException | None = None
                for kwargs in ({}, {"channel": "chrome"}, {"channel": "msedge"}):
                    try:
                        browser = pw.chromium.launch(headless=False, **kwargs)
                        break
                    except Exception as e:  # try the next browser flavour
                        last = e
                if browser is None:
                    raise last or RuntimeError("no browser available")
                context = browser.new_context(no_viewport=True)
                page = context.new_page()
                self.alive = True
                self._ready.set()
                while True:
                    job = self._jobs.get()
                    if job is None:
                        break
                    fn, done, box = job
                    try:
                        box["result"] = fn(page)
                    except BaseException as e:  # noqa: BLE001
                        box["error"] = e
                        if "closed" in str(e).lower() and "target" in str(e).lower():
                            self.alive = False
                    finally:
                        done.set()
                browser.close()
        except BaseException as e:  # noqa: BLE001
            self._start_error = e
        finally:
            self.alive = False
            self._ready.set()
            # fail any queued jobs so callers do not hang
            while not self._jobs.empty():
                job = self._jobs.get_nowait()
                if job:
                    job[2]["error"] = RuntimeError("The browser was closed.")
                    job[1].set()

    # -- usage -------------------------------------------------------------
    def call(self, fn: Callable[[Any], Any], timeout: float | None = None) -> Any:
        if not self.alive:
            raise RuntimeError("The browser is not running. Click 'Open browser & sign in' first.")
        done = threading.Event()
        box: dict = {}
        self._jobs.put((fn, done, box))
        if not done.wait(timeout):
            raise TimeoutError("The browser did not respond in time.")
        if "error" in box:
            raise box["error"]
        return box.get("result")
