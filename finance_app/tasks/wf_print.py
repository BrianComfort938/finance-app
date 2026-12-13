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

    print: rendered in the background and sent to the printer (no preview) - the file is removed
           afterwards unless ``keep``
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
    from ..core.printing import print_html
    printer = print_html(cfg, path, name.replace("_", " "))
    if not keep:
        try:
            path.unlink()
        except OSError:
            pass
    return f"printed on {printer}"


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


def sheet_html(title: str, rows: Iterable[dict], *, meta: Iterable[str] = (), summary: str = "",
               signers: Iterable[tuple[str, str]] = (), printed_at: dt.datetime | None = None) -> str:
    """A list of transactions for the paper file (cover sheet / period list), signed at the bottom.

    rows: {period, number, when, beneficiary, account, description, method, amount, currency}
    signers: [(role, name)] - one signature box each (e.g. the finance secretary and the mission president)."""
    esc = html.escape
    rows = list(rows)
    total = sum(int(r.get("amount") or 0) for r in rows)
    cur = next((r.get("currency") for r in rows if r.get("currency")), "XOF") or "XOF"
    body = []
    for r in rows:
        amt = int(r.get("amount") or 0)
        body.append(
            f"<tr><td>{esc(str(r.get('period') or ''))}</td><td class='no'>{esc(str(r.get('number') or ''))}</td>"
            f"<td>{esc(str(r.get('when') or ''))}</td><td>{esc(str(r.get('beneficiary') or ''))}</td>"
            f"<td>{esc(str(r.get('account') or ''))}</td><td>{esc(str(r.get('description') or ''))}</td>"
            f"<td>{esc(str(r.get('method') or ''))}</td>"
            f"<td class='amt{' neg' if amt < 0 else ''}'>{amt:,} {esc(str(r.get('currency') or cur))}</td></tr>")
    printed = (printed_at or dt.datetime.now()).strftime("%Y-%m-%d %H:%M")
    meta_html = "<br>".join(esc(m) for m in meta if m)
    sign = "".join(
        f"<div class='sig'><div class='role'>{esc(role)}</div><div class='name'>{esc(name)}</div>"
        f"<div class='line'>Signature</div><div class='line'>Date</div></div>" for role, name in signers)
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{esc(title)}</title>
<style>@page {{ size: A4; margin: 0; }} * {{ box-sizing: border-box; }} html, body {{ margin: 0; }}
body {{ width: 210mm; padding: 10mm 11mm; font-family: Calibri, Arial, sans-serif; color: #1a2228;
  -webkit-print-color-adjust: exact; print-color-adjust: exact; }}
.hd {{ display: flex; justify-content: space-between; align-items: flex-end; border-bottom: 2px solid #2d3c45;
  padding-bottom: 6px; margin-bottom: 8px; }}
.hd h1 {{ font-size: 15px; margin: 0; color: #2d3c45; }} .hd .meta {{ text-align: right; font-size: 9px; color: #444; line-height: 1.45; }}
.range {{ font-size: 11px; margin: 0 0 8px; }}
table {{ width: 100%; border-collapse: collapse; table-layout: fixed; }}
th, td {{ border: 1px solid #b9c0c8; padding: 1px 4px; font-size: 8.5px; line-height: 1.2; text-align: left;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
th {{ background: #e9edf0; font-size: 7.5px; color: #2d3c45; text-transform: uppercase; }}
td.no {{ font-weight: bold; font-size: 10px; }} td.amt, th.amt {{ text-align: right; }} td.neg {{ color: #b3261e; }}
tbody tr:nth-child(even) td {{ background: #f6f8f9; }}
tfoot td {{ font-weight: bold; border-top: 2px solid #2d3c45; background: #eef2f4; font-size: 10px; }}
.signs {{ display: flex; gap: 10mm; margin-top: 10mm; page-break-inside: avoid; break-inside: avoid; }}
.sig {{ flex: 1; border: 1px solid #2d3c45; padding: 3mm 4mm; font-size: 10px; }}
.sig .role {{ font-weight: bold; text-transform: uppercase; color: #2d3c45; }}
.sig .name {{ min-height: 4mm; margin: 1mm 0 2mm; }}
.sig .line {{ border-top: 1px solid #888; margin-top: 11mm; padding-top: 1mm; font-size: 8px; color: #555; }}</style></head>
<body><div class="hd"><h1>{esc(title)}</h1><div class="meta">{meta_html}<br>printed {printed}</div></div>
<p class="range"><b>{len(rows)}</b> transaction{'' if len(rows) == 1 else 's'}{(' &nbsp;|&nbsp; ' + esc(summary)) if summary else ''}</p>
<table><colgroup><col style="width:30px"><col style="width:30px"><col style="width:66px"><col style="width:140px">
<col style="width:150px"><col><col style="width:46px"><col style="width:86px"></colgroup>
<thead><tr><th>WF</th><th>No.</th><th>Date</th><th>Beneficiary</th><th>Account</th><th>Description</th><th>Method</th>
<th class="amt">Amount</th></tr></thead><tbody>{''.join(body)}</tbody>
<tfoot><tr><td colspan="7" class="amt">TOTAL</td><td class="amt{' neg' if total < 0 else ''}">{total:,} {esc(cur)}</td></tr></tfoot>
</table>{f'<div class="signs">{sign}</div>' if sign else ''}</body></html>"""


def signers(cfg) -> list[tuple[str, str]]:
    """The two people who sign a cover sheet."""
    return [("Secrétaire financier", str(cfg.get("mission.finance_secretary") or "")),
            ("Signature du président", str(cfg.get("mission.president") or ""))]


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
