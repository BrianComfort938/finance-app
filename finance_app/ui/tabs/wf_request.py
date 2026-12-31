"""Working fund payment request (cash / Wave / Orange): record + paper copy."""
from __future__ import annotations

import datetime as dt
import tkinter as tk
from tkinter import ttk

from ...core.office import fmt_amount
from ...tasks import working_fund as wf
from ..base import BaseTab
from ..widgets import DateEntry, LineItemsEditor, StatusLabel, section

KINDS = ["Elder", "Sister", "Brother", "Other"]
METHOD_LABELS = list(wf.METHODS.values())


class Tab(BaseTab):
    title = "Request"

    def build(self) -> None:
        self.header()

        top = section(self, "Request")
        top.pack(fill="x")
        top.columnconfigure(3, weight=1)
        ttk.Label(top, text="Beneficiary").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=3)
        self.kind = tk.StringVar(value="Elder")
        ttk.Combobox(top, textvariable=self.kind, values=KINDS, state="readonly", width=9).grid(row=0, column=1, sticky="w")
        self.name = tk.StringVar()
        self.name_entry = ttk.Entry(top, textvariable=self.name, width=34)
        self.name_entry.grid(row=0, column=2, columnspan=2, sticky="w", padx=(8, 0))

        ttk.Label(top, text="Date").grid(row=1, column=0, sticky="w", pady=3)
        self.date = DateEntry(top)
        self.date.grid(row=1, column=1, columnspan=2, sticky="w")
        ttk.Label(top, text="Method").grid(row=1, column=3, sticky="e", padx=(0, 8))
        self.method = tk.StringVar(value=METHOD_LABELS[0])
        mbox = ttk.Combobox(top, textvariable=self.method, values=METHOD_LABELS, state="readonly", width=10)
        mbox.grid(row=1, column=4, sticky="w")
        mbox.bind("<<ComboboxSelected>>", lambda e: self._method_changed())
        ttk.Label(top, text="Wave account").grid(row=2, column=3, sticky="e", padx=(0, 8), pady=3)
        self.wave = tk.StringVar()
        self.wave_box = ttk.Combobox(top, textvariable=self.wave, width=22,
                                     postcommand=lambda: self.wave_box.configure(values=wf.wave_account_names(self.store)))
        self.wave_box.grid(row=2, column=4, sticky="w")
        self.period_var = tk.StringVar()
        ttk.Label(top, text="Period").grid(row=2, column=0, sticky="w", pady=3)
        ttk.Label(top, textvariable=self.period_var).grid(row=2, column=1, sticky="w")

        pre = ttk.Frame(self)
        pre.pack(fill="x", pady=(10, 0))
        ttk.Label(pre, text="Presets").pack(side="left", padx=(0, 8))
        for label, bene, code, desc in wf.PRESETS:
            ttk.Button(pre, text=label, command=lambda b=bene, c=code, d=desc: self.apply_preset(b, c, d)).pack(
                side="left", padx=(0, 6))

        lines = section(self, "Lines")
        lines.pack(fill="both", expand=True, pady=(10, 0))
        self.lines = LineItemsEditor(lines, uppercase=False, height=6)
        self.lines.pack(fill="both", expand=True)

        act = ttk.Frame(self)
        act.pack(fill="x", pady=(10, 0))
        self.do_print = tk.BooleanVar(value=True)
        self.do_save = tk.BooleanVar(value=True)
        ttk.Checkbutton(act, text="Print", variable=self.do_print, command=lambda: self._paper_changed("print")).pack(
            side="left")
        ttk.Checkbutton(act, text="Save", variable=self.do_save).pack(side="left", padx=14)
        self.no_receipt = tk.BooleanVar(value=False)
        ttk.Checkbutton(act, text="No receipt", variable=self.no_receipt,
                        command=lambda: self._paper_changed("none")).pack(side="left")
        self.submit_btn = ttk.Button(act, text="Submit", style="Accent.TButton", command=self.submit)
        self.submit_btn.pack(side="left", padx=(10, 0))
        ttk.Button(act, text="Clear", command=self.reset).pack(side="left", padx=8)
        self.status = StatusLabel(act)
        self.status.pack(side="left", padx=12)
        self._method_changed()
        self.on_show()

    # -- helpers ---------------------------------------------------------------------------------
    def on_show(self) -> None:
        self.period_var.set(wf.current_period(self.cfg) or "-")

    def method_code(self) -> str:
        return wf.method_key(self.method.get())

    def _method_changed(self) -> None:
        is_wave = self.method_code() == "wave"
        self.wave_box.configure(state="normal" if is_wave else "disabled")
        if is_wave and not self.wave.get():
            names = wf.wave_account_names(self.store)
            if len(names) == 1:
                self.wave.set(names[0])

    def _paper_changed(self, ticked: str) -> None:
        """Print and No receipt exclude each other."""
        if ticked == "none" and self.no_receipt.get():
            self.do_print.set(False)
        elif ticked == "none" or self.do_print.get():
            self.no_receipt.set(False)
            self.do_print.set(True)

    def apply_preset(self, beneficiary: str, code: str, description: str) -> None:
        if beneficiary:
            self.kind.set("Other")
            self.name.set(beneficiary)
        self.lines.acct.set_code(code)
        self.lines.desc.set(description)
        self.lines.e_amt.focus_set()
        if not beneficiary:
            self.name_entry.focus_set()

    def reset(self) -> None:
        self.name.set("")
        self.kind.set("Elder")
        self.lines.clear()
        self.lines.desc.set("")
        self.lines.amount.set("")
        self.do_save.set(True)
        if self.no_receipt.get():
            self.no_receipt.set(False)
            self.do_print.set(True)
        self.date.today()
        self.status.show("")
        self.name_entry.focus_set()

    # -- submit ------------------------------------------------------------------------------------
    def _build_request(self) -> wf.PaymentRequest:
        # a half-typed line in the entry boxes is added automatically so it is not silently dropped
        if (self.lines.desc.get().strip() or self.lines.amount.get().strip()) and not self.lines.add_from_inputs():
            raise ValueError("Finish or clear the open line.")
        when = self.date.get_date()
        req = wf.PaymentRequest(
            beneficiary=wf.beneficiary_name(self.kind.get(), self.name.get()), date=when,
            method=self.method_code(), wave_account=self.wave.get().strip(),
            lines=[wf.Line(i["description"], i["amount"], i["account"]) for i in self.lines.items()],
            period=wf.current_period(self.cfg),
        )
        wf.validate_request(req, for_paper=self.do_print.get())
        if req.method == "wave" and not req.wave_account and wf.wave_account_names(self.store):
            raise ValueError("Choose the Wave account.")
        return req

    def submit(self) -> None:
        try:
            req = self._build_request()
        except ValueError as e:
            self.error(str(e), "Request")
            return
        if not (self.do_print.get() or self.do_save.get()):
            self.error("Tick Print or Save.", "Request")
            return
        if req.date != dt.date.today() and not self.confirm(
                f"Date is {req.date:%d/%m/%Y}. Continue?", "Date"):
            return
        self.run(wf.submit_request, self.cfg, self.store, req, self.do_print.get(), self.do_save.get(),
                 no_receipt=self.no_receipt.get(), name="Request", buttons=[self.submit_btn], on_success=self._done)

    def _done(self, res: dict) -> None:
        total = res.get("period_total")
        if res.get("print_error"):
            # keep the form so the paper copy can be retried, but never record twice
            self.do_save.set(False)
            self.error("Print failed. Saved; Save is now off, so Submit only prints.", "Request")
            return
        self.reset()
        if total is not None:
            self.status.show(f"Period total {fmt_amount(total)}")
