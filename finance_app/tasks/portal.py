"""Missionary portal keep-alive: three IMOS tabs in one browser that are kept signed in.

Port of tasks/missionary_portal/handle-missionary-portal.py. The console key presses (1/2/3/q) became
buttons, and the 10-minute refresh now skips the tab you are working in so a half-filled form is not lost.
"""
from __future__ import annotations

import datetime as dt
import threading
from typing import Sequence

from ..core.runner import TaskContext

IMOS_BASE = "https://imos.churchofjesuschrist.org/"
LOGIN_URL = IMOS_BASE + "payments/#!/one-time-payment/create-new"

TABS: list[tuple[str, str]] = [
    ("Transfers", "transfer-management/"),
    ("Journals", "journals/#!/list"),
    ("Payments", "payments/#!/one-time-payment/create-new"),
]


def refresh_targets(n_tabs: int, working: int, include_working: bool = False) -> list[int]:
    """Indexes of the tabs to refresh: all of them except the one being worked in."""
    return [i for i in range(n_tabs) if include_working or i != working]


class PortalSession:
    """A Selenium Chrome with the portal tabs. Every driver call is serialised by a lock."""

    def __init__(self):
        self.driver = None
        self.windows: list[str] = []
        self.lock = threading.Lock()
        self.last_keepalive: dt.datetime | None = None

    @property
    def alive(self) -> bool:
        return self.driver is not None

    # -- lifecycle ---------------------------------------------------------------
    def open(self, ctx: TaskContext, cfg) -> None:
        from ..core.browser import chrome_driver, imos_login
        if self.driver is not None:
            raise RuntimeError("Already open.")
        driver = chrome_driver(cfg)
        try:
            imos_login(driver, ctx, cfg, LOGIN_URL)
            for _ in TABS[1:]:
                driver.execute_script("window.open('');")
            handles = driver.window_handles
            for (title, path), handle in zip(TABS, handles):
                driver.switch_to.window(handle)
                driver.get(IMOS_BASE + path)
                ctx.log(f"Tab loaded: {title}")
            with self.lock:
                self.driver, self.windows = driver, list(handles[:len(TABS)])
        except BaseException:
            from ..core.browser import safe_quit
            safe_quit(driver)
            raise
        self.last_keepalive = dt.datetime.now()

    def close(self) -> None:
        from ..core.browser import safe_quit
        with self.lock:
            driver, self.driver, self.windows = self.driver, None, []
        if driver is not None:
            safe_quit(driver)

    # -- actions -----------------------------------------------------------------
    def _lost(self, e: Exception) -> RuntimeError:
        with self.lock:
            self.driver, self.windows = None, []
        return RuntimeError(f"The browser was closed or stopped responding ({e}).")

    def switch(self, index: int) -> None:
        """Bring tab ``index`` to the front."""
        with self.lock:
            if self.driver is None:
                raise RuntimeError("Not open.")
            if not 0 <= index < len(self.windows):
                raise IndexError(f"Tab {index + 1} does not exist.")
            try:
                self.driver.switch_to.window(self.windows[index])
                try:
                    self.driver.execute_cdp_cmd("Page.bringToFront", {})
                except Exception:  # noqa: BLE001 - not all drivers support CDP
                    self.driver.execute_script("window.focus();")
            except Exception as e:  # noqa: BLE001
                err = e
            else:
                return
        raise self._lost(err)

    def keep_alive(self, working: int, include_working: bool = False) -> list[str]:
        """Refresh every tab except the working one. Returns the names of the refreshed tabs."""
        refreshed: list[str] = []
        with self.lock:
            if self.driver is None:
                raise RuntimeError("Not open.")
            try:
                for i in refresh_targets(len(self.windows), working, include_working):
                    self.driver.switch_to.window(self.windows[i])
                    self.driver.refresh()
                    refreshed.append(TABS[i][0])
                if 0 <= working < len(self.windows):      # leave the driver on the tab being used
                    self.driver.switch_to.window(self.windows[working])
                self.last_keepalive = dt.datetime.now()
                return refreshed
            except Exception as e:  # noqa: BLE001
                err = e
        raise self._lost(err)


def open_portal(ctx: TaskContext, cfg, session: PortalSession) -> None:
    ctx.log("Opening the browser and signing in...")
    session.open(ctx, cfg)
    ctx.ok("Portal ready: 3 tabs open.")


def do_keep_alive(ctx: TaskContext, session: PortalSession, working: int, include_working: bool = False
                  ) -> Sequence[str]:
    done = session.keep_alive(working, include_working)
    if done:
        ctx.log("Keep-alive: refreshed " + ", ".join(done))
    return done
