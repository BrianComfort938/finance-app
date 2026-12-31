"""Main window: top banner with menus, sidebar, lazily-built tabs, activity log."""
from __future__ import annotations

import datetime as dt
import importlib
import json
import logging
import os
import threading
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from .. import APP_DIR, APP_NAME, APP_VERSION, DATA_DIR, LOG_DIR, OUTPUT_DIR
from ..core import accounts, updates
from ..core.browser import PlaywrightService
from ..core.config import Config
from ..core.runner import TaskRunner
from ..store import Store
from ..store.schema import TABLES
from ..store.seed import seed_if_empty
from . import theme
from .base import BaseTab
from .bridge import TkBridge
from .dialogs import ask_update
from .widgets import AutoScrollFrame

# (group, title, module) - every module exposes ``class Tab(BaseTab)``
TABS: list[tuple[str, str, str]] = [
    ("", "Home", "home"),
    ("Payments", "Processor", "payments"),
    ("Payments", "Checks", "checks"),
    ("Working fund", "Review", "wf_review"),
    ("Working fund", "Request", "wf_request"),
    ("Working fund", "Dashboard", "wf_dashboard"),
    ("Working fund", "Balances", "wf_cash"),
    ("Working fund", "Close", "wf_balance"),
    ("Working fund", "Transactions", "wf_search"),
    ("Working fund", "USD", "usd"),
    ("Utilities", "Bills", "utilities"),
    ("Utilities", "Prepaid", "prepaid"),
    ("Missionaries", "Roster", "transfer"),
    ("Missionaries", "Allotments", "sacred_funds"),
    ("Missionaries", "Refills", "zone_refills"),
    ("Missionaries", "Food", "food"),
    ("Data", "Data Editor", "data_editor"),
    ("Data", "Reports", "reports"),
    ("Tools", "Portal", "portal"),
    ("", "Settings", "settings"),
]

# Settings pages (Settings tab -> select_page(name))
SETTINGS_PAGES = [
    ("mission", "Mission"), ("accounts", "Accounts"), ("apartments", "Apartments"),
    ("zones", "Zones"), ("wave_accounts", "Wave accounts"), ("vendors", "Vendors"), None,
    ("storage", "Storage"), ("cloud", "Cloud"), ("logins", "Logins"),
    ("printing", "Printing"), ("amounts", "Amounts"), ("legacy", "Legacy"),
]

REPORTS = [
    ("expenses_by_account", "Accounts"), ("monthly_expenses", "Months"),
    ("check_register", "Checks"), ("wave_cash", "Balances"),
    ("utility_history", "Bills"), ("sacred_history", "Allotments"),
    ("period_summary", "Periods"),
]


