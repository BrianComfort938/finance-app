"""Tools -> Publish settings to the phone portal."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from ..tasks import publish as pub
from . import theme
from .widgets import StatusLabel


def open_publish(app) -> None:
    try:
        payload = pub.build_config(app.store, app.cfg)
        wave = pub.wave_figures(app.store, app.cfg)
    except ValueError as e:
        messagebox.showerror("Publish", str(e), parent=app)
        return

    win = tk.Toplevel(app)
    win.title("Publish")
    win.transient(app)
    theme.track(win)
    body = ttk.Frame(win, padding=16)
    body.pack(fill="both", expand=True)
    ttk.Label(body, text="Publish", style="Title.TLabel").pack(anchor="w", pady=(0, 10))
    ttk.Label(body, text=pub.summary_text(payload, wave), justify="left").pack(anchor="w")
    inc_wave = tk.BooleanVar(value=True)
    ttk.Checkbutton(body, text="Wave", variable=inc_wave).pack(anchor="w", pady=(10, 0))
    status = StatusLabel(body, wraplength=480)
    status.pack(anchor="w", pady=(8, 0))
    row = ttk.Frame(body)
    row.pack(fill="x", pady=(10, 0))
    btn = ttk.Button(row, text="Publish", style="Accent.TButton")
    btn.pack(side="right")
    ttk.Button(row, text="Close", command=win.destroy).pack(side="right", padx=6)

    def go():
        with_wave = bool(inc_wave.get())

        def task(ctx):
            return pub.publish(ctx, app.cfg, payload, wave if with_wave else None)

        btn.configure(state="disabled")

        def done(_res):
            status.show("Published", "ok")

        def fail(e):
            status.show(f"Publish failed: {e}", "error")
            messagebox.showerror("Publish", str(e), parent=win if win.winfo_exists() else app)

        app.runner.run(task, name="Publish", on_success=done, on_error=fail,
                       on_finish=lambda: btn.configure(state="normal") if btn.winfo_exists() else None)

    btn.configure(command=go)
