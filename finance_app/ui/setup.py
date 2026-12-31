"""First-time setup: one question at a time, over the whole window.

Every answer is saved when Next is pressed, so setup carries on where it stopped if the app is closed.
``STEPS`` is the whole flow, in order. This is the one place besides Home where help text belongs.
"""
from __future__ import annotations

import datetime as dt
import tkinter as tk
from dataclasses import dataclass
from tkinter import messagebox, ttk
from typing import Any, Callable

from ..core import printing
from ..tasks import setup as S
from ..tasks import working_fund as wf
from . import theme
from .settings_storage import SECRET_FIELDS, fields_for, new_spec, onedrive_root
from .widgets import AutoScrollFrame

SERVERS = ("MongoDB", "MySQL", "PostgreSQL", "SQL Server", "Oracle", "OneDrive Excel")


@dataclass
class Step:
    name: str                                   # what the last page calls it when it was skipped
    question: str
    hint: str = ""
    key: str = ""                               # the setting it fills
    kind: str = "text"                          # text | secret | choice | or a page of its own: "server", ...
    check: Callable[[str], Any] = S.text        # the typed text -> the value to save, or ValueError
    options: tuple[tuple[str, str], ...] = ()   # choice: (value, label)
    needed: bool = False                        # no Skip button
    where: str = ""                             # where to change it later


STEPS: dict[str, Step] = {
    "mission": Step("Mission", "Which mission is this computer for?",
                    "The app only shows phone transactions for this mission.",
                    key="mission.cloud_key", kind="choice", needed=True,
                    options=(("east", "East"), ("south", "South"), ("north", "North")), where="Mission"),
    "name": Step("Mission name", "What is the mission's full name?",
                 "This goes at the top of the forms. Fix it here if it's wrong.",
                 key="mission.name", needed=True, where="Mission"),
    "president": Step("Mission president", "Who is the mission president?",
                      "First and last name, the way it should look on the forms.",
                      key="mission.president", needed=True, where="Mission"),
    "secretary": Step("Finance secretary", "Who is the finance secretary?",
                      "First and last name of the person using this app. It goes on the payment request forms.",
                      key="mission.finance_secretary", needed=True, where="Mission"),
    "unit": Step("Unit", "What is the mission's unit code?",
                 "It's on every line of an old payment request form. With no form to check, leave this as it is.",
                 key="finance.unit_code", needed=True, where="Mission"),
    "glbu": Step("GLBU", "What is the mission's GLBU number?",
                 "It's the four-digit number at the start of an account in IMOS. If it can't be checked, leave this "
                 "as it is.",
                 key="finance.ledger_prefix", check=S.digits, needed=True, where="Mission"),
    "bank": Step("Bank account", "Which bank account does the mission use in IMOS?",
                 "Open a journal in IMOS and copy the bank account from the list, for example 900 1020. "
                 "Without it, the app looks for the one named Mission Bank Account.",
                 key="finance.mission_bank_account", where="Mission"),
    "storage": Step("Storage", "Where should the records be kept?",
                    "This computer always has them, and that's enough to start. A server holds a second copy in case the "
                    "computer breaks, and can be added later.",
                    kind="choice", needed=True, where="Storage",
                    options=(("local", "Only on this computer (recommended)"),
                             ("server", "On this computer and on a server"))),
    "server": Step("Server", "Which server should get a copy?",
                   "Whoever looks after the server has these details. If they aren't at hand, press Skip.", kind="server", where="Storage"),
    "another": Step("Server", "The server is connected. Is there another one?", kind="choice", needed=True,
                    options=(("no", "No, continue"), ("yes", "Yes, connect another")), where="Storage"),
    "portal": Step("Phone portal", "What is the address of the phone portal?",
                   "The app needs it to bring in transactions entered on phones. Whoever runs the portal sends it "
                   "privately: one long line that starts with mongodb+srv://. Copy the whole line, then press Paste.", key="cloud.mongodb_uri", kind="portal", check=S.uri, where="Cloud"),
    "username": Step("Church username", "What is the Church account username?",
                     "It's the one for signing in to IMOS. The app uses it to fill in payments there.",
                     key="imos.username", where="Logins"),
    "password": Step("Church password", "What is the password for that account?",
                     "Without it, the app asks every time it signs in.",
                     key="imos.password", kind="secret", check=lambda v: S.text(v) and v, where="Logins"),
    "phone": Step("Wave phone", "What is the office's Wave phone number?",
                  "The app signs in to Wave with it to look up the power and water bills.",
                  key="wave.phone", check=S.phone, where="Logins"),
    "pin": Step("Wave PIN", "What is the PIN for that Wave account?",
                "Without it, the app asks every time it signs in.",
                key="wave.pin", kind="secret", check=S.digits, where="Logins"),
    "period": Step("Period", "What is the current working fund period?",
                   "Add one to the number on the last closing form: after WF 007, enter 8. "
                   "A brand new working fund starts at 1.",
                   key="working_fund.period", check=S.period, needed=True, where="Amounts"),
    "start": Step("Starting amount", "How much was in the working fund when this period began?",
                  "Count cash and Wave together, in XOF. If nobody knows, leave this as it is.",
                  check=S.amount, needed=True),
    "wave": Step("Wave balance", "How much is in the Wave account now?",
                 "Open Wave on the office phone and enter the balance, in XOF.", check=S.amount,
                 where="Wave accounts"),
    "printer": Step("Check printer", "Which printer prints the checks?",
                    "Everything else goes to the printer Windows normally uses.", key="printing.check_printer",
                    kind="printer", where="Printing"),
    "apartments": Step("Apartments", "Which apartments does the mission have?",
                       "Press Import to load an Excel list, or Add to type one in. Each apartment needs a code and a name. "
                       "Add the meter numbers too, so the app can check the power and water bills.",
                       kind="apartments", where="Apartments"),
}


