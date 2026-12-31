"""Payment Processor tab: check, e-transfer and new-apartment payments."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ...core.office import fmt_amount, parse_amount
from ...tasks import payments as pay
from ..base import BaseTab
from .. import theme
from ..widgets import DateEntry, LineItemsEditor, ScrollFrame, entry, form_row, section


class Tab(BaseTab):
    title = "Processor"

    _last_requester = ""

    def build(self) -> None:
        self.header()
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        body.rowconfigure(0, weight=1)

        # ------------------------------------------------------------------ left: the form
        scroll = ScrollFrame(body)
        scroll.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        form = scroll.inner

        kind_box = section(form, "Type")
        kind_box.pack(fill="x", pady=(0, 8))
        self.kind = tk.StringVar(value=pay.CHECK)
        for value, label in pay.KIND_LABELS.items():
            ttk.Radiobutton(kind_box, text=label, value=value, variable=self.kind,
                            command=self._kind_changed).pack(side="left", padx=(0, 18))

        details = section(form, "Details")
        details.pack(fill="x", pady=(0, 8))
        details.columnconfigure(1, weight=1)
        self.beneficiary = tk.StringVar()
        self.requester = tk.StringVar(value=Tab._last_requester)
        self.lbl_beneficiary = ttk.Label(details, text="Beneficiary")
        self.lbl_beneficiary.grid(row=0, column=0, sticky="w", padx=(0, 8), pady=3)
        # pick a saved vendor or type any name
        self.beneficiary_box = ttk.Combobox(details, textvariable=self.beneficiary, width=44,
                                            postcommand=self._refresh_vendors)
        self.beneficiary_box.grid(row=0, column=1, sticky="ew", pady=3)
        self.date = DateEntry(details)
        form_row(details, 1, "Date", self.date, sticky="w")
        self.invoice_date = DateEntry(details, optional=True)
        form_row(details, 2, "Invoice date", self.invoice_date, sticky="w")
        form_row(details, 3, "Requester", entry(details, self.requester, width=44))

        # lines (check / e-transfer)
        self.lines_box = section(form, "Lines")
        self.lines = LineItemsEditor(self.lines_box, on_change=self._lines_changed, height=5)
        self.lines.pack(fill="both", expand=True)

        # apartment form
        self.apt_box = section(form, "Apartment")
        self.apt_box.columnconfigure(1, weight=1)
        self.apt_name = tk.StringVar()
        self.apt_rent = tk.StringVar()
        self.apt_months_rent = tk.StringVar()
        self.apt_months_deposit = tk.StringVar()
        self.apt_agency_on = tk.BooleanVar(value=True)
        self.apt_agency = tk.StringVar()
        form_row(self.apt_box, 0, "Name", entry(self.apt_box, self.apt_name, width=36))
        form_row(self.apt_box, 1, "Rent", entry(self.apt_box, self.apt_rent, width=16), sticky="w")
        form_row(self.apt_box, 2, "Rent months", entry(self.apt_box, self.apt_months_rent, width=6), sticky="w")
        form_row(self.apt_box, 3, "Deposit months", entry(self.apt_box, self.apt_months_deposit, width=6),
                 sticky="w")
        ttk.Checkbutton(self.apt_box, text="Agency fee check",
                        variable=self.apt_agency_on, command=self._apt_changed).grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))
        form_row(self.apt_box, 5, "Agency", entry(self.apt_box, self.apt_agency, width=36))
        self.apt_preview = ttk.Label(self.apt_box, text="", justify="left", wraplength=520)
        self.apt_preview.grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))
        for v in (self.apt_rent, self.apt_months_rent, self.apt_months_deposit, self.apt_agency, self.apt_name):
            v.trace_add("write", lambda *_: self._apt_changed())

        # steps
        self.steps_box = section(form, "Steps")
        self.steps_box.pack(fill="x", pady=(0, 8))
        self.s_prf = tk.BooleanVar(value=True)
        self.s_check = tk.BooleanVar(value=True)
        self.s_db = tk.BooleanVar(value=True)
        self.s_imos = tk.BooleanVar(value=False)
        self.cb_prf = ttk.Checkbutton(self.steps_box, text="Print PRF", variable=self.s_prf)
        method = ttk.Frame(self.steps_box)
        ttk.Label(method, text="Payment method").pack(side="left", padx=(20, 8))
        self.prf_method = tk.StringVar(value=pay.CHECK)
        for value, label in pay.PRF_METHODS.items():
            ttk.Radiobutton(method, text=label, value=value, variable=self.prf_method).pack(side="left", padx=(0, 12))
        self.cb_check = ttk.Checkbutton(self.steps_box, text="Print check", variable=self.s_check)
        self.cb_db = ttk.Checkbutton(self.steps_box, text="Record check", variable=self.s_db)
        self.cb_imos = ttk.Checkbutton(self.steps_box, text="Fill journal", variable=self.s_imos)
        for w in (self.cb_prf, method, self.cb_check, self.cb_db, self.cb_imos):
            w.pack(anchor="w", pady=1)

        actions = ttk.Frame(form)
        actions.pack(fill="x", pady=(4, 12))
        self.go_btn = ttk.Button(actions, text="Process", style="Accent.TButton", command=self.process)
        self.go_btn.pack(side="left")
        ttk.Button(actions, text="Preview", command=self.preview).pack(side="left", padx=8)
        ttk.Button(actions, text="Clear", command=self.clear_form).pack(side="left")

        # ------------------------------------------------------------------ right: browser + summary
        right = ttk.Frame(body)
        right.grid(row=0, column=1, sticky="nsew")
        right.rowconfigure(1, weight=1)
        right.columnconfigure(0, weight=1)

        browser = section(right, "IMOS")
        browser.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        row = ttk.Frame(browser)
        row.pack(fill="x")
        self.open_btn = ttk.Button(row, text="Sign in", command=self.open_browser)
        self.open_btn.pack(side="left")
        self.close_btn = ttk.Button(row, text="Close", command=self.close_browser)
        self.close_btn.pack(side="left", padx=8)

        summary = section(right, "Summary")
        summary.grid(row=1, column=0, sticky="nsew")
        summary.rowconfigure(0, weight=1)
        summary.columnconfigure(0, weight=1)
        self.summary = tk.Text(summary, height=14, wrap="word", state="disabled", font=("Consolas", 9),
                               relief="flat")
        theme.track(self.summary)
        sb = ttk.Scrollbar(summary, orient="vertical", command=self.summary.yview)
        self.summary.configure(yscrollcommand=sb.set)
        self.summary.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")

        self._kind_changed()
        self._browser_changed()

    # ------------------------------------------------------------------ form behaviour
    def _kind_changed(self) -> None:
        kind = self.kind.get()
        for box in (self.lines_box, self.apt_box):
            box.pack_forget()
        if kind == pay.APARTMENT:
            self.apt_box.pack(fill="x", pady=(0, 8), before=self.steps_box)
            self.lbl_beneficiary.configure(text="Landlord")
        else:
            self.lines_box.pack(fill="both", expand=True, pady=(0, 8), before=self.steps_box)
            self.lbl_beneficiary.configure(text="Beneficiary")
        etransfer = kind == pay.ETRANSFER
        self.prf_method.set(pay.ETRANSFER if etransfer else pay.CHECK)      # can still be changed
        for var, cb in ((self.s_check, self.cb_check), (self.s_db, self.cb_db)):
            if etransfer:
                var.set(False)
                cb.state(["disabled"])
            else:
                var.set(True)
                cb.state(["!disabled"])
        self.cb_imos.configure(text="Fill e-transfer" if etransfer else "Fill journal")
        self._apt_changed()

    def _lines_changed(self) -> None:
        pass

    def _apt_changed(self) -> None:
        if self.kind.get() != pay.APARTMENT:
            return
        try:
            pays = self._apartment_payments()
        except ValueError as e:
            self.apt_preview.configure(text=str(e) if self.apt_rent.get().strip() else "")
            return
        parts = []
        for i, p in enumerate(pays, 1):
            parts.append(f"Check {i}  {p.beneficiary or '?'}  " + "; ".join(
                f"{l.description} {fmt_amount(l.amount)}" for l in p.lines) + f"  Total {fmt_amount(p.total)}")
        self.apt_preview.configure(text="\n".join(parts))

    @staticmethod
    def _int(text: str, what: str) -> int:
        try:
            return int(text.strip())
        except ValueError:
            raise ValueError(f"{what} must be a whole number.") from None

    def _apartment_payments(self) -> list[pay.Payment]:
        if not self.apt_name.get().strip():
            raise ValueError("Name is required.")
        try:
            rent = parse_amount(self.apt_rent.get())
        except ValueError:
            raise ValueError("Rent must be a number.") from None
        months = self._int(self.apt_months_rent.get(), "Rent months")
        deposit = self._int(self.apt_months_deposit.get(), "Deposit months")
        return pay.build_apartment_payments(
            self.beneficiary.get(), self.apt_name.get(), rent, months, deposit,
            self.invoice_date.get_text(), self.requester.get().strip().upper(),
            agency=self.apt_agency.get(), include_agency=self.apt_agency_on.get())

    def _collect(self) -> pay.PaymentRequest:
        """Build the request from the form. Raises ValueError with a readable message."""
        kind = self.kind.get()
        steps = pay.Steps(print_prf=self.s_prf.get(),
                          print_check=self.s_check.get() and kind != pay.ETRANSFER,
                          log_db=self.s_db.get() and kind != pay.ETRANSFER,
                          imos=self.s_imos.get())
        try:
            date, invoice = self.date.get_text(), self.invoice_date.get_text()
        except ValueError as e:
            raise ValueError(str(e)) from None
        requester = self.requester.get().strip().upper()
        if kind == pay.APARTMENT:
            payments = self._apartment_payments()
        else:
            payments = [pay.Payment(self.beneficiary.get().strip().upper(),
                                    [pay.Line(i["description"], i["amount"], i["account"]) for i in self.lines.items()],
                                    invoice, requester)]
        for p in payments:
            p.method = self.prf_method.get()
            p.date = date
        return pay.PaymentRequest(kind, payments, steps)

    # ------------------------------------------------------------------ summary box
    def _show(self, parts: list[tuple[str, str]]) -> None:
        self.summary.configure(state="normal")
        self.summary.delete("1.0", "end")
        for text, tag in parts:
            self.summary.insert("end", text + "\n", tag or ())
        self.summary.configure(state="disabled")

    def _validate(self):
        """(request, errors, warnings) - request is None if the form could not even be read."""
        try:
            req = self._collect()
        except ValueError as e:
            return None, [str(e)], []
        errors, warns = pay.validate_request(req, self.cfg, self.app.playwright.alive)
        return req, errors, warns

    def preview(self) -> bool:
        req, errors, warns = self._validate()
        parts: list[tuple[str, str]] = []
        for e in errors:
            parts.append((e, ""))
        for w in warns:
            parts.append((w, ""))
        if req is not None:
            parts.append(("", ""))
            parts.append((pay.request_summary(req), ""))
        self._show(parts)
        return req is not None and not errors

    # ------------------------------------------------------------------ actions
    def process(self) -> None:
        if not self.preview():
            self.error("Fix the errors in Summary.", "Process")
            return
        req, _errors, warns = self._validate()
        text = pay.request_summary(req)
        if warns:
            text += "\n\n" + "\n".join(warns)
        if not self.confirm(text + "\n\nStart?", "Process"):
            return
        Tab._last_requester = self.requester.get().strip()
        self.run(pay.process_payments, self.cfg, self.app.playwright, req, store=self.store,
                 name=f"{pay.KIND_LABELS[req.kind]} payment",
                 buttons=[self.go_btn, self.open_btn, self.close_btn],
                 on_success=self._done, on_finish=self._browser_changed)

    def _done(self, results: list[dict]) -> None:
        clean = all(not r["failed"] and not r.get("skipped") for r in results)
        parts = [("Done." if clean else "Some steps failed.", ""), ("", ""), (pay.results_text(results), "")]
        self._show(parts)
        if clean:
            self.clear_form(keep_summary=True)

    def clear_form(self, keep_summary: bool = False) -> None:
        self.beneficiary.set("")
        self.lines.clear()
        for v in (self.apt_name, self.apt_rent, self.apt_months_rent, self.apt_months_deposit, self.apt_agency):
            v.set("")
        self.date.today()
        self.invoice_date.var.set("")
        if not keep_summary:
            self._show([])
        self._apt_changed()

    # ------------------------------------------------------------------ browser
    def open_browser(self) -> None:
        self.run(pay.open_browser, self.app.playwright, self.cfg, name="Sign in",
                 buttons=[self.open_btn, self.close_btn, self.go_btn],
                 on_success=lambda _r: self._opened(), on_finish=self._browser_changed)

    def _opened(self) -> None:
        self.s_imos.set(True)

    def close_browser(self) -> None:
        svc = self.app.playwright

        def task(ctx):
            svc.stop()
            ctx.log("Browser closed.")

        self.run(task, name="Close browser", buttons=[self.open_btn, self.close_btn],
                 on_success=lambda _r: self.s_imos.set(False), on_finish=self._browser_changed)

    def _browser_changed(self) -> None:
        alive = self.app.playwright.alive
        self.open_btn.configure(state="disabled" if alive else "normal")
        self.close_btn.configure(state="normal" if alive else "disabled")

    def _refresh_vendors(self) -> None:
        try:
            names = sorted({(v.get("name") or "").strip().upper() for v in self.store.list("vendors")} - {""})
        except Exception:  # noqa: BLE001 - the list is only a convenience
            names = []
        self.beneficiary_box.configure(values=names)

    def on_show(self) -> None:
        self._browser_changed()
