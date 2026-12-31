"""Light / dark themes (hand-made palettes on ttk 'clam'), font size, and live switching.

    theme.apply(root, "dark", 11)     # 'light' | 'dark' | 'system'
    theme.color("bad")                # current palette colour
    theme.track(widget)               # re-colour a tk widget / DataTable when the theme changes
"""
from __future__ import annotations

import tkinter as tk
import weakref
from tkinter import font as tkfont
from tkinter import ttk

PALETTES: dict[str, dict[str, str]] = {
    "light": {
        "bg": "#f3f4f6", "surface": "#ffffff", "fg": "#1f2328", "muted": "#6b7280",
        "accent": "#1f5fbf", "accent_hover": "#174a96", "accent_fg": "#ffffff",
        "border": "#cfd5dd", "select_bg": "#cfe0fb", "select_fg": "#0b1b33",
        "row_alt": "#f6f8fb", "entry_bg": "#ffffff", "disabled": "#9aa3ad",
        "banner_bg": "#1f3b63", "banner_fg": "#ffffff", "banner_hover": "#2c5288",
        "sidebar_bg": "#e9edf3", "nav_active": "#d6e2f5",
        "good": "#1b7f3b", "warn": "#9a6a00", "bad": "#b00020", "info": "#1f2328",
        "log_bg": "#fbfbfc", "heading_bg": "#e7ebf0",
    },
    "dark": {
        "bg": "#1e1f22", "surface": "#2b2d31", "fg": "#e6e6e6", "muted": "#9aa0a6",
        "accent": "#4f8ff7", "accent_hover": "#3b78db", "accent_fg": "#ffffff",
        "border": "#3c3f45", "select_bg": "#2f4f7f", "select_fg": "#ffffff",
        "row_alt": "#26282c", "entry_bg": "#2b2d31", "disabled": "#6b6f76",
        "banner_bg": "#14161a", "banner_fg": "#e6e6e6", "banner_hover": "#2a2d33",
        "sidebar_bg": "#232428", "nav_active": "#2f3a4d",
        "good": "#5fd38d", "warn": "#e3b341", "bad": "#ff6b6b", "info": "#e6e6e6",
        "log_bg": "#1a1b1e", "heading_bg": "#30333a",
    },
}

_current = {"mode": "light", "name": "light", "size": 10}
_tracked: "weakref.WeakSet" = weakref.WeakSet()
_listeners: list = []


def windows_prefers_dark() -> bool:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except Exception:  # noqa: BLE001
        return False


def palette() -> dict[str, str]:
    return PALETTES[_current["name"]]


def color(key: str) -> str:
    return palette().get(key, "#000000")


def mode() -> str:
    return _current["mode"]


def font_size() -> int:
    return _current["size"]


def track(widget) -> None:
    """Re-colour this widget whenever the theme changes (Text, Canvas, Listbox, DataTable...)."""
    _tracked.add(widget)
    _recolor(widget)


def on_change(fn) -> None:
    _listeners.append(fn)


