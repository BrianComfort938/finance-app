"""Base class for every tab."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Iterable

from . import dialogs


class BaseTab(ttk.Frame):
    """Subclass, set ``title``, and build the UI in ``build()``.

    Long actions go through ``self.run(task_fn, ..., buttons=[...])``. The task function gets a
    ``TaskContext`` first (``ctx.log``, ``ctx.ask``, ``ctx.pause`` ...) and runs in a worker thread.
    The listed buttons are disabled until it finishes. ``on_success`` / ``on_error`` run on the GUI thread.
    """

    title = "Tab"
    description = ""

    def __init__(self, parent, app):
        super().__init__(parent, padding=14)
        self.app = app
        self.cfg = app.cfg
        self.runner = app.runner
        self.store = app.store
        self.shortcuts: dict[str, object] = {}   # key -> button; others get a letter automatically
        self.build()

    # -- to override ------------------------------------------------------------
    def build(self) -> None:  # pragma: no cover
        raise NotImplementedError

    def on_show(self) -> None:
        """Called every time the tab is opened."""

    def shortcut(self, key: str, button) -> None:
        """Press ``key`` (when not typing in a field) to press ``button``; its letter is underlined."""
        self.shortcuts[key.lower()] = button

    def on_close(self) -> None:
        """Called when the application is closing (stop browsers, etc.)."""

    # -- helpers ----------------------------------------------------------------
    def header(self, title: str | None = None, description: str | None = None) -> ttk.Frame:
        f = ttk.Frame(self)
        f.pack(fill="x", pady=(0, 10))
        ttk.Label(f, text=title or self.title, style="Title.TLabel").pack(anchor="w")
        return f

    def run(self, fn: Callable, *args, name: str | None = None, buttons: Iterable[tk.Widget] = (),
            on_success: Callable[[Any], None] | None = None, on_error: Callable[[BaseException], None] | None = None,
            on_finish: Callable[[], None] | None = None, show_errors: bool = True, **kwargs):
        buttons = [b for b in buttons if b is not None]
        for b in buttons:
            b.configure(state="disabled")

        def _finish():
            for b in buttons:
                try:
                    b.configure(state="normal")
                except tk.TclError:
                    pass
            if on_finish:
                on_finish()

        def _error(e: BaseException):
            if show_errors:
                dialogs.error(self, str(e) or e.__class__.__name__, title=f"{name or 'Task'} failed")
            if on_error:
                on_error(e)

        return self.runner.run(fn, *args, name=name or getattr(fn, "__name__", "task"),
                               on_success=on_success, on_error=_error, on_finish=_finish, **kwargs)

    def info(self, message: str, title: str = "Finance App") -> None:
        dialogs.info(self, message, title)

    def error(self, message: str, title: str = "Error") -> None:
        dialogs.error(self, message, title)

    def warn(self, message: str, title: str = "Warning") -> None:
        dialogs.warn(self, message, title)

    def confirm(self, message: str, title: str = "Confirm") -> bool:
        return dialogs.confirm(self, message, title)

    def log(self, message: str, level: str = "info") -> None:
        self.app.bridge.log(message, level)
