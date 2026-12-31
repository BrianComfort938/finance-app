"""Portal Keep-Alive: one browser with the three IMOS tabs, refreshed regularly so they stay signed in."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk

from ...tasks import portal
from ..base import BaseTab
from ..widgets import StatusLabel, section


class Tab(BaseTab):
    title = "Portal"

    def build(self) -> None:
        self.header()
        self.session = portal.PortalSession()
        self.working = tk.IntVar(value=2)
        self.enabled = tk.BooleanVar(value=True)
        self.include_working = tk.BooleanVar(value=False)
        self.minutes = tk.IntVar(value=10)
        self._next_at: float | None = None
        self._ka_running = False
        self._after_id = None

        s1 = section(self, "Browser")
        s1.pack(fill="x")
        row = ttk.Frame(s1)
        row.pack(fill="x")
        self.b_open = ttk.Button(row, text="Sign in", style="Accent.TButton", command=self.open_browser)
        self.b_open.pack(side="left")
        self.b_close = ttk.Button(row, text="Close", command=self.close_browser, state="disabled")
        self.b_close.pack(side="left", padx=8)

        s2 = section(self, "Tabs")
        s2.pack(fill="x", pady=(10, 0))
        self.tab_buttons: list[ttk.Radiobutton] = []
        for i, (title, _path) in enumerate(portal.TABS):
            b = ttk.Radiobutton(s2, text=title, variable=self.working, value=i,
                                command=self.switch_selected, state="disabled")
            b.pack(side="left", padx=(0, 16))
            self.tab_buttons.append(b)

        s3 = section(self, "Refresh")
        s3.pack(fill="x", pady=(10, 0))
        row = ttk.Frame(s3)
        row.pack(fill="x")
        ttk.Checkbutton(row, text="Every", variable=self.enabled,
                        command=self._reset_timer).pack(side="left")
        ttk.Spinbox(row, from_=1, to=60, width=4, textvariable=self.minutes, command=self._reset_timer).pack(
            side="left", padx=6)
        ttk.Label(row, text="minutes").pack(side="left")
        ttk.Checkbutton(row, text="Include current", variable=self.include_working).pack(
            side="left", padx=20)
        self.b_now = ttk.Button(row, text="Refresh", command=self.keep_alive_now, state="disabled")
        self.b_now.pack(side="left")
        self.ka_label = StatusLabel(s3)
        self.ka_label.pack(anchor="w", pady=(8, 0))
        self._after_id = self.after(1000, self._tick)

    # -- helpers --------------------------------------------------------------------------
    def _interval(self) -> float:
        try:
            return max(1, int(self.minutes.get())) * 60.0
        except (tk.TclError, ValueError):
            return 600.0

    def _reset_timer(self) -> None:
        self._next_at = time.monotonic() + self._interval() if self.session.alive else None

    def _set_open(self, is_open: bool) -> None:
        self.b_open.configure(state="disabled" if is_open else "normal")
        self.b_close.configure(state="normal" if is_open else "disabled")
        self.b_now.configure(state="normal" if is_open else "disabled")
        for b in self.tab_buttons:
            b.configure(state="normal" if is_open else "disabled")
        if is_open:
            self._reset_timer()
        else:
            self._next_at = None
            self.ka_label.show("")

    def _lost(self, _e=None) -> None:
        if not self.session.alive:
            self._set_open(False)

    # -- actions ----------------------------------------------------------------------------
    def open_browser(self) -> None:
        self.b_open.configure(state="disabled")
        self.run(portal.open_portal, self.cfg, self.session, name="Sign in", on_success=lambda _r: self._set_open(True),
                 on_error=lambda e: self._set_open(False))

    def close_browser(self) -> None:
        self.session.close()
        self._set_open(False)
        self.log("Browser closed.")

    def switch_selected(self) -> None:
        index = self.working.get()

        def task(ctx):
            self.session.switch(index)

        self.run(task, name="Switch tab", quiet_start=True, on_error=self._lost)

    def keep_alive_now(self) -> None:
        self._run_keep_alive(manual=True)

    def _run_keep_alive(self, manual: bool = False) -> None:
        if self._ka_running or not self.session.alive:
            return
        self._ka_running = True
        working, include = self.working.get(), self.include_working.get()

        def done(refreshed):
            self.ka_label.show("Last " + time.strftime("%H:%M:%S"))
            self.log("Refreshed: " + (", ".join(refreshed) if refreshed else "nothing"), "ok")

        def finish():
            self._ka_running = False
            self._reset_timer()

        self.run(portal.do_keep_alive, self.session, working, include, name="Refresh",
                 quiet_start=True, show_errors=manual, on_success=done, on_error=self._lost, on_finish=finish)

    def _tick(self) -> None:
        try:
            if self.session.alive and self._next_at is not None:
                left = self._next_at - time.monotonic()
                if self.enabled.get():
                    if left <= 0:
                        self._run_keep_alive()
                    elif not self._ka_running:
                        mm, ss = divmod(int(left), 60)
                        last = self.session.last_keepalive
                        stamp = f"Last {last:%H:%M:%S}   " if last else ""
                        self.ka_label.show(f"{stamp}Next {mm:02d}:{ss:02d}")
                else:
                    self.ka_label.show("")
        finally:
            try:
                self._after_id = self.after(1000, self._tick)
            except tk.TclError:
                pass

    def on_close(self) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except tk.TclError:
                pass
        self.session.close()
