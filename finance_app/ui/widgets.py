"""Reusable widgets shared by all tabs."""
from __future__ import annotations

import datetime as dt
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable, Iterable, Sequence

from ..core import accounts
from ..core.office import parse_amount, parse_dmy, fmt_amount

CHECK_ON, CHECK_OFF = "☑", "☐"   # ballot box with / without check


# --------------------------------------------------------------------------- layout helpers
def section(parent, title: str, **kw) -> ttk.LabelFrame:
    f = ttk.LabelFrame(parent, text=title, padding=10, **kw)
    return f


def form_row(parent, row: int, label: str, widget: tk.Widget, *, col: int = 0, colspan: int = 1,
             sticky: str = "ew") -> tk.Widget:
    """Place ``label`` + ``widget`` on a grid row (label in column ``col``, widget in ``col+1``)."""
    ttk.Label(parent, text=label).grid(row=row, column=col, sticky="w", padx=(0, 8), pady=3)
    widget.grid(row=row, column=col + 1, columnspan=colspan, sticky=sticky, pady=3)
    return widget


def entry(parent, var: tk.Variable | None = None, width: int = 28, **kw) -> ttk.Entry:
    return ttk.Entry(parent, textvariable=var, width=width, **kw)


def button_row(parent, buttons: Sequence[tuple[str, Callable]], accent_first: bool = True, **grid_kw):
    """A horizontal row of buttons. Returns (frame, [buttons])."""
    f = ttk.Frame(parent)
    out = []
    for i, (text, cmd) in enumerate(buttons):
        b = ttk.Button(f, text=text, command=cmd, style="Accent.TButton" if (accent_first and i == 0) else "TButton")
        b.pack(side="left", padx=(0, 8))
        out.append(b)
    return f, out


