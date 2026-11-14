"""Connects worker threads to the Tk main thread (dialogs, log pane, progress bar)."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Sequence

from ..core.runner import Bridge


class TkBridge(Bridge):
    def __init__(self, root: tk.Tk):
        self.root = root
        self._main_thread = threading.get_ident()
        self._q: queue.Queue = queue.Queue()
        self.log_sink: Callable[[str, str], None] | None = None
        self.progress_sink: Callable[[float, float, str], None] | None = None
        self._after_id = None
        self._closed = False
        root.bind("<Destroy>", self._on_destroy, add="+")
        self._pump()

    def _on_destroy(self, event):
        if event.widget is self.root:
            self._closed = True
            if self._after_id is not None:
                try:
                    self.root.after_cancel(self._after_id)
                except tk.TclError:
                    pass

    # -- main-thread pump ----------------------------------------------------
    def _pump(self):
        try:
            while True:
                fn, args, kwargs, done, box = self._q.get_nowait()
                try:
                    box["result"] = fn(*args, **kwargs)
                except BaseException as e:  # noqa: BLE001
                    box["error"] = e
                finally:
                    if done is not None:
                        done.set()
        except queue.Empty:
            pass
        if not self._closed:
            try:
                self._after_id = self.root.after(40, self._pump)
            except tk.TclError:
                pass  # window destroyed

    def call(self, fn: Callable, *args, **kwargs) -> Any:
        """Run on the GUI thread and wait for the result."""
        if threading.get_ident() == self._main_thread:
            return fn(*args, **kwargs)
        done = threading.Event()
        box: dict = {}
        self._q.put((fn, args, kwargs, done, box))
        done.wait()
        if "error" in box:
            raise box["error"]
        return box.get("result")

    def post(self, fn: Callable, *args, **kwargs) -> None:
        """Run on the GUI thread without waiting."""
        if threading.get_ident() == self._main_thread:
            fn(*args, **kwargs)
        else:
            self._q.put((fn, args, kwargs, None, {}))

    # -- Bridge API (called from workers) ------------------------------------
    def log(self, message: str, level: str = "info") -> None:
        if self.log_sink:
            self.post(self.log_sink, message, level)

    def progress(self, current: float, total: float, text: str = "") -> None:
        if self.progress_sink:
            self.post(self.progress_sink, current, total, text)

    def ask(self, prompt, default="", title="Input", secret=False):
        from .dialogs import ask_text
        return self.call(ask_text, self.root, prompt, default, title, secret)

    def confirm(self, message, title="Confirm"):
        from .dialogs import confirm
        return self.call(confirm, self.root, message, title)

    def pause(self, message, title="Action needed", ok_text="Continue"):
        from .dialogs import pause
        return self.call(pause, self.root, message, title, ok_text)

    def choose(self, prompt, options: Sequence[str], title="Choose"):
        from .dialogs import choose
        return self.call(choose, self.root, prompt, list(options), title)
