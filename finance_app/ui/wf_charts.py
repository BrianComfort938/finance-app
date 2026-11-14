"""Horizontal bar chart on a Canvas (theme colours, redraws on resize / theme change)."""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont

from . import theme


def _fit(text: str, width: int) -> str:
    """Shorten ``text`` with '...' so it fits in ``width`` pixels."""
    f = tkfont.Font(family="Segoe UI", size=9)
    if f.measure(text) <= width:
        return text
    while text and f.measure(text + "...") > width:
        text = text[:-1]
    return text + "..."


class BarChart(tk.Canvas):
    def __init__(self, parent, height: int = 220, max_bars: int = 12, **kw):
        super().__init__(parent, height=height, highlightthickness=0, borderwidth=0, **kw)
        self.max_bars = max_bars
        self.items: list[tuple[str, int]] = []
        self.bind("<Configure>", lambda e: self.redraw())
        theme.track(self)

    def apply_theme(self, p: dict | None = None) -> None:
        p = p or theme.palette()
        self.configure(background=p["surface"])
        self.redraw()

    def set_data(self, items: list[tuple[str, int]]) -> None:
        self.items = list(items)[: self.max_bars]
        self.redraw()

    def redraw(self) -> None:
        self.delete("all")
        p = theme.palette()
        w, h = max(self.winfo_width(), 200), max(self.winfo_height(), 60)
        if not self.items:
            self.create_text(w // 2, h // 2, text="No data", fill=p["muted"], font=("Segoe UI", 10))
            return
        n = len(self.items)
        pad, label_w, value_w = 8, min(220, int(w * 0.38)), 90
        bar_h = max(10, min(26, (h - 2 * pad) // n - 4))
        top = pad
        biggest = max(abs(v) for _l, v in self.items) or 1
        span = max(20, w - label_w - value_w - 3 * pad)
        for label, value in self.items:
            y = top + bar_h // 2
            text = _fit(label, label_w - pad)
            self.create_text(pad, y, text=text, anchor="w", fill=p["fg"], font=("Segoe UI", 9))
            length = int(span * abs(value) / biggest)
            x0 = pad + label_w
            colour = p["bad"] if value < 0 else p["accent"]
            self.create_rectangle(x0, top, x0 + max(2, length), top + bar_h, fill=colour, outline="")
            self.create_text(x0 + max(2, length) + 6, y, text=f"{value:,}", anchor="w", fill=p["muted"],
                             font=("Segoe UI", 9))
            top += bar_h + 4