class ScrollFrame(ttk.Frame):
    """A vertically scrollable container; put content in ``.inner``."""

    def __init__(self, parent, **kw):
        super().__init__(parent, **kw)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        sb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.canvas.configure(yscrollcommand=sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        for w in (self.canvas, self.inner):
            w.bind("<Enter>", self._bind_wheel)
            w.bind("<Leave>", self._unbind_wheel)

    def _bind_wheel(self, _e):
        self.canvas.bind_all("<MouseWheel>", self._on_wheel)

    def _unbind_wheel(self, _e):
        self.canvas.unbind_all("<MouseWheel>")

    def _on_wheel(self, e):
        self.canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")


class AutoScrollFrame(ttk.Frame):
    """Hosts a tab in ``.inner``. The tab fills the space when it fits and gets a vertical
    scrollbar (and mouse-wheel scrolling) when it is taller than the window."""

    _NO_WHEEL = (ttk.Treeview, tk.Text, tk.Listbox, ttk.Combobox)

    def __init__(self, parent, **kw):
        super().__init__(parent, **kw)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        self.vsb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self.vsb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self._vsb_shown = False
        self.canvas.bind("<Configure>", self._layout)
        self.inner.bind("<Configure>", self._layout)
        self.bind_all("<MouseWheel>", self._on_wheel, add="+")
        # Tk sends no event when the content's *requested* size grows (e.g. a tab built after the
        # first layout, or rows added later), so re-measure while visible.
        self._last_req = -1
        self._poll_id = None
        self.bind("<Map>", lambda e: self._poll() if e.widget is self else None, add="+")

    def _poll(self) -> None:
        try:
            if not self.winfo_exists() or not self.winfo_ismapped():
                self._poll_id = None
                return
            req = self.inner.winfo_reqheight()
            if req != self._last_req:
                self._layout()
            self._poll_id = self.after(300, self._poll)
        except tk.TclError:
            self._poll_id = None

    def _layout(self, _e=None):
        try:
            self._last_req = self.inner.winfo_reqheight()
        except tk.TclError:
            return
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        if cw < 2 or ch < 2:
            return
        need = self.inner.winfo_reqheight()
        h = max(ch, need)
        self.canvas.itemconfigure(self._win, width=cw, height=h)
        self.canvas.configure(scrollregion=(0, 0, cw, h))
        want = need > ch + 1
        if want != self._vsb_shown:
            self._vsb_shown = want
            if want:
                self.vsb.pack(side="right", fill="y")
            else:
                self.vsb.pack_forget()
                self.canvas.yview_moveto(0)

    def _on_wheel(self, e):
        if not self._vsb_shown or not self.winfo_viewable():
            return
        w = e.widget
        if not str(w).startswith(str(self)) or isinstance(w, self._NO_WHEEL):
            return
        self.canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")


# --------------------------------------------------------------------------- inputs
class DateEntry(ttk.Frame):
    """dd/mm/yyyy entry with a 'Today' button. ``optional``: starts empty, may stay empty, no button."""

    def __init__(self, parent, initial: dt.date | None = None, width: int = 12, optional: bool = False):
        super().__init__(parent)
        self.optional = optional
        start = initial or (None if optional else dt.date.today())
        self.var = tk.StringVar(value=start.strftime("%d/%m/%Y") if start else "")
        ttk.Entry(self, textvariable=self.var, width=width).pack(side="left")
        if not optional:
            ttk.Button(self, text="Today", command=self.today).pack(side="left", padx=(6, 0))

    def today(self):
        self.var.set(dt.date.today().strftime("%d/%m/%Y"))

    def get_date(self) -> dt.date:
        return parse_dmy(self.var.get())

    def get_text(self) -> str:
        if self.optional and not self.var.get().strip():
            return ""
        return self.get_date().strftime("%d/%m/%Y")

    def set_date(self, d: dt.date) -> None:
        self.var.set(d.strftime("%d/%m/%Y"))


class AccountCombo(ttk.Frame):
    """Account search: type a short code, account number or name, then pick from the list.

    Only accounts defined in Settings can be chosen - anything else is rejected and the previous
    choice comes back. The chosen account shows its code, number and name separately.
    ``.code`` / ``.set_code()`` / ``.get()`` / ``.set()`` and the ``<<ComboboxSelected>>`` event work
    like the old combobox.
    """

    MAX_ROWS = 10

    def __init__(self, parent, width: int = 48, **kw):
        super().__init__(parent)
        self._code = ""
        self.var = tk.StringVar()
        self.entry = ttk.Entry(self, textvariable=self.var, width=10)
        self.entry.pack(side="left")
        self.arrow = self.entry          # kept for callers that disable the picker
        self.number_lbl = ttk.Label(self, width=10)
        self.number_lbl.pack(side="left", padx=(10, 0))
        self.name_lbl = ttk.Label(self)
        self.name_lbl.pack(side="left", padx=(6, 0))
        self.popup: tk.Toplevel | None = None
        self.tree: ttk.Treeview | None = None
        e = self.entry
        e.bind("<KeyRelease>", self._on_key)
        e.bind("<Down>", lambda ev: self._move(1))
        e.bind("<Up>", lambda ev: self._move(-1))
        e.bind("<Return>", self._on_return)
        e.bind("<Escape>", self._on_escape)
        e.bind("<FocusOut>", lambda ev: self.after(180, self._commit_if_left))
        e.bind("<FocusIn>", lambda ev: e.select_range(0, "end"))
        e.bind("<ButtonRelease-1>", lambda ev: self._open(self.matches(
            "" if self.var.get() == self._code else self.var.get())) if self.popup is None else None)

    # -- public --------------------------------------------------------------------
    @property
    def code(self) -> str:
        return self._code

    def set_code(self, code: str) -> None:
        code = accounts.code_from_label(code) if code else ""
        if code and accounts.is_valid(code):
            self._choose(code, notify=False)
        else:
            self._clear()

    def set(self, value: str) -> None:
        self.set_code(value or "")

    def get(self) -> str:
        return accounts.get(self._code).label if self._code and accounts.is_valid(self._code) else ""

    def focus_set(self) -> None:
        self.entry.focus_set()

    # -- search --------------------------------------------------------------------
    @staticmethod
    def _norm(s: str) -> str:
        import unicodedata
        s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode()
        return s.lower().strip()

    def matches(self, query: str) -> list:
        q = self._norm(query)
        found = []
        for a in accounts.all_accounts():
            if not q:
                found.append((0, a.code, a))
                continue
            name = self._norm(a.name)
            number = f"{a.dept}-{a.acct}"
            if a.code == q or a.code == q.zfill(2):
                score = 0
            elif a.code.startswith(q):
                score = 1
            elif q in number or q.replace(" ", "-") in number or q == a.acct:
                score = 2
            elif name.startswith(q):
                score = 3
            elif any(w.startswith(q) for w in name.replace("(", " ").replace("-", " ").split()):
                score = 4
            elif q in name or q in self._norm(a.wf_name):
                score = 5
            else:
                continue
            found.append((score, a.code, a))
        return [a for _s, _c, a in sorted(found, key=lambda x: (x[0], x[1]))]

    # -- popup ---------------------------------------------------------------------
    def toggle(self) -> None:
        if self.popup is not None:
            self._close()
        else:
            self.entry.focus_set()
            self._open(self.matches(""))

    def _open(self, items: list) -> None:
        if self.popup is None:
            from . import theme as _theme
            self.popup = tk.Toplevel(self)
            self.popup.overrideredirect(True)
            self.popup.transient(self.winfo_toplevel())
            _theme.track(self.popup)
            self.tree = ttk.Treeview(self.popup, columns=("code", "number", "name"), show="headings",
                                     selectmode="browse", height=self.MAX_ROWS)
            for col, title, w in (("code", "Code", 60), ("number", "Number", 90), ("name", "Name", 300)):
                self.tree.heading(col, text=title)
                self.tree.column(col, width=w, stretch=(col == "name"))
            sb = ttk.Scrollbar(self.popup, orient="vertical", command=self.tree.yview)
            self.tree.configure(yscrollcommand=sb.set)
            self.tree.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")
            self.tree.bind("<ButtonRelease-1>", self._on_click)
        self.tree.delete(*self.tree.get_children())
        for a in items:
            self.tree.insert("", "end", iid=a.code, values=(a.code, a.numbers, a.name))
        kids = self.tree.get_children()
        if kids:
            self.tree.selection_set(kids[0])
            self.tree.see(kids[0])
        self.tree.configure(height=max(1, min(self.MAX_ROWS, len(kids))))
        self.update_idletasks()
        x, y = self.entry.winfo_rootx(), self.entry.winfo_rooty() + self.entry.winfo_height()
        self.popup.geometry(f"+{x}+{y}")
        self.popup.deiconify()
        self.popup.lift()

    def _close(self) -> None:
        if self.popup is not None:
            self.popup.destroy()
            self.popup = None
            self.tree = None

    def _move(self, step: int):
        if self.popup is None:
            self._open(self.matches(self.var.get() if self.var.get() != self._code else ""))
            return "break"
        kids = self.tree.get_children()
        if not kids:
            return "break"
        cur = self.tree.selection()
        i = kids.index(cur[0]) if cur else -1
        i = max(0, min(len(kids) - 1, i + step))
        self.tree.selection_set(kids[i])
        self.tree.see(kids[i])
        return "break"

    def _on_key(self, ev) -> None:
        if ev.keysym in ("Up", "Down", "Return", "Escape", "Tab", "Shift_L", "Shift_R", "Control_L",
                         "Control_R", "Alt_L", "Alt_R"):
            return
        self._open(self.matches(self.var.get()))

    def _on_click(self, _ev) -> None:
        sel = self.tree.selection() if self.tree is not None else ()
        if sel:
            self._choose(sel[0])
            self.entry.focus_set()

    def _on_return(self, _ev):
        if self.popup is not None and self.tree is not None and self.tree.selection():
            self._choose(self.tree.selection()[0])
        else:
            self._commit()
        return "break"

    def _on_escape(self, _ev):
        if self.popup is not None:
            self._close()
            self.var.set(self._code)
            return "break"
        return None

    # -- choosing ------------------------------------------------------------------
    def _commit_if_left(self) -> None:
        try:
            focus = self.focus_get()
        except (tk.TclError, KeyError):
            focus = None
        if focus is self.entry:
            return
        if self.popup is not None and focus is not None and str(focus).startswith(str(self.popup)):
            return
        self._commit()

    def _commit(self) -> None:
        text = self.var.get().strip()
        if not text:
            self._clear(notify=bool(self._code))
            return
        if text == self._code:
            self._close()
            return
        found = self.matches(text)
        if accounts.is_valid(text):
            self._choose(accounts.code_from_label(text))
        elif len(found) == 1:
            self._choose(found[0].code)
        else:
            self._close()
            self.var.set(self._code)      # not an account from Settings: keep the previous choice

    def _choose(self, code: str, notify: bool = True) -> None:
        a = accounts.get(code)
        self._code = a.code
        self.var.set(a.code)
        self.number_lbl.configure(text=a.numbers)
        self.name_lbl.configure(text=a.name)
        self._close()
        if notify:
            self.event_generate("<<ComboboxSelected>>")

    def _clear(self, notify: bool = False) -> None:
        self._code = ""
        self.var.set("")
        self.number_lbl.configure(text="")
        self.name_lbl.configure(text="")
        self._close()
        if notify:
            self.event_generate("<<ComboboxSelected>>")


class HoverZoom:
    """While the pointer is on a thumbnail, show a large copy of the image over the window
    (on the half of the window away from the thumbnail). No extra window opens."""

    def __init__(self, root: tk.Misc):
        self.root = root.winfo_toplevel()
        self.label: tk.Label | None = None
        self._photo = None

    def attach(self, widget: tk.Widget, data) -> None:
        """``data``: image bytes, a PIL image, or a function returning either."""
        widget.bind("<Enter>", lambda e: self.show(widget, data), add="+")
        widget.bind("<Leave>", lambda e: self.hide(), add="+")
        widget.bind("<Destroy>", lambda e: self.hide(), add="+")

    def show(self, widget: tk.Widget, data) -> None:
        import io
        from PIL import Image, ImageTk
        try:
            src = data() if callable(data) else data
            img = src if isinstance(src, Image.Image) else Image.open(io.BytesIO(src))
            img = img.copy()
            img.load()
        except Exception:  # noqa: BLE001 - not an image
            return
        root = self.root
        rw, rh = root.winfo_width(), root.winfo_height()
        img.thumbnail((int(rw * 0.55), int(rh * 0.85)))
        self._photo = ImageTk.PhotoImage(img)
        if self.label is None or not self.label.winfo_exists():
            from . import theme as _theme
            self.label = tk.Label(root, borderwidth=1, relief="solid", background=_theme.color("surface"))
        self.label.configure(image=self._photo)
        wx = widget.winfo_rootx() - root.winfo_rootx()
        x = 12 if wx > rw / 2 else rw - img.width - 14
        y = max(8, min(rh - img.height - 8, 56))
        self.label.place(x=x, y=y)
        self.label.lift()

    def hide(self) -> None:
        if self.label is not None:
            try:
                self.label.place_forget()
            except tk.TclError:
                pass


class MapPanel(ttk.Frame):
    """OpenStreetMap view with markers, shown inline (tkintermapview). Falls back to a message."""

    def __init__(self, parent, height: int = 220, **kw):
        super().__init__(parent, **kw)
        self.map = None
        self._markers: list = []
        self.empty = ttk.Label(self, text="No location")
        try:
            import tkintermapview
            self.map = tkintermapview.TkinterMapView(self, height=height, corner_radius=0)
            self.map.set_tile_server("https://a.tile.openstreetmap.org/{z}/{x}/{y}.png", max_zoom=19)
            try:
                self.map.user_agent = "FinanceApp"
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001 - package missing / no network
            self.map = None
        self.show_points([])

    def show_points(self, points: list[dict], zoom: int = 15) -> None:
        """points: [{'lat', 'lon', 'label'}]. Empty -> 'No location'."""
        pts = [p for p in points if isinstance(p.get("lat"), (int, float)) and isinstance(p.get("lon"), (int, float))]
        if self.map is not None:
            for m in self._markers:
                try:
                    m.delete()
                except Exception:  # noqa: BLE001
                    pass
            self._markers = []
        if not pts or self.map is None:
            if self.map is not None:
                self.map.pack_forget()
            self.empty.pack(anchor="w")
            return
        self.empty.pack_forget()
        self.map.pack(fill="both", expand=True)
        for p in pts:
            self._markers.append(self.map.set_marker(p["lat"], p["lon"], text=str(p.get("label") or "")[:30]))
        if len(pts) == 1:
            self.map.set_position(pts[0]["lat"], pts[0]["lon"])
            self.map.set_zoom(zoom)
        else:
            lats, lons = [p["lat"] for p in pts], [p["lon"] for p in pts]
            pad = 0.002
            self.map.fit_bounding_box((max(lats) + pad, min(lons) - pad), (min(lats) - pad, max(lons) + pad))


# --------------------------------------------------------------------------- tables
class DataTable(ttk.Frame):
    """Treeview with scrollbars, sorting, optional check column and in-place editing.

    columns: [(key, heading, width, anchor)]   anchor: 'w' | 'e' | 'center'
    Rows are dicts keyed by column key. Each row keeps its original dict in ``row_data(iid)``.
    """

    def __init__(self, parent, columns: Sequence[tuple], *, checkable: bool = False, height: int = 10,
                 editable: Iterable[str] = (), on_edit: Callable[[str, str, str], str | None] | None = None,
                 on_select: Callable[[], None] | None = None, on_double_click: Callable[[str], None] | None = None,
                 selectmode: str = "extended", on_check_change: Callable[[], None] | None = None,
                 money_cols: Iterable[str] = (), choices: dict | None = None,
                 account_cols: Iterable[str] = ()):
        super().__init__(parent)
        self.choices = dict(choices or {})   # key -> list of values, or a function returning one
        self.account_cols = set(account_cols)  # account-code columns: Number and Name shown beside them
        cols_in = []
        for c in columns:
            c = c if len(c) == 4 else (*c, "w")
            cols_in.append(c)
            if c[0] in self.account_cols:
                cols_in += [(f"{c[0]}__number", "Number", 80, "w"), (f"{c[0]}__name", "Name", 200, "w")]
        columns = cols_in
        self.columns = [c if len(c) == 4 else (*c, "w") for c in columns]
        self.keys = [c[0] for c in self.columns]
        self.checkable = checkable
        self.editable = set(editable)
        self.on_edit = on_edit
        self.on_double_click = on_double_click
        self.on_check_change = on_check_change
        self.money_cols = set(money_cols)
        self._data: dict[str, dict] = {}
        self._checked: set[str] = set()
        self._sort_state: dict[str, bool] = {}

        cols = (["_chk"] if checkable else []) + self.keys
        self.tree = ttk.Treeview(self, columns=cols, show="headings", height=height, selectmode=selectmode)
        if checkable:
            self.tree.heading("_chk", text=CHECK_ON, command=self.toggle_all)
            self.tree.column("_chk", width=34, anchor="center", stretch=False)
        for key, heading, width, anchor in self.columns:
            self.tree.heading(key, text=heading, command=lambda k=key: self.sort_by(k))
            self.tree.column(key, width=width, anchor=anchor, stretch=True)
        vs = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        hs = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vs.set, xscrollcommand=hs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        hs.grid(row=1, column=0, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.apply_theme()
        from . import theme as _theme
        _theme.track(self)
        self.tree.bind("<Button-1>", self._on_click, add="+")
        self.tree.bind("<Double-1>", self._on_double, add="+")
        if on_select:
            self.tree.bind("<<TreeviewSelect>>", lambda e: on_select(), add="+")

    def apply_theme(self, p: dict | None = None) -> None:
        from . import theme as _theme
        p = p or _theme.palette()
        self.tree.tag_configure("odd", background=p["row_alt"])
        self.tree.tag_configure("bad", foreground=p["bad"])
        self.tree.tag_configure("good", foreground=p["good"])
        self.tree.tag_configure("warn", foreground=p["warn"])
        self.tree.tag_configure("muted", foreground=p["muted"])

    # -- data ----------------------------------------------------------------
    def _display(self, key: str, value: Any) -> str:
        if value is None:
            return ""
        if key in self.money_cols:
            try:
                return fmt_amount(value)
            except (TypeError, ValueError):
                return str(value)
        return str(value)

    def _values(self, row: dict, checked: bool) -> list[str]:
        if self.account_cols:
            row = dict(row)
            for key in self.account_cols:
                code = row.get(key)
                a = accounts.ACCOUNTS.get(str(code)) if code not in (None, "") else None
                row.setdefault(f"{key}__number", a.numbers if a else "")
                row.setdefault(f"{key}__name", a.name if a else "")
        vals = [self._display(k, row.get(k)) for k in self.keys]
        return ([CHECK_ON if checked else CHECK_OFF] + vals) if self.checkable else vals

    def set_rows(self, rows: Iterable[dict], checked: bool = True) -> None:
        self.clear()
        for r in rows:
            self.add_row(r, checked=checked)

    def add_row(self, row: dict, checked: bool = True, tags: tuple = ()) -> str:
        n = len(self._data)
        iid = self.tree.insert("", "end", values=self._values(row, checked),
                               tags=(("odd",) if n % 2 else ()) + tuple(tags))
        self._data[iid] = row
        if self.checkable and checked:
            self._checked.add(iid)
        return iid

    def clear(self) -> None:
        self.tree.delete(*self.tree.get_children())
        self._data.clear()
        self._checked.clear()

    def row_data(self, iid: str) -> dict:
        return self._data[iid]

    def update_row(self, iid: str, **changes) -> None:
        self._data[iid].update(changes)
        self.tree.item(iid, values=self._values(self._data[iid], iid in self._checked))

    def tag_row(self, iid: str, *tags: str) -> None:
        self.tree.item(iid, tags=tags)

    def all_rows(self) -> list[dict]:
        return [self._data[i] for i in self.tree.get_children()]

    def selected_iids(self) -> list[str]:
        return list(self.tree.selection())

    def selected_rows(self) -> list[dict]:
        return [self._data[i] for i in self.tree.selection() if i in self._data]

    def delete_selected(self) -> None:
        for iid in self.tree.selection():
            self._data.pop(iid, None)
            self._checked.discard(iid)
            self.tree.delete(iid)

    def __len__(self) -> int:
        return len(self._data)

    # -- checkboxes ------------------------------------------------------------
    def checked_rows(self) -> list[dict]:
        return [self._data[i] for i in self.tree.get_children() if i in self._checked]

    def checked_iids(self) -> list[str]:
        return [i for i in self.tree.get_children() if i in self._checked]

    def set_checked(self, iid: str, state: bool) -> None:
        (self._checked.add if state else self._checked.discard)(iid)
        self.tree.set(iid, "_chk", CHECK_ON if state else CHECK_OFF)

    def toggle_all(self) -> None:
        iids = self.tree.get_children()
        state = not all(i in self._checked for i in iids)
        for i in iids:
            self.set_checked(i, state)
        if self.on_check_change:
            self.on_check_change()

    def _on_click(self, e):
        if not self.checkable:
            return
        if self.tree.identify_region(e.x, e.y) != "cell":
            return
        if self.tree.identify_column(e.x) != "#1":
            return
        iid = self.tree.identify_row(e.y)
        if iid:
            self.set_checked(iid, iid not in self._checked)
            if self.on_check_change:
                self.on_check_change()
            return "break"

    # -- sorting -----------------------------------------------------------------
    def sort_by(self, key: str) -> None:
        asc = not self._sort_state.get(key, False)
        self._sort_state = {key: asc}

        def k(iid):
            v = self._data[iid].get(key)
            try:
                return (0, float(str(v).replace(",", "").replace(" ", "")))
            except (TypeError, ValueError):
                return (1, str(v).lower())

        order = sorted(self.tree.get_children(), key=k, reverse=not asc)
        for i, iid in enumerate(order):
            self.tree.move(iid, "", i)

    # -- inline editing ------------------------------------------------------------
    def _on_double(self, e):
        iid = self.tree.identify_row(e.y)
        col = self.tree.identify_column(e.x)
        if not iid or self.tree.identify_region(e.x, e.y) != "cell":
            return
        idx = int(col.replace("#", "")) - 1
        names = (["_chk"] if self.checkable else []) + self.keys
        if idx < 0 or idx >= len(names):
            return
        key = names[idx]
        if key in self.editable:
            self._edit_cell(iid, col, key)
        elif self.on_double_click:
            self.on_double_click(iid)

    def edit_cell(self, iid: str, key: str) -> None:
        """Open the in-place editor on a cell (also used by keyboard shortcuts)."""
        names = (["_chk"] if self.checkable else []) + self.keys
        self.tree.see(iid)
        self._edit_cell(iid, f"#{names.index(key) + 1}", key)

    def _edit_cell(self, iid: str, col: str, key: str) -> None:
        box = self.tree.bbox(iid, col)
        if not box:
            return
        x, y, w, h = box
        cur = self._data[iid].get(key)
        if isinstance(cur, bool):
            cur = "yes" if cur else "no"
        var = tk.StringVar(value="" if cur is None else str(cur))
        opts = self.choices.get(key)
        if callable(opts):
            opts = opts()
        if opts is not None:
            ent = ttk.Combobox(self.tree, textvariable=var, values=list(opts))
        else:
            ent = ttk.Entry(self.tree, textvariable=var)
        ent.place(x=x, y=y, width=max(w, 120 if opts is not None else w), height=h)
        ent.focus_set()
        try:
            ent.select_range(0, "end")
        except tk.TclError:
            pass
        state = {"done": False}

        def commit(_e=None):
            if state["done"]:
                return
            state["done"] = True
            new = var.get()
            try:
                if self.on_edit:
                    res = self.on_edit(iid, key, new)   # may return a normalised value or raise ValueError
                    new = new if res is None else res
            except (ValueError, KeyError) as e:
                ent.destroy()
                from tkinter import messagebox
                messagebox.showerror("Not saved", str(e), parent=self)
                return
            ent.destroy()
            if iid in self._data:
                self.update_row(iid, **{key: new})
            if self.on_check_change:
                self.on_check_change()

        def cancel(_e=None):
            state["done"] = True
            ent.destroy()

        ent.bind("<Return>", commit)
        ent.bind("<Escape>", cancel)
        ent.bind("<FocusOut>", lambda e: ent.after(150, commit) if opts is not None else commit())


class LineItemsEditor(ttk.Frame):
    """Payment lines: description + amount + account. ``items()`` returns a list of dicts
    ``{"description", "amount" (int), "account" (code)}``."""

    def __init__(self, parent, on_change: Callable[[], None] | None = None, uppercase: bool = True,
                 height: int = 5):
        super().__init__(parent)
        self.on_change = on_change
        self.uppercase = uppercase
        self.desc = tk.StringVar()
        self.amount = tk.StringVar()
        row = ttk.Frame(self)
        row.pack(fill="x")
        row.columnconfigure(0, weight=0, minsize=130)
        ttk.Label(row, text="Description").grid(row=0, column=0, columnspan=3, sticky="w")
        self.e_desc = ttk.Entry(row, textvariable=self.desc)
        self.e_desc.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(0, 4))
        ttk.Label(row, text="Amount").grid(row=2, column=0, sticky="w")
        ttk.Label(row, text="Account").grid(row=2, column=1, sticky="w", padx=(8, 0))
        self.e_amt = ttk.Entry(row, textvariable=self.amount, width=16)
        self.e_amt.grid(row=3, column=0, sticky="w")
        self.acct = AccountCombo(row)
        self.acct.grid(row=3, column=1, sticky="ew", padx=(8, 0))
        ttk.Button(row, text="Add", style="Accent.TButton", command=self.add_from_inputs).grid(
            row=3, column=2, padx=(8, 0))
        row.columnconfigure(1, weight=1)
        for w in (self.e_desc, self.e_amt):
            w.bind("<Return>", lambda e: self.add_from_inputs())

        self.table = DataTable(self, [("description", "Description", 200), ("amount", "Amount", 80, "e"),
                                      ("code", "Code", 50), ("number", "Number", 80), ("name", "Name", 180)],
                               height=height, money_cols=("amount",), selectmode="browse")
        self.table.tree.column("amount", width=90, minwidth=80, stretch=False)
        self.table.pack(fill="both", expand=True, pady=(8, 4))
        foot = ttk.Frame(self)
        foot.pack(fill="x")
        ttk.Button(foot, text="Remove", command=self.remove_selected).pack(side="left")
        ttk.Button(foot, text="Clear", command=self.clear).pack(side="left", padx=6)
        self.total_var = tk.StringVar(value="Total 0")
        ttk.Label(foot, textvariable=self.total_var, font=("Segoe UI", 10, "bold")).pack(side="right")

    def add_from_inputs(self) -> bool:
        from tkinter import messagebox
        desc = self.desc.get().strip()
        try:
            amt = parse_amount(self.amount.get())
        except ValueError:
            messagebox.showerror("Amount", "Enter a whole number.", parent=self)
            return False
        code = self.acct.code
        if not desc:
            messagebox.showerror("Description", "Required.", parent=self)
            return False
        if amt <= 0:
            messagebox.showerror("Amount", "Must be more than zero.", parent=self)
            return False
        if not code:
            messagebox.showerror("Account", "Required.", parent=self)
            return False
        self.add(desc, amt, code)
        self.desc.set("")
        self.amount.set("")
        self.e_desc.focus_set()
        return True

    def add(self, description: str, amount: int, account: str) -> None:
        if self.uppercase:
            description = description.upper()
        a = accounts.get(account)
        self.table.add_row({"description": description, "amount": int(amount),
                            "code": a.code, "number": a.numbers, "name": a.name})
        self._changed()

    def remove_selected(self) -> None:
        self.table.delete_selected()
        self._changed()

    def clear(self) -> None:
        self.table.clear()
        self._changed()

    def set_items(self, items: Iterable[dict]) -> None:
        self.table.clear()
        for it in items:
            self.add(it["description"], it["amount"], it["account"])

    def items(self) -> list[dict]:
        return [{"description": r["description"], "amount": int(r["amount"]), "account": r["code"]}
                for r in self.table.all_rows()]

    def total(self) -> int:
        return sum(i["amount"] for i in self.items())

    def _changed(self) -> None:
        self.total_var.set(f"Total {fmt_amount(self.total())}")
        if self.on_change:
            self.on_change()


class StatusLabel(ttk.Label):
    """Label whose colour follows a status: ok / warn / error / info."""
    def show(self, text: str, level: str = "info") -> None:
        """'info' = plain text in place (counts, totals). 'ok' / 'warn' / 'error' go to the activity log."""
        if level in ("ok", "warn", "error"):
            self.configure(text="")
            sink = getattr(self._root(), "_append_log", None)
            if text and sink:
                sink(text, level)
            return
        self.configure(text=text)
