"""Background task plumbing.

Every long-running action (browser automation, printing, DB work) runs in a worker thread
and talks to the user through a ``TaskContext``. The legacy scripts used ``input()`` and
``print()``; here those become ``ctx.ask()`` / ``ctx.pause()`` / ``ctx.log()`` which the GUI
turns into dialogs and log lines.

Task functions have the signature ``fn(ctx, *args, **kwargs)``.
"""
from __future__ import annotations

import logging
import threading
import traceback
from typing import Any, Callable, Sequence

log = logging.getLogger("finance_app")


class TaskCancelled(Exception):
    """Raised inside a task when the user cancels (dialog Cancel/Abort or the Stop button)."""


class Bridge:
    """Interface the GUI implements (see ui/bridge.py). Methods are called from worker threads."""

    def log(self, message: str, level: str = "info") -> None: ...
    def progress(self, current: float, total: float, text: str = "") -> None: ...
    def ask(self, prompt: str, default: str = "", title: str = "Input", secret: bool = False) -> str | None: ...
    def confirm(self, message: str, title: str = "Confirm") -> bool: ...
    def pause(self, message: str, title: str = "Action needed", ok_text: str = "Continue") -> bool: ...
    def choose(self, prompt: str, options: Sequence[str], title: str = "Choose") -> str | None: ...
    def call(self, fn: Callable, *args, **kwargs) -> Any: ...
    def post(self, fn: Callable, *args, **kwargs) -> None: ...


class HeadlessBridge(Bridge):
    """Scripted bridge for tests / non-GUI use. ``answers`` is consumed in order by ask/choose."""

    def __init__(self, answers: Sequence[Any] = (), confirm_default: bool = True):
        self.answers = list(answers)
        self.confirm_default = confirm_default
        self.messages: list[tuple[str, str]] = []
        self.pauses: list[str] = []

    def log(self, message, level="info"):
        self.messages.append((level, message))

    def progress(self, current, total, text=""):
        pass

    def ask(self, prompt, default="", title="Input", secret=False):
        return self.answers.pop(0) if self.answers else default

    def confirm(self, message, title="Confirm"):
        return self.confirm_default

    def pause(self, message, title="Action needed", ok_text="Continue"):
        self.pauses.append(message)
        return True

    def choose(self, prompt, options, title="Choose"):
        return self.answers.pop(0) if self.answers else (options[0] if options else None)

    def call(self, fn, *args, **kwargs):
        return fn(*args, **kwargs)

    def post(self, fn, *args, **kwargs):
        fn(*args, **kwargs)


class TaskContext:
    def __init__(self, bridge: Bridge, name: str = "task", cancel_event: threading.Event | None = None):
        self.bridge = bridge
        self.name = name
        self.cancel_event = cancel_event or threading.Event()

    # -- output ------------------------------------------------------------
    def log(self, message: Any, level: str = "info") -> None:
        text = str(message)
        log.log({"error": logging.ERROR, "warn": logging.WARNING}.get(level, logging.INFO), "[%s] %s", self.name, text)
        self.bridge.log(text, level)

    def warn(self, message: Any) -> None:
        self.log(message, "warn")

    def error(self, message: Any) -> None:
        self.log(message, "error")

    def ok(self, message: Any) -> None:
        self.log(message, "ok")

    def progress(self, current: float, total: float, text: str = "") -> None:
        self.bridge.progress(current, total, text)

    # -- cancellation ------------------------------------------------------
    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise TaskCancelled()

    def cancel(self) -> None:
        self.cancel_event.set()

    # -- input (blocks the worker thread until the user answers) -------------
    def ask(self, prompt: str, default: str = "", title: str = "Input", secret: bool = False) -> str:
        """Ask for text. Cancelling the dialog cancels the whole task."""
        self.check_cancelled()
        value = self.bridge.ask(prompt, default, title, secret)
        if value is None:
            raise TaskCancelled()
        return value

    def ask_optional(self, prompt: str, default: str = "", title: str = "Input", secret: bool = False) -> str | None:
        """Like ask() but returns None instead of cancelling the task."""
        self.check_cancelled()
        return self.bridge.ask(prompt, default, title, secret)

    def confirm(self, message: str, title: str = "Confirm") -> bool:
        self.check_cancelled()
        return bool(self.bridge.confirm(message, title))

    def pause(self, message: str, title: str = "Action needed", ok_text: str = "Continue") -> None:
        """Wait for the user to do something by hand (e.g. review a web form), then press Continue.
        Choosing Abort cancels the task."""
        self.check_cancelled()
        if not self.bridge.pause(message, title, ok_text):
            raise TaskCancelled()

    def choose(self, prompt: str, options: Sequence[str], title: str = "Choose") -> str:
        self.check_cancelled()
        value = self.bridge.choose(prompt, options, title)
        if value is None:
            raise TaskCancelled()
        return value

    def on_ui(self, fn: Callable, *args, **kwargs) -> Any:
        """Run ``fn`` on the GUI thread and return its result (for custom dialogs)."""
        return self.bridge.call(fn, *args, **kwargs)


