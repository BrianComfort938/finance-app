"""Small modal dialogs. All must be called on the GUI thread."""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Sequence


class _Modal(tk.Toplevel):
    def __init__(self, parent, title: str, width: int = 460):
        super().__init__(parent)
        self.withdraw()
        self.title(title)
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        self.result = None
        self.body = ttk.Frame(self, padding=16)
        self.body.pack(fill="both", expand=True)
        self.body.columnconfigure(0, weight=1)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda e: self._cancel())
        self._width = width

    def _cancel(self):
        self.result = None
        self.destroy()

    def show(self, focus=None):
        self.update_idletasks()
        w = max(self._width, self.winfo_reqwidth())
        h = self.winfo_reqheight()
        p = self.master.winfo_toplevel()
        x = p.winfo_rootx() + (p.winfo_width() - w) // 2
        y = p.winfo_rooty() + (p.winfo_height() - h) // 3
        self.geometry(f"{w}x{h}+{max(x, 0)}+{max(y, 0)}")
        self.deiconify()
        self.lift()
        self.grab_set()
        (focus or self).focus_set()
        self.wait_window(self)
        return self.result


def ask_text(parent, prompt: str, default: str = "", title: str = "Input", secret: bool = False):
    """Returns the entered text, or None if cancelled."""
    d = _Modal(parent, title)
    ttk.Label(d.body, text=prompt, wraplength=420, justify="left").grid(row=0, column=0, sticky="w")
    var = tk.StringVar(value=default)
    entry = ttk.Entry(d.body, textvariable=var, show="*" if secret else "", width=48)
    entry.grid(row=1, column=0, sticky="ew", pady=(8, 12))
    entry.select_range(0, "end")

    def ok(_e=None):
        d.result = var.get()
        d.destroy()

    row = ttk.Frame(d.body)
    row.grid(row=2, column=0, sticky="e")
    ttk.Button(row, text="Cancel", command=d._cancel).pack(side="right", padx=(8, 0))
    ttk.Button(row, text="OK", style="Accent.TButton", command=ok).pack(side="right")
    d.bind("<Return>", ok)
    return d.show(entry)


def confirm(parent, message: str, title: str = "Confirm") -> bool:
    return bool(messagebox.askyesno(title, message, parent=parent.winfo_toplevel()))


def pause(parent, message: str, title: str = "Action", ok_text: str = "Continue") -> bool:
    """Waits for the user. Returns True for Continue, False for Abort."""
    d = _Modal(parent, title, width=520)
    ttk.Label(d.body, text=message, wraplength=480, justify="left").grid(row=0, column=0, sticky="w", pady=(0, 14))
    d.result = False

    def go(_e=None):
        d.result = True
        d.destroy()

    row = ttk.Frame(d.body)
    row.grid(row=1, column=0, sticky="e")
    ttk.Button(row, text="Abort", command=d._cancel).pack(side="right", padx=(8, 0))
    b = ttk.Button(row, text=ok_text, style="Accent.TButton", command=go)
    b.pack(side="right")
    d.bind("<Return>", go)
    return bool(d.show(b))


def ask_update(parent) -> bool:
    """True for "Update now"; False for "Later" or a closed window."""
    d = _Modal(parent, "Update", width=360)
    ttk.Label(d.body, text="A new version is ready.\nUpdating closes the app and opens it again.",
              justify="left").grid(row=0, column=0, sticky="w", pady=(0, 14))

    def now():
        d.result = True
        d.destroy()

    row = ttk.Frame(d.body)
    row.grid(row=1, column=0, sticky="e")
    later = ttk.Button(row, text="Later", command=d._cancel)
    later.pack(side="right", padx=(8, 0))
    ttk.Button(row, text="Update now", style="Accent.TButton", command=now).pack(side="right")
    return bool(d.show(focus=later))        # a stray key never starts an update


def choose(parent, prompt: str, options: Sequence[str], title: str = "Choose"):
    d = _Modal(parent, title)
    ttk.Label(d.body, text=prompt, wraplength=420, justify="left").grid(row=0, column=0, sticky="w")
    var = tk.StringVar(value=options[0] if options else "")
    box = ttk.Combobox(d.body, textvariable=var, values=list(options), state="readonly", width=46)
    box.grid(row=1, column=0, sticky="ew", pady=(8, 12))

    def ok(_e=None):
        d.result = var.get()
        d.destroy()

    row = ttk.Frame(d.body)
    row.grid(row=2, column=0, sticky="e")
    ttk.Button(row, text="Cancel", command=d._cancel).pack(side="right", padx=(8, 0))
    ttk.Button(row, text="OK", style="Accent.TButton", command=ok).pack(side="right")
    d.bind("<Return>", ok)
    return d.show(box)


def info(parent, message: str, title: str = "Finance App") -> None:
    messagebox.showinfo(title, message, parent=parent.winfo_toplevel())


def error(parent, message: str, title: str = "Error") -> None:
    messagebox.showerror(title, message, parent=parent.winfo_toplevel())


def warn(parent, message: str, title: str = "Warning") -> None:
    messagebox.showwarning(title, message, parent=parent.winfo_toplevel())
