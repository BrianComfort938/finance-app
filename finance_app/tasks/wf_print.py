"""HTML output for the working-fund pages: print through Chrome, open, or save; the location map."""
from __future__ import annotations

import datetime as dt
import html
import json
import os
import time
from pathlib import Path
from typing import Any, Iterable

from .. import OUTPUT_DIR
from ..core.runner import TaskContext


def write_html(html_text: str, name: str, folder: Path | None = None) -> Path:
    folder = Path(folder or OUTPUT_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)[:60] or "page"
    path = folder / f"{dt.datetime.now():%Y%m%d_%H%M%S_%f}_{safe}.html"
    path.write_text(html_text, encoding="utf-8")
    return path


def output_html(ctx: TaskContext | None, cfg, html_text: str, name: str, *, keep: bool = False) -> str:
    """Print / open / save an HTML page per the printing mode.

    print: Chrome with --kiosk-printing (no dialog) - the file is removed afterwards unless ``keep``
    open:  the default browser (print from there)
    save:  only written to data/output
    """
    path = write_html(html_text, name)
    mode = cfg.get("printing.mode", "print")
    if mode == "open":
        os.startfile(str(path))  # noqa: S606 - a file we just wrote
        return f"opened {path.name}"
    if mode == "save":
        return f"saved {path}"
    from ..core.browser import chrome_driver, safe_quit
    driver = chrome_driver(cfg, kiosk_printing=True)
    try:
        driver.get(path.resolve().as_uri())
        time.sleep(1.2)
        driver.execute_script("window.print();")
        time.sleep(3)                              # give the spooler time before Chrome closes
    finally:
        safe_quit(driver)
    if not keep:
        try:
            path.unlink()
        except OSError:
            pass
    return "sent to the printer"


def signature_svg(sig: Any, height: int = 110) -> str:
    """The phone-portal signature strokes {w, h, s: [[x,y,x,y...], ...]} as inline SVG."""
    if not isinstance(sig, dict) or not sig.get("s"):
        return ""
    w, h = sig.get("w") or 1, sig.get("h") or 1
    paths = []
    for flat in sig["s"]:
        if not isinstance(flat, list) or len(flat) < 2:
            continue
        pts = [f"{int(flat[i])},{int(flat[i + 1])}" for i in range(0, len(flat) - 1, 2)]
        paths.append(f'<path d="M{" L".join(pts)}" fill="none" stroke="#1a2228" stroke-width="2" '
                     'stroke-linecap="round" stroke-linejoin="round"/>')
    if not paths:
        return ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {int(w)} {int(h)}" '
            f'preserveAspectRatio="xMidYMid meet" style="width:100%;height:{height}px">' + "".join(paths) + "</svg>")


def map_html(points: Iterable[dict], title: str = "Transaction locations") -> str:
    """A Leaflet map (opened in the browser). points: {lat, lon, accuracy?, label}."""
    pts = [{"lat": float(p["lat"]), "lon": float(p["lon"]), "acc": p.get("accuracy"),
            "label": str(p.get("label") or "")} for p in points
           if isinstance(p.get("lat"), (int, float)) and isinstance(p.get("lon"), (int, float))]
    data = json.dumps(pts).replace("<", "\\u003c")
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>html,body,#map{{height:100%;margin:0}} .hd{{position:absolute;z-index:999;top:8px;left:50px;
background:#fff;padding:6px 10px;border-radius:6px;font:14px Calibri,Arial;box-shadow:0 1px 4px #0003}}</style>
</head><body><div class="hd">{html.escape(title)} - {len(pts)} point(s)</div><div id="map"></div>
<script>
var pts = {data};
var map = L.map('map');
L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png',
  {{maxZoom: 19, attribution: '&copy; OpenStreetMap'}}).addTo(map);
var b = [];
pts.forEach(function (p) {{
  var m = L.marker([p.lat, p.lon]).addTo(map).bindPopup(p.label.replace(/</g, '&lt;'));
  if (p.acc) L.circle([p.lat, p.lon], {{radius: p.acc, weight: 1, fillOpacity: .08}}).addTo(map);
  b.push([p.lat, p.lon]);
}});
if (b.length) map.fitBounds(b, {{maxZoom: 16, padding: [30, 30]}}); else map.setView([5.35, -4.0], 11);
</script></body></html>"""


def open_map(points: Iterable[dict], title: str = "Transaction locations") -> Path:
    path = write_html(map_html(points, title), "map")
    os.startfile(str(path))  # noqa: S606 - a file we just wrote
    return path