class TaskRunner:
    """Runs task functions in daemon threads and reports back on the GUI thread."""

    def __init__(self, bridge: Bridge):
        self.bridge = bridge
        self._lock = threading.Lock()
        self._running: dict[int, tuple[str, TaskContext]] = {}
        self._next_id = 1
        self.on_change: Callable[[], None] | None = None

    @property
    def running_names(self) -> list[str]:
        with self._lock:
            return [n for n, _ in self._running.values()]

    def cancel_all(self) -> None:
        with self._lock:
            for _, ctx in self._running.values():
                ctx.cancel()

    def run(self, fn: Callable, *args, name: str = "task",
            on_success: Callable[[Any], None] | None = None,
            on_error: Callable[[BaseException], None] | None = None,
            on_finish: Callable[[], None] | None = None,
            quiet_start: bool = False, **kwargs) -> threading.Thread:
        ctx = TaskContext(self.bridge, name)
        with self._lock:
            tid = self._next_id
            self._next_id += 1
            self._running[tid] = (name, ctx)
        self._changed()

        def _work():
            result = None
            err: BaseException | None = None
            try:
                if not quiet_start:
                    ctx.log(f"Started: {name}")
                result = fn(ctx, *args, **kwargs)
                if not quiet_start:
                    ctx.ok(f"Finished: {name}")
            except TaskCancelled:
                ctx.warn(f"Cancelled: {name}")
                err = TaskCancelled()
            except BaseException as e:  # noqa: BLE001 - report everything to the user
                err = e
                ctx.error(f"{name} failed: {e}")
                log.error("Task %s failed:\n%s", name, traceback.format_exc())
                ctx.bridge.log(traceback.format_exc(), "debug")
            finally:
                with self._lock:
                    self._running.pop(tid, None)

            def _done():
                self._changed()
                try:
                    if err is None:
                        if on_success:
                            on_success(result)
                    elif not isinstance(err, TaskCancelled):
                        if on_error:
                            on_error(err)
                finally:
                    if on_finish:
                        on_finish()

            self.bridge.post(_done)

        t = threading.Thread(target=_work, name=f"task-{name}", daemon=True)
        t.start()
        return t

    def _changed(self) -> None:
        if self.on_change:
            try:
                self.bridge.post(self.on_change)
            except Exception:
                pass


def run_sync(fn: Callable, *args, answers: Sequence[Any] = (), **kwargs):
    """Run a task function directly with a scripted HeadlessBridge (tests / scripts)."""
    bridge = HeadlessBridge(answers)
    ctx = TaskContext(bridge, getattr(fn, "__name__", "task"))
    return fn(ctx, *args, **kwargs), bridge