def _setup_logging() -> None:
    root = logging.getLogger("finance_app")
    if root.handlers:
        return
    root.setLevel(logging.INFO)
    fh = logging.FileHandler(LOG_DIR / "finance_app.log", encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root.addHandler(fh)


class FinanceApp(tk.Tk):
    def __init__(self, cfg: Config | None = None, store: Store | None = None, background: bool = True):
        super().__init__()
        _setup_logging()
        self.title(f"{APP_NAME} {APP_VERSION}")
        self.geometry("1320x860")
        self.minsize(1040, 660)
        self.cfg = cfg or Config()
        self.bridge = TkBridge(self)
        self.runner = TaskRunner(self.bridge)
        self.runner.on_change = self._update_busy
        self.bridge.log_sink = self._append_log
        self.bridge.progress_sink = self._set_progress
        self.playwright = PlaywrightService()   # shared IMOS browser (payments + journals); started on demand
        from ..core import printing
        printing.set_sink(lambda msg: self.bridge.log(msg, "ok"))

        self.store_error = ""
        self.store = store or self._open_store()
        accounts.bind_store(self.store)
        try:
            seed_if_empty(self.store, self.cfg)
        except Exception as e:  # noqa: BLE001
            self.store_error = f"Could not prepare the records store: {e}"
        self.numbered = 0
        try:
            from ..tasks.working_fund import ensure_numbers
            self.numbered = ensure_numbers(self.store)       # transactions recorded before numbers existed
        except Exception as e:  # noqa: BLE001
            logging.getLogger("finance_app").warning("could not number transactions: %s", e)

        theme.apply(self, self.cfg.get("view.theme") or "light", int(self.cfg.get("view.font_size") or 10))
        theme.on_change(self._recolor_log)

        self.tabs: dict[str, BaseTab | None] = {}
        self.frames: dict[str, ttk.Frame] = {}
        self.nav_buttons: dict[str, ttk.Button] = {}
        self.current: str | None = None
        self.show_log = tk.BooleanVar(value=bool(self.cfg.get("view.show_log", True)))
        self.show_sidebar = tk.BooleanVar(value=bool(self.cfg.get("view.show_sidebar", True)))
        self.theme_var = tk.StringVar(value=self.cfg.get("view.theme") or "light")
        self.font_var = tk.IntVar(value=int(self.cfg.get("view.font_size") or 10))

        self._build_banner()
        self._build_layout()
        self._recolor_log()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.report_callback_exception = self._tk_exception
        self.bind_all("<Control-z>", self._global_undo, add="+")
        self.bind_all("<F5>", lambda e: self.refresh_current())
        self.bind_all("<Control-comma>", lambda e: self.open("tab:settings"))
        self.bind_all("<Control-e>", lambda e: self.open("tab:data_editor"))
        self._shortcut_map: dict[str, dict] = {}
        self.bind_all("<KeyPress>", self._on_shortcut_key, add="+")
        for cls in ("TEntry", "TCombobox", "Text", "TSpinbox"):
            self.bind_class(cls, "<Escape>", self._leave_field, add="+")
        self.after(1500, self._rescan_shortcuts)
        self.store.subscribe(lambda t: self.bridge.post(self._update_storage_status))
        self.show_tab("home")
        self._update_storage_status()
        if self.store_error:
            self._append_log(self.store_error, "error")
        if self.numbered:
            self._append_log(f"Numbered {self.numbered} transaction(s) recorded before numbers existed.", "ok")
        self.setup = None                      # the first-time questions, while they are open
        self.update_requested = False          # main() starts the updater once the window has closed
        if background:
            self.after(4000, self._background_start)

    # ------------------------------------------------------------------ store
    def _open_store(self) -> Store:
        try:
            return Store(self.cfg)
        except Exception as e:  # noqa: BLE001
            self.store_error = f"Records store problem: {e}. Using the local SQLite file."
            self.cfg.set("storage", None)
            return Store(self.cfg)

    def _background_start(self) -> None:
        def work():
            try:
                dest = self.store.auto_backup_if_due()
                if dest:
                    self.bridge.log(f"Backup: {dest}", "ok")
            except Exception as e:  # noqa: BLE001
                self.bridge.log(f"Backup failed: {e}", "warn")
            self._retry_sync(quiet=True)
        threading.Thread(target=work, daemon=True, name="startup-maintenance").start()
        self.after(5 * 60 * 1000, self._periodic_sync)
        self._periodic_update_check()

    # ------------------------------------------------------------------ updates
    def _periodic_update_check(self) -> None:
        if updates.due():                       # once a day, however often the app is opened
            self.check_updates(quiet=True)
        self.after(60 * 60 * 1000, self._periodic_update_check)      # for an app left open overnight

    def check_updates(self, quiet: bool = False) -> None:
        def work():
            try:
                version = updates.check(sign_in=not quiet)
            except updates.UpdateError as e:
                if quiet:
                    self.bridge.log(str(e), "debug")
                else:
                    self.bridge.post(self.after, 0, lambda msg=str(e): messagebox.showwarning("Update", msg, parent=self))
                return
            if version:
                self.bridge.post(self.after, 0, self._offer_update, quiet)
                return
            updates.done_today()
            if not quiet:
                self.bridge.post(self.after, 0, lambda: messagebox.showinfo(
                    "Update", "This is the latest version.", parent=self))
        threading.Thread(target=work, daemon=True, name="update-check").start()

    def _offer_update(self, quiet: bool = False) -> None:
        if quiet and not updates.due():
            return                              # already answered today
        if quiet and (self.setup or self.runner.running_names or self.grab_current()):
            self.after(5 * 60 * 1000, self._offer_update, True)     # not in the middle of a task
            return
        updates.done_today()
        if ask_update(self):
            self.update_requested = True
            if not self._on_close():
                self.update_requested = False

    def _periodic_sync(self) -> None:
        threading.Thread(target=self._retry_sync, kwargs={"quiet": True}, daemon=True).start()
        self.after(5 * 60 * 1000, self._periodic_sync)

    def _retry_sync(self, quiet: bool = False) -> None:
        if not self.store.queue.pending():
            if not quiet:
                self.bridge.log("Sync: up to date.", "ok")
            return
        done, left = self.store.retry_queue()
        if done or not quiet:
            self.bridge.log(f"Sync: {done} copied, {left} waiting.",
                            "ok" if not left else "warn")
        self.bridge.post(self._update_storage_status)

    # ------------------------------------------------------------------ banner + menus
    def _build_banner(self) -> None:
        self.banner = ttk.Frame(self, style="Banner.TFrame", padding=(10, 0))
        self.banner.pack(fill="x", side="top")
        self.menus: dict[str, tk.Menu] = {}
        for name, builder in (("File", self._menu_file), ("Settings", self._menu_settings), ("View", self._menu_view),
                              ("Tasks", self._menu_tasks), ("Records", self._menu_records),
                              ("Reports", self._menu_reports), ("Sync", self._menu_sync), ("Tools", self._menu_tools),
                              ("Help", self._menu_help)):
            mb = ttk.Menubutton(self.banner, text=name, style="Banner.TMenubutton", width=len(name) + 1)
            menu = tk.Menu(mb, tearoff=False)
            builder(menu)
            mb["menu"] = menu
            mb.pack(side="left")
            self.menus[name] = menu

    def refresh_banner(self) -> None:
        """Kept for callers; the banner shows menus only."""

    def _update_storage_status(self) -> None:
        """Kept for callers; storage status lives in Sync > Status."""

    def _menu_file(self, m: tk.Menu) -> None:
        m.add_command(label="Backup", command=self.backup_now)
        m.add_command(label="Restore...", command=lambda: self.action("sync", "restore_backup"))
        m.add_separator()
        m.add_command(label="Export...", command=self.export_settings)
        m.add_command(label="Import...", command=self.import_settings)
        m.add_command(label="Migrate...", command=lambda: self.action("legacy", "open_import"))
        m.add_separator()
        m.add_command(label="Data folder", command=lambda: os.startfile(str(DATA_DIR)))
        m.add_command(label="Output folder", command=lambda: os.startfile(str(OUTPUT_DIR)))
        m.add_separator()
        m.add_command(label="Exit", command=self._on_close)

    def _menu_settings(self, m: tk.Menu) -> None:
        for item in SETTINGS_PAGES:
            if item is None:
                m.add_separator()
            else:
                m.add_command(label=item[1], command=lambda p=item[0]: self.open(f"settings:{p}"))
        m.add_separator()
        m.add_command(label="All", accelerator="Ctrl+,", command=lambda: self.open("tab:settings"))

    def _menu_view(self, m: tk.Menu) -> None:
        tm = tk.Menu(m, tearoff=False)
        for val, label in (("light", "Light"), ("dark", "Dark"), ("system", "System default")):
            tm.add_radiobutton(label=label, value=val, variable=self.theme_var, command=self._apply_view)
        m.add_cascade(label="Theme", menu=tm)
        fm = tk.Menu(m, tearoff=False)
        for val, label in ((9, "Small"), (10, "Normal"), (12, "Large"), (14, "Largest")):
            fm.add_radiobutton(label=label, value=val, variable=self.font_var, command=self._apply_view)
        m.add_cascade(label="Text", menu=fm)
        m.add_separator()
        m.add_checkbutton(label="Log", variable=self.show_log, command=self._apply_view)
        m.add_checkbutton(label="Sidebar", variable=self.show_sidebar, command=self._apply_view)
        m.add_separator()
        m.add_command(label="Refresh", accelerator="F5", command=self.refresh_current)

    def _menu_tasks(self, m: tk.Menu) -> None:
        groups: dict[str, tk.Menu] = {}
        for group, title, module in TABS:
            if module in ("settings", "data_editor", "reports"):
                continue
            if not group:
                m.add_command(label=title, command=lambda mod=module: self.show_tab(mod))
                continue
            if group not in groups:
                groups[group] = tk.Menu(m, tearoff=False)
                m.add_cascade(label=group, menu=groups[group])
            groups[group].add_command(label=title, command=lambda mod=module: self.show_tab(mod))

    def _menu_records(self, m: tk.Menu) -> None:
        by_group: dict[str, list] = {}
        for t in TABLES.values():
            by_group.setdefault(t.group, []).append(t)
        for group, tables in by_group.items():
            sub = tk.Menu(m, tearoff=False)
            for t in tables:
                sub.add_command(label=t.label, command=lambda n=t.name: self.open(f"editor:{n}"))
            m.add_cascade(label=group, menu=sub)
        m.add_separator()
        m.add_command(label="Data Editor", accelerator="Ctrl+E", command=lambda: self.open("tab:data_editor"))

    def _menu_reports(self, m: tk.Menu) -> None:
        for key, label in REPORTS:
            m.add_command(label=label, command=lambda k=key: self.open(f"report:{k}"))
        m.add_separator()
        m.add_command(label="All", command=lambda: self.open("tab:reports"))

    def _menu_sync(self, m: tk.Menu) -> None:
        m.add_command(label="Sync", command=lambda: threading.Thread(
            target=self._retry_sync, daemon=True).start())
        m.add_command(label="Status...", command=lambda: self.action("sync", "open_status"))
        m.add_separator()
        m.add_command(label="Push...", command=lambda: self.action("sync", "push_dialog"))
        m.add_command(label="Pull...", command=lambda: self.action("sync", "pull_dialog"))
        m.add_separator()
        m.add_command(label="Storage", command=lambda: self.open("settings:storage"))

    def _menu_tools(self, m: tk.Menu) -> None:
        m.add_command(label="Data Editor", command=lambda: self.open("tab:data_editor"))
        m.add_command(label="SQL", command=lambda: self.open("editor:__sql__"))
        m.add_command(label="Audit", command=lambda: self.open("editor:audit_log"))
        m.add_separator()
        m.add_command(label="Test...", command=lambda: self.action("sync", "open_status"))
        m.add_command(label="Publish...", command=lambda: self.action("publish", "open_publish"))
        m.add_command(label="Migrate...", command=lambda: self.action("legacy", "open_import"))
        m.add_separator()
        m.add_command(label="Portal", command=lambda: self.show_tab("portal"))
        m.add_command(label="Log file", command=lambda: os.startfile(str(LOG_DIR / "finance_app.log")))

    def _menu_help(self, m: tk.Menu) -> None:
        m.add_command(label="Guide", command=lambda: os.startfile(str(APP_DIR / "README.md")))
        m.add_command(label="Setup", command=self.open_setup)
        m.add_command(label="Shortcuts", command=self._shortcuts)
        m.add_command(label="Update", command=self.check_updates)
        m.add_separator()
        m.add_command(label="About", command=lambda: messagebox.showinfo(
            "About", f"{APP_NAME} {APP_VERSION}\n{DATA_DIR}", parent=self))

    # ------------------------------------------------------------------ first-time setup
    def open_setup(self) -> None:
        """The setup questions, in place of the whole window until they are done."""
        if self.setup:
            return
        if self.runner.running_names:
            messagebox.showinfo("Setup", "A task is running. Open setup when it is finished.", parent=self)
            return
        from .setup import SetupFlow
        self.banner.pack_forget()
        self.outer.pack_forget()
        self.setup = SetupFlow(self, self._close_setup)
        self.setup.pack(fill="both", expand=True)

    def _close_setup(self) -> None:
        self.setup.destroy()
        self.setup = None
        self.banner.pack(fill="x", side="top")
        self.outer.pack(fill="both", expand=True)
        self.show_tab("home")

    # ------------------------------------------------------------------ layout
    def _build_layout(self) -> None:
        self.outer = ttk.PanedWindow(self, orient="vertical")
        self.outer.pack(fill="both", expand=True)

        self.top = ttk.Frame(self.outer)
        self.outer.add(self.top, weight=5)
        self.top.columnconfigure(1, weight=1)
        self.top.rowconfigure(0, weight=1)

        self.side_host = AutoScrollFrame(self.top)
        self.side_host.canvas._theme_bg = "sidebar_bg"
        self.side_host.canvas.configure(width=200, background=theme.color("sidebar_bg"))
        self.side_host.inner.configure(style="Sidebar.TFrame", padding=(6, 8))
        self.side_host.grid(row=0, column=0, sticky="ns")
        side = self.side_host.inner
        last_group = None
        for group, title, module in TABS:
            if group and group != last_group:
                ttk.Label(side, text=group, style="Group.TLabel").pack(anchor="w", padx=14, pady=(10, 2))
            last_group = group or last_group
            b = ttk.Button(side, text=title, style="Nav.TButton", command=lambda m=module: self.show_tab(m))
            b.pack(fill="x")
            self.nav_buttons[module] = b

        self.content = ttk.Frame(self.top)
        self.content.grid(row=0, column=1, sticky="nsew")
        self.content.rowconfigure(0, weight=1)
        self.content.columnconfigure(0, weight=1)

        self.bottom = ttk.Frame(self.outer, padding=(8, 4))
        self.outer.add(self.bottom, weight=1)
        bar = ttk.Frame(self.bottom)
        bar.pack(fill="x")
        ttk.Label(bar, text="Log", font=("Segoe UI", 9, "bold")).pack(side="left")
        self.busy_var = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.busy_var, style="Muted.TLabel").pack(side="left", padx=12)
        ttk.Button(bar, text="Save...", command=self._save_log).pack(side="right")
        ttk.Button(bar, text="Clear", command=self._clear_log).pack(side="right", padx=6)
        self.stop_btn = ttk.Button(bar, text="Stop", command=self._stop_all, state="disabled")
        self.stop_btn.pack(side="right", padx=6)
        self.progress = ttk.Progressbar(bar, mode="determinate", length=180)
        self.progress.pack(side="right", padx=6)
        self.progress_text = tk.StringVar()
        ttk.Label(bar, textvariable=self.progress_text, style="Muted.TLabel").pack(side="right")
        self.log_box = ScrolledText(self.bottom, height=7, state="disabled", wrap="word", font=("Consolas", 9),
                                    relief="flat", borderwidth=1)
        self.log_box._is_log = True
        self.log_box.pack(fill="both", expand=True, pady=(4, 0))
        self._apply_layout_visibility()

    def _recolor_log(self) -> None:
        p = theme.palette()
        if not hasattr(self, "log_box"):
            return
        self.log_box.configure(background=p["log_bg"], foreground=p["fg"], insertbackground=p["fg"])
        for tag, key in (("info", "fg"), ("ok", "good"), ("warn", "warn"), ("error", "bad"),
                         ("debug", "muted"), ("time", "muted")):
            self.log_box.tag_configure(tag, foreground=p[key])
        if hasattr(self, "side_host"):
            self.side_host.canvas.configure(background=p["sidebar_bg"])

    def _apply_view(self) -> None:
        self.cfg.set("view.theme", self.theme_var.get())
        self.cfg.set("view.font_size", int(self.font_var.get()))
        self.cfg.set("view.show_log", bool(self.show_log.get()))
        self.cfg.set("view.show_sidebar", bool(self.show_sidebar.get()))
        try:
            self.cfg.save()
        except OSError:
            pass
        theme.apply(self, self.theme_var.get(), int(self.font_var.get()))
        self._apply_layout_visibility()
        self.show_tab(self.current or "home")
        self._update_storage_status()

    def _apply_layout_visibility(self) -> None:
        if self.show_sidebar.get():
            self.side_host.grid()
        else:
            self.side_host.grid_remove()
        panes = [str(p) for p in self.outer.panes()]
        if self.show_log.get() and str(self.bottom) not in panes:
            self.outer.add(self.bottom, weight=1)
        elif not self.show_log.get() and str(self.bottom) in panes:
            self.outer.forget(self.bottom)

    # ------------------------------------------------------------------ navigation
    def show_tab(self, module: str) -> BaseTab | None:
        if module not in self.frames:
            holder = ttk.Frame(self.content)
            holder.grid(row=0, column=0, sticky="nsew")
            self.frames[module] = holder
            self._build_tab(module, holder)
        self.frames[module].tkraise()
        for m, b in self.nav_buttons.items():
            b.configure(style="NavActive.TButton" if m == module else "Nav.TButton")
        self.current = module
        tab = self.tabs.get(module)
        if tab is not None:
            try:
                tab.on_show()
            except Exception:  # noqa: BLE001
                self._append_log(traceback.format_exc(), "debug")
            self._scan_shortcuts(module)
        return tab

    # ------------------------------------------------------------------ keyboard shortcuts
    _TYPING = ("Entry", "TEntry", "Text", "TCombobox", "Spinbox", "TSpinbox", "Listbox")

    def _scan_shortcuts(self, module: str) -> None:
        """Give every button of a tab a letter (its own if the tab chose one) and underline it."""
        tab = self.tabs.get(module)
        if tab is None:
            return
        used: dict[str, ttk.Button] = {}
        for key, btn in getattr(tab, "shortcuts", {}).items():
            try:
                text = str(btn.cget("text"))
                btn.configure(underline=text.lower().find(key))
                used[key] = btn
            except tk.TclError:
                pass
        chosen = set(used.values())

        def walk(w):
            for child in w.winfo_children():
                if isinstance(child, ttk.Button) and child not in chosen:
                    yield child
                elif isinstance(child, tk.Toplevel):
                    continue
                yield from walk(child)

        for btn in walk(tab):
            try:
                text = str(btn.cget("text") or "")
            except tk.TclError:
                continue
            prev = getattr(btn, "_shortcut_key", None)
            letters = ([prev] if prev else []) + [c.lower() for c in text if c.isalpha()]
            key = next((k for k in letters if k and k not in used and k in text.lower()), None)
            if key is None:
                btn.configure(underline=-1)
                continue
            btn._shortcut_key = key
            btn.configure(underline=text.lower().find(key))
            used[key] = btn
        self._shortcut_map[module] = used

    def _rescan_shortcuts(self) -> None:
        if self.current:
            try:
                self._scan_shortcuts(self.current)
            except Exception:  # noqa: BLE001
                pass
        self.after(1500, self._rescan_shortcuts)

    def _on_shortcut_key(self, event):
        if event.state & 0x0004 or event.state & 0x20000 or event.state & 0x0008:   # Ctrl / Alt
            return None
        if self.setup:
            return None
        ch = (event.char or "").lower()
        if not ch.isalpha() or len(ch) != 1:
            return None
        w = self.focus_get()
        if w is not None and (w.winfo_toplevel() is not self or w.winfo_class() in self._TYPING):
            return None
        btn = self._shortcut_map.get(self.current or "", {}).get(ch)
        if btn is None:
            return None
        try:
            if btn.winfo_viewable() and "disabled" not in btn.state():
                btn.invoke()
                return "break"
        except tk.TclError:
            pass
        return None

    def _leave_field(self, event):
        """Esc in a field hands the keyboard back to the shortcuts."""
        if event.widget.winfo_toplevel() is self:
            self.focus_set()
        return None

    def open(self, target: str) -> None:
        """'tab:<module>', 'settings:<page>', 'editor:<table>', 'report:<name>'."""
        if self.setup:
            return
        kind, _, name = target.partition(":")
        if kind == "tab":
            self.show_tab(name)
        elif kind == "settings":
            tab = self.show_tab("settings")
            if tab is not None and hasattr(tab, "select_page"):
                tab.select_page(name)
        elif kind == "editor":
            tab = self.show_tab("data_editor")
            if tab is not None and hasattr(tab, "select_table"):
                tab.select_table(name)
        elif kind == "report":
            tab = self.show_tab("reports")
            if tab is not None and hasattr(tab, "select_report"):
                tab.select_report(name)

    def action(self, module: str, func: str) -> None:
        """Call ``finance_app.ui.<module>.<func>(app)`` (sync dialogs, legacy import, portal publish)."""
        try:
            mod = importlib.import_module(f"finance_app.ui.{module}")
            fn = getattr(mod, func)
        except (ModuleNotFoundError, AttributeError):
            messagebox.showinfo(APP_NAME, "Not available.", parent=self)
            self._append_log(traceback.format_exc(), "debug")
            return
        try:
            fn(self)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP_NAME, str(e), parent=self)
            self._append_log(traceback.format_exc(), "error")

    def refresh_current(self) -> None:
        tab = self.tabs.get(self.current or "")
        if tab is not None:
            tab.on_show()

    def _build_tab(self, module: str, holder: ttk.Frame) -> None:
        try:
            mod = importlib.import_module(f"finance_app.ui.tabs.{module}")
            host = AutoScrollFrame(holder)
            host.pack(fill="both", expand=True)
            tab = mod.Tab(host.inner, self)
            tab.pack(fill="both", expand=True)
            self.tabs[module] = tab
        except ModuleNotFoundError as e:
            if e.name and e.name.endswith(f"tabs.{module}"):
                msg = "Not installed."
            else:
                msg = f"Missing package: {e.name}"
            self._tab_failed(holder, module, msg, traceback.format_exc())
        except Exception as e:  # noqa: BLE001 - one broken tab must not break the app
            self._tab_failed(holder, module, f"Failed to load: {e}", traceback.format_exc())

    def _tab_failed(self, holder, module, msg, tb) -> None:
        self.tabs[module] = None
        f = ttk.Frame(holder, padding=20)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text=msg, wraplength=800, justify="left").pack(anchor="w")
        self._append_log(f"[{module}] {tb}", "error")

    # ------------------------------------------------------------------ file actions
    def backup_now(self) -> None:
        def task(ctx):
            dest = self.store.backup("manual")
            if not dest:
                ctx.warn("Nothing to back up.")
            else:
                ctx.ok(f"Backup: {dest}")
            return dest
        self.runner.run(task, name="Backup")

    def export_settings(self) -> None:
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".json",
                                            initialfile=f"finance_app_settings_{dt.date.today():%Y%m%d}.json",
                                            filetypes=[("Settings", "*.json")])
        if not path:
            return
        data = json.loads(self.cfg.path.read_text(encoding="utf-8")) if self.cfg.path.exists() else {}
        for t in ("accounts", "apartments", "zones", "wave_accounts", "vendors"):
            data.setdefault("_tables", {})[t] = [
                {k: v for k, v in r.items() if k not in ("created_at", "updated_at")} for r in self.store.list(t)]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False, default=str)
        messagebox.showinfo("Export", "Exported. Passwords are not included.", parent=self)

    def import_settings(self) -> None:
        path = filedialog.askopenfilename(parent=self, filetypes=[("Settings", "*.json")])
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            messagebox.showerror("Import", f"Not a settings file: {e}", parent=self)
            return
        tables = data.pop("_tables", {})
        if not messagebox.askyesno("Import", "Replace the current settings?", parent=self):
            return
        for key, value in data.items():
            if isinstance(value, dict):
                for sub, v in value.items():
                    self.cfg.set(f"{key}.{sub}", v)
        self.cfg.save()
        for t, rows in tables.items():
            for r in rows:
                r.pop("id", None)
                try:
                    self.store.upsert(t, r)
                except Exception as e:  # noqa: BLE001
                    self._append_log(f"{t}: {e}", "warn")
        self.store.reload()
        self.refresh_banner()
        messagebox.showinfo("Import", "Imported.", parent=self)

    def _global_undo(self, event=None):
        w = self.focus_get()
        if isinstance(w, (tk.Entry, ttk.Entry, tk.Text, ttk.Combobox)):
            return None  # let text fields undo their own typing
        try:
            msg = self.store.undo()
        except Exception as e:  # noqa: BLE001
            msg = None
            self._append_log(f"Undo failed: {e}", "error")
        self._append_log(msg or "Nothing to undo.", "ok" if msg else "info")
        return "break"

    def _shortcuts(self) -> None:
        lines = [f"{k.upper()}  {str(b.cget('text'))}" for k, b in
                 sorted(self._shortcut_map.get(self.current or "", {}).items())]
        messagebox.showinfo("Shortcuts", "\n".join(lines + ["", "Esc  Leave a field", "Ctrl+Z  Undo", "F5  Refresh",
                                                         "Ctrl+E  Data Editor", "Ctrl+,  Settings"]), parent=self)

    # ------------------------------------------------------------------ log / progress
    def _append_log(self, message: str, level: str = "info") -> None:
        stamp = dt.datetime.now().strftime("%H:%M:%S")
        self.log_box.configure(state="normal")
        self.log_box.insert("end", f"{stamp}  ", "time")
        self.log_box.insert("end", f"{message}\n", level if level in ("info", "ok", "warn", "error", "debug") else "info")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _save_log(self) -> None:
        path = filedialog.asksaveasfilename(defaultextension=".txt", initialfile="finance_app_log.txt",
                                            filetypes=[("Text", "*.txt")])
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.log_box.get("1.0", "end"))

    def _set_progress(self, current: float, total: float, text: str = "") -> None:
        if total and total > 0:
            self.progress.configure(mode="determinate", maximum=total, value=current)
        else:
            self.progress.configure(value=0)
        self.progress_text.set(text)

    def _update_busy(self) -> None:
        names = self.runner.running_names
        if names:
            self.busy_var.set(", ".join(names))
            self.stop_btn.configure(state="normal")
        else:
            self.busy_var.set("")
            self.stop_btn.configure(state="disabled")
            self.progress.configure(value=0)
            self.progress_text.set("")

    def _stop_all(self) -> None:
        self.runner.cancel_all()
        self._append_log("Stopping.", "warn")

    # ------------------------------------------------------------------ errors / shutdown
    def _tk_exception(self, exc, val, tb) -> None:
        text = "".join(traceback.format_exception(exc, val, tb))
        logging.getLogger("finance_app").error(text)
        self._append_log(text, "error")

    def _on_close(self) -> bool:
        """True once the window has closed; False if the person chose to stay."""
        if self.runner.running_names:
            if not messagebox.askyesno("Quit", "Tasks are running. Quit?", parent=self):
                return False
        self.runner.cancel_all()
        try:
            self.playwright.stop()
        except Exception:  # noqa: BLE001
            pass
        for tab in self.tabs.values():
            if tab is not None:
                try:
                    tab.on_close()
                except Exception:  # noqa: BLE001
                    pass
        try:
            self.store.close()
        except Exception:  # noqa: BLE001
            pass
        self.destroy()
        return True


def main() -> None:
    app = FinanceApp()
    from ..tasks.setup import needed
    if needed(app.cfg, app.store):
        app.open_setup()
    app.mainloop()
    if app.update_requested:
        updates.start("--update")