class SetupFlow(ttk.Frame):
    def __init__(self, app, on_done: Callable[[], None]):
        super().__init__(app)
        self.app, self.cfg, self.store, self.on_done = app, app.cfg, app.store, on_done
        self.first_time = not self.cfg.get("setup.done")
        self.saved_portal = bool(self.cfg.get("cloud.mongodb_uri"))     # the installer has already asked for it
        self.server_wanted = self.server_added = False
        self.had_wave = self.store.count("wave_accounts") > 0
        self.skipped: list[str] = list(self.cfg.get("setup.skipped") or [])
        self.current = ""
        self.value: Any = None                  # the page's answer: a tk variable, or None
        self.busy = False
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self.bar = ttk.Progressbar(self, mode="determinate")
        self.bar.grid(row=0, column=0, sticky="ew")
        self.scroll = AutoScrollFrame(self)
        self.scroll.grid(row=1, column=0, sticky="nsew")
        self.scroll.inner.columnconfigure((0, 2), weight=1)
        self.page = ttk.Frame(self.scroll.inner)
        self.buttons = ttk.Frame(self.scroll.inner, padding=(24, 0, 24, 24))
        self.buttons.grid(row=1, column=1, sticky="ew")
        self.back_btn = ttk.Button(self.buttons, text="Back", command=self.back)
        self.next_btn = ttk.Button(self.buttons, text="Next", style="Accent.TButton", command=self.next, width=12)
        self.skip_btn = ttk.Button(self.buttons, text="Skip", command=self.skip)
        self.close_btn = ttk.Button(self.buttons, text="Close", command=self.finish)
        self.back_btn.pack(side="left")
        self.next_btn.pack(side="right")
        self.bind_all("<Return>", self._enter, add="+")
        step = self.cfg.get("setup.step")
        self.show(step if self.first_time and step in STEPS and self.applies(step) else "")

    # ------------------------------------------------------------------ order
    def applies(self, name: str) -> bool:
        if name in ("server", "another"):
            return self.server_wanted and (name == "server" or self.server_added)
        if name == "portal":
            return not (self.first_time and self.saved_portal)
        if name == "start":
            return self.current == "start" or not wf.find_period_row(self.store, wf.current_period(self.cfg)) \
                or not self.first_time
        if name == "wave":
            return not self.had_wave
        return True

    def order(self) -> list[str]:
        return [n for n in STEPS if self.applies(n)]

    def _go(self, by: int) -> None:
        names = list(STEPS)
        i = names.index(self.current) + by if self.current in names else (0 if by > 0 else len(names) - 1)
        while 0 <= i < len(names) and not self.applies(names[i]):
            i += by
        self.show(names[i] if 0 <= i < len(names) else ("" if by < 0 else "done"))

    def back(self) -> None:
        if not self.busy:
            self.server_wanted = self.server_wanted and self.current not in ("server", "another")
            self._go(-1)

    # ------------------------------------------------------------------ pages
    def show(self, name: str) -> None:
        """Draw a page: "" is the welcome, "done" the last one."""
        self.current, self.value = name, None
        if self.first_time and name in STEPS:
            self.cfg.set("setup.started", True)
            self.cfg.set("setup.step", name)
            self._save()
        order = self.order()
        self.bar.configure(maximum=len(order) + 1, value=0 if not name else
                           order.index(name) + 1 if name in order else len(order) + 1)
        self.page.destroy()
        self.page = ttk.Frame(self.scroll.inner, padding=(24, 48, 24, 24))
        self.page.grid(row=0, column=1, sticky="n")
        self.scroll.canvas.yview_moveto(0)
        self.error = None
        for b in (self.back_btn, self.next_btn):
            b.configure(state="normal")
        self.skip_btn.pack_forget()
        self.close_btn.pack_forget()
        self.next_btn.configure(text="Next", command=self.next)
        if not name:
            self.back_btn.configure(state="disabled")
            self._welcome()
        elif name == "done":
            self._done()
        else:
            step = STEPS[name]
            self._heading(step.question, step.hint)
            getattr(self, f"_{step.kind}", self._text)(step)
            if not step.needed:
                self.skip_btn.pack(side="right", padx=10)
        if not self.first_time and name != "done":
            self.close_btn.pack(side="left", padx=10)
        self.error = ttk.Label(self.page, text="", foreground=theme.color("bad"), wraplength=560, justify="left")
        self.error.pack(anchor="w", pady=(12, 0))

    def _heading(self, question: str, hint: str) -> None:
        ttk.Label(self.page, text=question, style="Question.TLabel", wraplength=560, justify="left").pack(anchor="w")
        if hint:
            ttk.Label(self.page, text=hint, wraplength=560, justify="left").pack(anchor="w", pady=(8, 0))
        ttk.Frame(self.page, width=560, height=20).pack()

    def _welcome(self) -> None:
        self._heading("Welcome to the Finance App" if self.first_time else "Setup",
                      "There are a few questions to answer before the app is ready to use.\n\n"
                      "Answers save along the way, so it's fine to close the app and finish later. "
                      "Any question with a Skip button can wait, and Settings has all of this if something changes.")
        self.next_btn.configure(text="Start")
        self.next_btn.focus_set()

    def _done(self) -> None:
        left = [STEPS[n] for n in STEPS if n in self.skipped]
        self._heading("The app is ready", "To go through the questions again, open Help > Setup.")
        if left:
            ttk.Label(self.page, text="Skipped for now", style="Bold.TLabel").pack(anchor="w", pady=(0, 6))
            for s in left:
                ttk.Label(self.page, text=f"{s.name}: Settings > {s.where}").pack(anchor="w", pady=2)
        self.next_btn.configure(text="Open", command=self.finish)
        self.next_btn.focus_set()

    # -- kinds of question
    def _text(self, step: Step, secret: bool = False) -> ttk.Frame:
        have = self._prefill(step)
        self.value = tk.StringVar(value="" if secret else have)
        self.kept = bool(have) and secret
        row = ttk.Frame(self.page)
        row.pack(fill="x")
        entry = ttk.Entry(row, textvariable=self.value, show="*" if secret else "", style="Big.TEntry",
                          font=("Segoe UI", theme.font_size() + 3))
        entry.pack(side="left", fill="x", expand=True)
        if secret:
            shown = tk.BooleanVar()
            ttk.Checkbutton(self.page, text="Show", variable=shown,
                            command=lambda: entry.configure(show="" if shown.get() else "*")).pack(anchor="w", pady=(8, 0))
            if self.kept:
                ttk.Label(self.page, text="There's already one saved. Leave this empty to keep it.").pack(anchor="w", pady=(8, 0))
        entry.focus_set()
        entry.select_range(0, "end")
        entry.icursor("end")
        return row

    def _secret(self, step: Step) -> None:
        self._text(step, secret=True)

    def _portal(self, step: Step) -> None:
        def paste():
            try:
                self.value.set(self.clipboard_get().strip())
            except tk.TclError:
                self.fail("Nothing is copied yet.")
        ttk.Button(self._text(step, secret=True), text="Paste", command=paste).pack(side="left", padx=(8, 0))

    def _choice(self, step: Step) -> None:
        self.value = tk.StringVar(value=self._prefill(step))
        for value, label in step.options:
            b = ttk.Button(self.page, text=label, command=lambda v=value: (self.value.set(v), self.next()),
                           style="ChoiceOn.TButton" if value == self.value.get() else "Choice.TButton")
            b.pack(fill="x", pady=4)
            if value == self.value.get():
                b.focus_set()

    def _printer(self, step: Step) -> None:
        found = printing.list_printers()
        self.value = tk.StringVar(value=self._prefill(step))
        if not found:
            ttk.Label(self.page, text="Windows doesn't have a printer yet. Add one there, or press Skip.").pack(anchor="w")
        box = ttk.Combobox(self.page, textvariable=self.value, values=found, state="readonly",
                           font=("Segoe UI", theme.font_size() + 3))
        box.pack(fill="x")

        def test():
            if not self.value.get():
                self.fail("Choose a printer first.")
                return
            from ..tasks import payments
            self.cfg.set(step.key, self.value.get())
            self._save()
            self._run(lambda ctx: payments.print_test_check(ctx, self.cfg), "Printing a test check...",
                      lambda _res: self.say("Sent to the printer."))
        ttk.Button(self.page, text="Print a test check", command=test).pack(anchor="w", pady=(12, 0))
        box.focus_set()

    def _apartments(self, _step: Step) -> None:
        from .table_editor import TableEditor
        holder = ttk.Frame(self.page, width=900, height=380)
        holder.pack_propagate(False)
        holder.pack()
        TableEditor(holder, self.app, "apartments", height=10).pack(fill="both", expand=True)

    def _server(self, _step: Step) -> None:
        kinds = [k for k in SERVERS if not k.startswith("OneDrive") or onedrive_root()]
        self.kind = tk.StringVar(value=kinds[0])
        row = ttk.Frame(self.page)
        row.pack(fill="x")
        row.columnconfigure(1, weight=1)
        ttk.Label(row, text="Type", width=12).grid(row=0, column=0, sticky="w", pady=4)
        box = ttk.Combobox(row, textvariable=self.kind, values=kinds, state="readonly")
        box.grid(row=0, column=1, sticky="ew")
        fields = ttk.Frame(self.page)
        fields.pack(fill="x")
        fields.columnconfigure(1, weight=1)

        def draw(_e=None):
            for w in fields.winfo_children():
                w.destroy()
            self.spec = new_spec(self.kind.get(), {b["id"] for b in self.store.storage_config()["backends"]})
            self.fields: dict[str, tuple[str, str, tk.StringVar]] = {}
            for r, (key, label, ftype, _h) in enumerate(
                    f for f in fields_for(self.spec) if f[0] not in ("prefix", "odbc_driver")):
                var = tk.StringVar(value=str(self.spec.get(key) or ""))
                ttk.Label(fields, text=label, width=12).grid(row=r, column=0, sticky="w", pady=4)
                ttk.Entry(fields, textvariable=var, show="*" if ftype == "secret" else "").grid(row=r, column=1, sticky="ew")
                self.fields[key] = (label, ftype, var)
        box.bind("<<ComboboxSelected>>", draw)
        draw()
        self.next_btn.configure(text="Connect")

    # ------------------------------------------------------------------ values
    def _prefill(self, step: Step) -> str:
        name = self.current
        if name == "storage":
            return "server" if len(self.store.storage_config()["backends"]) > 1 else "local"
        if name == "another":
            return "no"
        if name == "mission" and self.first_time and not self.cfg.path.exists():
            return ""
        if name == "name" and not self.cfg.get(step.key):
            return f"Côte d'Ivoire Abidjan {str(self.cfg.get('mission.cloud_key')).title()} Mission"
        if name == "period" and self.first_time and "period" not in self._answered():
            known = [r["period"] for r in self.store.list("fund_periods") if str(r.get("period") or "").isdigit()]
            return max(known, key=int) if known else ""
        if name == "start":
            return f"{wf.fund_start(self.store, self.cfg, wf.current_period(self.cfg)):,}"
        return str(self.cfg.get(step.key) or "") if step.key else ""

    def _answered(self) -> list[str]:
        return list(self.cfg.get("setup.answered") or [])

    def next(self) -> None:
        if self.busy:
            return
        name = self.current
        if name not in STEPS:
            self._go(1)
            return
        step = STEPS[name]
        if step.kind == "server":
            self._connect()
            return
        if step.kind == "apartments":
            self._answer(name) if self.store.count("apartments") else self.fail("Add an apartment, or press Skip.")
            return
        typed = self.value.get()
        if step.kind in ("secret", "portal") and not typed.strip() and self.kept:
            self._answer(name)
            return
        if step.kind in ("choice", "printer") and not typed:
            self.fail("Choose one first.")
            return
        try:
            value = step.check(typed)
        except ValueError as e:
            self.fail(str(e))
            return
        if step.kind == "portal":
            database = self.cfg.get("cloud.mongodb_db") or "workingfund"

            def connected(_res):
                self.cfg.set("cloud.use_mongodb", True)
                self._store(name, value)
            self._run(lambda ctx: S.check_portal(value, database), "Connecting to the portal...", connected)
            return
        self._store(name, value)

    def _store(self, name: str, value: Any) -> None:
        """Save one answer and move on."""
        try:
            if name == "storage":
                self.server_wanted = value == "server"
            elif name == "another":
                if value == "yes":
                    self.show("server")
                    return
            elif name == "start":
                wf.set_fund_start(self.store, self.cfg, wf.current_period(self.cfg), value)
            elif name == "wave":
                row = {"name": "Wave", "phone": self.cfg.get("wave.phone") or "", "opening_balance": value,
                       "opening_date": dt.date.today(), "active": True}
                self.store.upsert("wave_accounts", row)
            else:
                if name == "glbu":
                    S.change_glbu(self.store, str(self.cfg.get("finance.ledger_prefix") or ""), value)
                self.cfg.set(STEPS[name].key, value)
        except Exception as e:  # noqa: BLE001 - say so here; the log is hidden during setup
            self.fail(f"Not saved: {e}")
            return
        self._answer(name)

    def _answer(self, name: str) -> None:
        if name in self.skipped:
            self.skipped.remove(name)
        self.cfg.set("setup.skipped", self.skipped)
        self.cfg.set("setup.answered", [n for n in self._answered() if n != name] + [name])
        if self._save():
            self._go(1)

    def skip(self) -> None:
        if self.busy:
            return
        name = self.current
        have = self.cfg.get(STEPS[name].key) if STEPS[name].key else (
            name == "apartments" and self.store.count("apartments"))
        if name == "server":
            self.server_wanted = False
        elif not have and name not in self.skipped:
            self.skipped.append(name)
        self.cfg.set("setup.skipped", self.skipped)
        self._save()
        self._go(1)

    def _connect(self, use_existing: bool = False) -> None:
        spec = dict(self.spec)
        secrets = {}
        for key, (label, ftype, var) in self.fields.items():
            text = var.get().strip()
            if not text and key != "password":
                self.fail(f"{label} is missing.")
                return
            if ftype == "int" and not text.isdigit():
                self.fail(f"{label} is a number.")
                return
            if ftype == "secret":
                secrets[key] = text
            else:
                spec[key] = int(text) if ftype == "int" else text
        for key, text in secrets.items():
            self.cfg.set_secret(f"storage.{spec['id']}.{key}", text)

        def forget():
            for key in SECRET_FIELDS:
                if key in secrets:
                    self.cfg.set_secret(f"storage.{spec['id']}.{key}", "")

        def failed(e):
            if isinstance(e, S.ServerHasRecords):
                if messagebox.askyesno("Server", "This server already has records.\n\nCopy them to this computer and "
                                       "keep both the same from now on?", parent=self):
                    self._connect(use_existing=True)
                    return
                forget()
                self.say("Not connected. Nothing on the server changed.")
                return
            forget()
            self.fail(f"Not connected. {e}")

        def connected(_n):
            self.server_added = True
            self.had_wave = self.store.count("wave_accounts") > 0
            self._answer("server")
        self._run(lambda ctx: S.connect_server(ctx, self.store, self.cfg, spec, use_existing),
                  "Connecting and copying the records. This can take a few minutes...", connected, failed)

    # ------------------------------------------------------------------ plumbing
    def _run(self, fn, message: str, done, failed=None) -> None:
        """Work off the window's thread, with the page locked meanwhile."""
        self.busy = True
        buttons = (self.back_btn, self.next_btn, self.skip_btn, self.close_btn)
        for b in buttons:
            b.configure(state="disabled")
        self.say(message)

        def after(then, arg):
            self.busy = False
            for b in buttons:
                b.configure(state="normal")
            self.say("")
            then(arg)
        self.app.runner.run(fn, name="Setup", on_success=lambda r: after(done, r),
                            on_error=lambda e: after(failed or (lambda x: self.fail(str(x))), e))

    def say(self, text: str) -> None:
        self.error.configure(text=text, foreground=theme.color("fg"))

    def fail(self, text: str) -> None:
        self.error.configure(text=text, foreground=theme.color("bad"))

    def _save(self) -> bool:
        try:
            self.cfg.save()
            return True
        except OSError as e:
            if self.error is not None:
                self.fail(f"Not saved: {e}")
            return False

    def _enter(self, event) -> None:
        """Enter presses Next, or the button that has the keyboard."""
        if isinstance(event.widget, str) or not self.winfo_exists() or not self.winfo_ismapped() or event.widget.winfo_toplevel() is not self.app:
            return
        if isinstance(event.widget, ttk.Button):
            event.widget.invoke()
        elif STEPS.get(self.current) and STEPS[self.current].kind == "apartments":
            return                                  # Enter belongs to the table there
        else:
            self.next_btn.invoke()

    def finish(self) -> None:
        if self.current == "done" or not self.first_time:
            self.cfg.set("setup.done", True)
            self._save()
        self.on_done()