def apply(root: tk.Misc, theme_mode: str = "light", size: int | None = None) -> None:
    name = theme_mode
    if theme_mode == "system":
        name = "dark" if windows_prefers_dark() else "light"
    if name not in PALETTES:
        name = "light"
    _current.update(mode=theme_mode, name=name, size=int(size or _current["size"]))
    p = PALETTES[name]
    size = _current["size"]

    for fname in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont"):
        try:
            f = tkfont.nametofont(fname)
            f.configure(family="Segoe UI", size=size)
        except tk.TclError:
            pass
    try:
        tkfont.nametofont("TkFixedFont").configure(family="Consolas", size=max(8, size - 1))
    except tk.TclError:
        pass

    s = ttk.Style(root)
    s.theme_use("clam")
    base = ("Segoe UI", size)
    bold = ("Segoe UI", size, "bold")
    s.configure(".", background=p["bg"], foreground=p["fg"], fieldbackground=p["entry_bg"],
                bordercolor=p["border"], lightcolor=p["bg"], darkcolor=p["bg"], troughcolor=p["bg"],
                selectbackground=p["select_bg"], selectforeground=p["select_fg"], insertcolor=p["fg"],
                focuscolor=p["accent"], font=base)
    s.map(".", foreground=[("disabled", p["disabled"])])
    s.configure("TFrame", background=p["bg"])
    s.configure("TLabel", background=p["bg"], foreground=p["fg"])
    s.configure("Title.TLabel", font=("Segoe UI", size + 6, "bold"))
    s.configure("Muted.TLabel", foreground=p["muted"])
    s.configure("Bold.TLabel", font=bold)
    s.configure("Question.TLabel", font=("Segoe UI", size + 10, "bold"))
    s.configure("Group.TLabel", font=("Segoe UI", max(7, size - 2), "bold"), foreground=p["muted"],
                background=p["sidebar_bg"])
    s.configure("TButton", background=p["surface"], foreground=p["fg"], bordercolor=p["border"],
                lightcolor=p["surface"], darkcolor=p["surface"], padding=(10, 4), font=base)
    s.map("TButton", background=[("pressed", p["select_bg"]), ("active", p["heading_bg"])],
          foreground=[("disabled", p["disabled"])])
    s.configure("Accent.TButton", background=p["accent"], foreground=p["accent_fg"], bordercolor=p["accent"],
                lightcolor=p["accent"], darkcolor=p["accent"], font=bold)
    s.map("Accent.TButton", background=[("disabled", p["border"]), ("pressed", p["accent_hover"]),
                                        ("active", p["accent_hover"])],
          foreground=[("disabled", p["disabled"])])
    s.configure("Danger.TButton", foreground=p["bad"])
    for st, edge, back in (("Choice.TButton", p["border"], p["surface"]), ("ChoiceOn.TButton", p["accent"], p["nav_active"])):
        s.configure(st, anchor="w", padding=(18, 14), font=("Segoe UI", size + 2), bordercolor=edge, background=back,
                    lightcolor=back, darkcolor=back)
    # sidebar
    s.configure("Sidebar.TFrame", background=p["sidebar_bg"])
    s.configure("Sidebar.TLabel", background=p["sidebar_bg"], foreground=p["accent"], font=("Segoe UI", size + 2, "bold"))
    for st, bgc, f in (("Nav.TButton", p["sidebar_bg"], base), ("NavActive.TButton", p["nav_active"], bold)):
        s.configure(st, anchor="w", padding=(14, 5), relief="flat", background=bgc, foreground=p["fg"],
                    bordercolor=bgc, lightcolor=bgc, darkcolor=bgc, font=f)
        s.map(st, background=[("active", p["nav_active"])])
    # banner
    s.configure("Banner.TFrame", background=p["banner_bg"])
    s.configure("Banner.TLabel", background=p["banner_bg"], foreground=p["banner_fg"], font=base)
    s.configure("BannerTitle.TLabel", background=p["banner_bg"], foreground=p["banner_fg"],
                font=("Segoe UI", size + 2, "bold"))
    s.configure("BannerMuted.TLabel", background=p["banner_bg"], foreground="#aab4c3", font=("Segoe UI", max(8, size - 1)))
    s.layout("Banner.TMenubutton", [("Menubutton.border", {"sticky": "nswe", "children": [
        ("Menubutton.padding", {"sticky": "nswe", "children": [("Menubutton.label", {"sticky": ""})]})]})])
    s.configure("Banner.TMenubutton", background=p["banner_bg"], foreground=p["banner_fg"], arrowcolor=p["banner_bg"],
                bordercolor=p["banner_bg"], lightcolor=p["banner_bg"], darkcolor=p["banner_bg"], padding=(10, 6),
                relief="flat", font=base, arrowsize=0)
    s.map("Banner.TMenubutton", background=[("active", p["banner_hover"]), ("pressed", p["banner_hover"])],
          foreground=[("active", p["banner_fg"])])
    # inputs
    for w in ("TEntry", "TCombobox", "TSpinbox"):
        s.configure(w, fieldbackground=p["entry_bg"], foreground=p["fg"], background=p["surface"],
                    bordercolor=p["border"], lightcolor=p["border"], darkcolor=p["border"], arrowcolor=p["fg"],
                    insertcolor=p["fg"])
        s.map(w, fieldbackground=[("readonly", p["entry_bg"]), ("disabled", p["bg"])],
              foreground=[("disabled", p["disabled"])], bordercolor=[("focus", p["accent"])])
    for w in ("TCheckbutton", "TRadiobutton"):
        s.configure(w, background=p["bg"], foreground=p["fg"], indicatorbackground=p["entry_bg"],
                    indicatorforeground=p["accent"], upperbordercolor=p["border"], lowerbordercolor=p["border"])
        s.map(w, background=[("active", p["bg"])], indicatorbackground=[("selected", p["entry_bg"])],
              foreground=[("disabled", p["disabled"])])
    s.configure("TLabelframe", background=p["bg"], bordercolor=p["border"], lightcolor=p["bg"], darkcolor=p["bg"])
    s.configure("TLabelframe.Label", background=p["bg"], foreground=p["fg"], font=bold)
    s.configure("TNotebook", background=p["bg"], bordercolor=p["border"], tabmargins=(2, 4, 2, 0))
    s.configure("TNotebook.Tab", background=p["heading_bg"], foreground=p["fg"], padding=(12, 4),
                bordercolor=p["border"], lightcolor=p["heading_bg"])
    s.map("TNotebook.Tab", background=[("selected", p["surface"])], foreground=[("selected", p["accent"])])
    s.configure("Treeview", background=p["surface"], fieldbackground=p["surface"], foreground=p["fg"],
                bordercolor=p["border"], rowheight=int(size * 2.4))
    s.map("Treeview", background=[("selected", p["select_bg"])], foreground=[("selected", p["select_fg"])])
    s.configure("Treeview.Heading", background=p["heading_bg"], foreground=p["fg"], font=bold, relief="flat",
                bordercolor=p["border"], lightcolor=p["heading_bg"], darkcolor=p["heading_bg"])
    s.map("Treeview.Heading", background=[("active", p["select_bg"])])
    for orient in ("Vertical", "Horizontal"):
        s.configure(f"{orient}.TScrollbar", background=p["heading_bg"], troughcolor=p["bg"],
                    bordercolor=p["bg"], arrowcolor=p["muted"], lightcolor=p["heading_bg"], darkcolor=p["heading_bg"])
    s.configure("TProgressbar", background=p["accent"], troughcolor=p["heading_bg"], bordercolor=p["border"])
    s.configure("TPanedwindow", background=p["border"])
    s.configure("TSeparator", background=p["border"])
    s.configure("Status.TLabel", background=p["bg"])

    # classic tk widgets created later
    root.option_add("*Text.background", p["surface"])
    root.option_add("*Text.foreground", p["fg"])
    root.option_add("*Text.insertBackground", p["fg"])
    root.option_add("*Text.selectBackground", p["select_bg"])
    root.option_add("*Listbox.background", p["surface"])
    root.option_add("*Listbox.foreground", p["fg"])
    root.option_add("*Canvas.background", p["bg"])
    root.option_add("*Menu.background", p["surface"])
    root.option_add("*Menu.foreground", p["fg"])
    root.option_add("*Menu.activeBackground", p["select_bg"])
    root.option_add("*Menu.activeForeground", p["select_fg"])
    root.option_add("*TCombobox*Listbox.background", p["surface"])
    root.option_add("*TCombobox*Listbox.foreground", p["fg"])
    root.option_add("*TCombobox*Listbox.selectBackground", p["select_bg"])
    root.option_add("*TCombobox*Listbox.selectForeground", p["select_fg"])
    try:
        root.configure(background=p["bg"])
    except tk.TclError:
        pass
    _walk(root)
    for w in list(_tracked):
        _recolor(w)
    for fn in list(_listeners):
        try:
            fn()
        except Exception:  # noqa: BLE001
            pass


