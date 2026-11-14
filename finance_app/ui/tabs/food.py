"""Food Orders: headcounts and the French vendor message for conferences."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ...tasks import food as F
from ..base import BaseTab
from ..widgets import DataTable, ScrollFrame, StatusLabel, section


class Tab(BaseTab):
    title = "Food"

    def build(self) -> None:
        self.header()
        self.event = tk.StringVar(value=F.ZONE_CONFERENCES)
        self.pickup = tk.StringVar(value=F.DEFAULT_PICKUP)

        top = section(self, "Event")
        top.pack(fill="x")
        row = ttk.Frame(top)
        row.pack(fill="x")
        box = ttk.Combobox(row, textvariable=self.event, values=F.EVENTS, state="readonly", width=24)
        box.pack(side="left")
        box.bind("<<ComboboxSelected>>", lambda _e: self.reset_rows())
        self.fetch_btn = ttk.Button(row, text="Count", style="Accent.TButton", command=self.fetch)
        self.fetch_btn.pack(side="left", padx=(16, 0))
        ttk.Label(row, text="Pickup").pack(side="left", padx=(20, 4))
        ttk.Entry(row, textvariable=self.pickup, width=8).pack(side="left")
        ttk.Button(row, text="Generate", command=self.generate).pack(side="left", padx=10)
        self.status = StatusLabel(top)
        self.status.pack(anchor="w")

        tbl = section(self, "Headcounts")
        tbl.pack(fill="x", pady=(10, 0))
        self.table = DataTable(tbl, [("name", "Location", 240), ("date", "Date", 120),
                                     ("total", "People", 100, "e")],
                               height=4, editable=("name", "date", "total"), on_edit=self._edited)
        self.table.pack(fill="x")
        r = ttk.Frame(tbl)
        r.pack(fill="x", pady=(6, 0))
        ttk.Button(r, text="Add", command=self.add_row).pack(side="left")
        ttk.Button(r, text="Remove", command=self.table.delete_selected).pack(side="left", padx=8)
        ttk.Button(r, text="Reset", command=self.reset_rows).pack(side="left")

        lower = ttk.Frame(self)
        lower.pack(fill="both", expand=True, pady=(10, 0))
        lower.columnconfigure(0, weight=3)
        lower.columnconfigure(1, weight=1)
        lower.rowconfigure(0, weight=1)

        msg_box = section(lower, "Messages")
        msg_box.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.msgs = ScrollFrame(msg_box)
        self.msgs.pack(fill="both", expand=True)

        notes = section(lower, "Items")
        notes.grid(row=0, column=1, sticky="nsew")
        self.notes = tk.Text(notes, height=10, width=34, state="disabled", wrap="word", font=("Segoe UI", 9))
        self.notes.pack(fill="both", expand=True)
        ttk.Button(notes, text="Copy", command=self.copy_notes).pack(anchor="w", pady=(6, 0))

        self.reset_rows()

    # ------------------------------------------------------------------ rows
    def _edited(self, iid: str, key: str, text: str):
        text = text.strip()
        if key == "total" and text:
            try:
                return F.parse_headcount(text)
            except ValueError as e:
                self.error(str(e))
                return self.table.row_data(iid).get("total", "")
        return text

    def reset_rows(self) -> None:
        self.table.set_rows(F.default_rows(self.event.get(), self._locations()))
        for w in self.msgs.inner.winfo_children():
            w.destroy()
        self._show_notes()
        self.status.show("")

    def _locations(self) -> list:
        try:
            zones = self.store.list("zones")
        except Exception:  # noqa: BLE001 - the built-in groups still work
            zones = []
        return F.conference_locations(self.cfg.get("mission.conferences"), zones)

    def add_row(self) -> None:
        self.table.add_row({"name": "Event", "date": "", "total": ""})

    def _show_notes(self) -> None:
        event = self.event.get()
        items = list(F.CHECKLISTS.get(event, []))
        text = "\n".join(items)
        if event == F.ZONE_CONFERENCES:
            text += "\n\nTransfer\n" + "\n".join(F.TRANSFER_CHECKLIST)
        self.notes.configure(state="normal")
        self.notes.delete("1.0", "end")
        self.notes.insert("1.0", text)
        self.notes.configure(state="disabled")

    def copy_notes(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.notes.get("1.0", "end").strip())
        self.status.show("Copied.", "ok")

    # ------------------------------------------------------------------ headcounts
    def fetch(self) -> None:
        event = self.event.get()
        if event == F.OTHER:
            self.warn("No automatic count for this event.")
            return
        store, cfg = self.store, self.cfg

        def task(ctx):
            ctx.log(f"Counting people for {event} from the missionary list...")
            return F.fetch_headcounts(store, event, cfg)

        def done(counts: dict[str, int]):
            for iid in self.table.tree.get_children():
                name = self.table.row_data(iid)["name"]
                if name in counts:
                    self.table.update_row(iid, total=counts[name])
            self.status.show("Counted.", "ok")
            self.generate()

        self.run(task, name="Count", buttons=[self.fetch_btn], on_success=done)

    # ------------------------------------------------------------------ messages
    def generate(self) -> None:
        pickup = self.pickup.get().strip() or F.DEFAULT_PICKUP
        for w in self.msgs.inner.winfo_children():
            w.destroy()
        problems = []
        made = 0
        for row in self.table.all_rows():
            name, date, total = row["name"], str(row["date"]).strip(), row["total"]
            try:
                n = F.parse_headcount(total)
            except ValueError:
                problems.append(f"{name}: people required")
                continue
            if not date:
                problems.append(f"{name}: date required")
                continue
            self._message_box(name, F.vendor_message(n, date, pickup), n)
            made += 1
        if problems:
            self.status.show("Not generated: " + "; ".join(problems), "warn")
        elif made:
            self.status.show(f"{made} message(s).", "ok")

    def _message_box(self, name: str, message: str, total: int) -> None:
        box = ttk.LabelFrame(self.msgs.inner, text=f"{name}  {total}", padding=8)
        box.pack(fill="x", pady=(0, 8), padx=2)
        text = tk.Text(box, height=7, wrap="word", font=("Segoe UI", 10))
        text.insert("1.0", message)
        text.pack(fill="x")
        ttk.Button(box, text="Copy", command=lambda t=text: self._copy_text(t)).pack(anchor="e", pady=(6, 0))

    def _copy_text(self, text: tk.Text) -> None:
        self.clipboard_clear()
        self.clipboard_append(text.get("1.0", "end").strip())
        self.status.show("Copied.", "ok")