def _walk(w) -> None:
    _recolor(w)
    for child in w.winfo_children():
        _walk(child)


def _recolor(w) -> None:
    p = palette()
    try:
        if hasattr(w, "apply_theme"):
            w.apply_theme(p)
            return
        cls = w.winfo_class()
        if cls in ("Text",):
            w.configure(background=p["log_bg"] if getattr(w, "_is_log", False) else p["surface"],
                        foreground=p["fg"], insertbackground=p["fg"], selectbackground=p["select_bg"],
                        highlightbackground=p["border"], highlightcolor=p["accent"])
        elif cls == "Canvas":
            w.configure(background=getattr(w, "_theme_bg", None) and p[w._theme_bg] or p["bg"],
                        highlightthickness=0)
        elif cls == "Listbox":
            w.configure(background=p["surface"], foreground=p["fg"], selectbackground=p["select_bg"],
                        selectforeground=p["select_fg"])
        elif cls == "Menu":
            w.configure(background=p["surface"], foreground=p["fg"], activebackground=p["select_bg"],
                        activeforeground=p["select_fg"], selectcolor=p["accent"])
        elif cls in ("Toplevel", "Tk", "Frame"):
            w.configure(background=p["bg"])
        elif cls == "Label":
            w.configure(background=p["bg"], foreground=p["fg"])
    except tk.TclError:
        pass
