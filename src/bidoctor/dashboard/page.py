"""The dashboard page: one self-contained HTML file that draws a dashboard document.

The document is embedded as JSON in a non-executed script element, with ``<``, ``>``
and ``&`` escaped so no value (a camera name, a note) can end the element. The drawing
code (dashboard.js) is inlined. A content security policy forbids loading anything from
elsewhere, so the page works offline and sends nothing anywhere.
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime
from html import escape
from importlib import resources
from typing import Any

from bidoctor.core import timefmt


def script_hash(js: str) -> str:
    """A CSP source for one inline script: only that exact text may run."""
    digest = hashlib.sha256(js.encode("utf-8")).digest()
    return "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"


# {scripts}: the hashes of the page's own scripts. No 'unsafe-inline' for scripts, so a
# script that got into the page any other way (an escaping bug) would not run.
CSP = (
    "default-src 'none'; script-src {scripts}; style-src 'unsafe-inline'; "
    "img-src data: blob:; base-uri 'none'; form-action 'none'"
)


CSS = """
:root{--ink:#111827;--text:#374151;--muted:#6b7280;--line:#e5e7eb;--bg:#f5f6f8;--accent:#2563eb;
--card:#fff;--edge:#cbd5e1;--soft:#eff6ff;--softedge:#93c5fd;--chip:#e5e7eb;--faint:#9ca3af;--rowline:#f1f2f4;
--note:#5b21b6;--wifibg:#fef3c7;--wifi:#92400e;--wiredbg:#dcfce7;--wired:#166534;--glow:rgba(0,0,0,.04);color-scheme:light}
:root.dark{--ink:#f1f5f9;--text:#cbd5e1;--muted:#94a3b8;--line:#1f2a3d;--bg:#0b1220;--accent:#3b82f6;
--card:#111a2b;--edge:#334155;--soft:#172554;--softedge:#1e40af;--chip:#1f2937;--faint:#64748b;--rowline:#1a2436;
--note:#c4b5fd;--wifibg:#422006;--wifi:#fcd34d;--wiredbg:#052e16;--wired:#86efac;--glow:rgba(0,0,0,.4);color-scheme:dark}
*{box-sizing:border-box}
body{font:15px/1.45 "Segoe UI",system-ui,-apple-system,Arial,sans-serif;margin:0;color:var(--text);
background:var(--bg)}
header{position:sticky;top:0;z-index:5;background:var(--card);border-bottom:1px solid var(--line);
padding:10px 20px;box-shadow:0 1px 3px rgba(0,0,0,.05)}
h1{font-size:20px;margin:0;color:var(--ink);font-weight:650}
#bd-meta{color:var(--muted);margin:2px 0 8px;font-size:13px}
#bd-controls{display:flex;flex-wrap:wrap;align-items:center;gap:10px}
#bd-controls .group{display:inline-flex;border:1px solid var(--edge);border-radius:8px;
overflow:hidden}
#bd-controls button,#bd-controls select{font:inherit;font-size:14px;padding:5px 14px;border:0;
background:var(--card);color:var(--text);cursor:pointer}
#bd-controls .group button+button{border-left:1px solid var(--edge)}
#bd-controls .group{margin-right:2px}
#bd-controls button.on{background:var(--accent);color:#fff}
#bd-controls .zoom,#bd-controls .save,#bd-controls select{border:1px solid var(--edge);
border-radius:8px}
#bd-controls .zoom{background:var(--soft);color:var(--accent);border-color:var(--softedge)}
#bd-controls .hint{color:var(--muted);font-size:13px}
#bd-controls .save{margin-left:auto}
main{padding:8px 20px 40px;max-width:1500px;margin:0 auto}
section{margin:22px 0 0}
h2{font-size:19px;margin:0 0 2px;color:var(--ink);font-weight:650}
.intro{color:var(--muted);margin:0 0 10px;font-size:14px;max-width:1000px}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:10px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;
border-top:3px solid var(--edge)}
.tile.bad{border-top-color:#dc2626}.tile.warn{border-top-color:#d97706}
.subhead{margin:16px 0 2px}
.tval{font-size:24px;font-weight:650;color:var(--ink);line-height:1.2}
.tlabel{font-size:13px;color:var(--text)}.tsub{font-size:12px;color:var(--muted)}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 16px 6px;
margin:0 0 14px;box-shadow:0 1px 2px rgba(0,0,0,.04)}
.cardhead{display:flex;align-items:center;gap:10px}
h3{font-size:17px;margin:0;color:var(--ink)}
.badge{font-size:12px;padding:1px 8px;border-radius:999px;background:var(--chip);color:var(--text)}
.badge.wifi{background:var(--wifibg);color:var(--wifi)}.badge.wired{background:var(--wiredbg);color:var(--wired)}
.facts{display:flex;flex-wrap:wrap;gap:6px 18px;margin:4px 0 2px;font-size:14px;color:var(--muted)}
.facts b{color:var(--ink);font-weight:600}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(560px,1fr));gap:4px 24px}
.chart{min-width:0;padding:8px 0 6px}
.chead{display:flex;justify-content:space-between;align-items:baseline;gap:10px}
h4{font-size:14px;margin:0;color:var(--ink);font-weight:600}
.cval{font-size:13px;color:var(--accent);font-variant-numeric:tabular-nums}
.cdesc{font-size:12.5px;color:var(--muted);margin:1px 0 4px;min-height:2.6em}
svg{display:block;overflow:visible}
.tick{font-size:11px;fill:var(--muted);font-variant-numeric:tabular-nums}
.lane{font-size:12.5px;fill:var(--text)}.empty{font-size:13px;fill:var(--faint)}
.hit{cursor:crosshair}
.legend{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:12.5px;color:var(--text);
margin:4px 0 0 52px}
.li{display:inline-flex;align-items:center;gap:6px}
.sw{display:inline-block;width:16px;height:10px;border-radius:2px}
.sw.line{height:0;border-top:3px solid;border-radius:0}
.sw.dash{height:0;border-top:2px dashed;border-radius:0;background:none}
.sw.tick{width:3px;height:12px;border-radius:0}.sw.dot{width:10px;height:10px;border-radius:50%}
.hours{display:grid;grid-template-columns:repeat(auto-fill,minmax(350px,1fr));gap:12px}
.hbox{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:10px 12px}
.hbox .legend{margin-left:34px}
table.trends{border-collapse:collapse;font-size:14px;background:var(--card);
border:1px solid var(--line)}
table.trends th,table.trends td{padding:4px 12px;border-bottom:1px solid var(--rowline);
text-align:left}
table.trends td.n,table.trends th:nth-child(n+3){text-align:right;
font-variant-numeric:tabular-nums}
.trw{color:#b91c1c;font-weight:600}.trb{color:#15803d}
:root.dark .trw{color:#f87171}:root.dark .trb{color:#4ade80}
ul.notes{margin:8px 0 0 0;padding:0 0 0 20px;font-size:14px;color:var(--note)}
.tip{position:fixed;display:none;z-index:30;pointer-events:none;background:#111827;color:#f9fafb;
border-radius:8px;padding:8px 10px;font-size:13px;box-shadow:0 4px 14px rgba(0,0,0,.25);
min-width:170px}
.tiptime{font-weight:600;margin-bottom:4px}
.tiprow{display:flex;align-items:center;gap:8px;white-space:nowrap}
.tiprow .sw{width:10px;height:10px;border-radius:2px}
.tiplabel{flex:1;color:#d1d5db}.tipval{font-variant-numeric:tabular-nums}
noscript p{background:#fff3cd;color:#3d2c00;padding:10px;border:1px solid #e0c36b;margin:12px 20px}
.cright{display:inline-flex;align-items:center;gap:10px}
.xbtn{font:inherit;font-size:12px;padding:1px 9px;border:1px solid var(--edge);border-radius:6px;
background:var(--card);color:var(--text);cursor:pointer}
.xbtn:hover{background:var(--soft);border-color:var(--softedge)}
.overlay{position:fixed;inset:0;z-index:20;background:rgba(17,24,39,.55);display:flex;
align-items:center;justify-content:center;padding:2vh 2vw}
.panel{background:var(--card);border-radius:12px;width:min(1500px,96vw);max-height:96vh;overflow:auto;
padding:12px 20px 14px;box-shadow:0 10px 40px rgba(0,0,0,.35)}
.pbar{display:flex;flex-wrap:wrap;align-items:center;gap:10px;margin:0 0 6px}
.pbar .group{display:inline-flex;border:1px solid var(--edge);border-radius:8px;overflow:hidden}
.pbar button{font:inherit;font-size:14px;padding:4px 12px;border:0;background:var(--card);
color:var(--text);cursor:pointer}
.pbar .group button+button{border-left:1px solid var(--edge)}
.pbar button.on{background:var(--accent);color:#fff}
.pbar .zoom{border:1px solid var(--softedge);border-radius:8px;background:var(--soft);
color:var(--accent)}
.pbar .hint{color:var(--muted);font-size:13px}
.pbar .close{margin-left:auto;font-size:18px;line-height:1;border:1px solid var(--edge);
border-radius:8px;padding:4px 10px}
.pbody h4{font-size:17px}.ptitle{font-size:19px;margin:2px 0 0}
.pbody .cdesc{font-size:14px;min-height:0}
body.noscroll{overflow:hidden}
.fbar{display:flex;align-items:center;gap:16px;margin:0 0 6px;font-size:14px}
.flab{font-size:14px;color:var(--text)}
.fbar .group{display:inline-flex;border:1px solid var(--edge);border-radius:8px;overflow:hidden}
.fbar button{font:inherit;font-size:13.5px;padding:4px 12px;border:0;background:var(--card);
color:var(--text);cursor:pointer}
.fbar .group button+button{border-left:1px solid var(--edge)}
.fbar button.on{background:var(--accent);color:#fff}
.fsum{margin:2px 0 8px;font-size:14px;color:var(--text)}
.flcard{padding:4px 0;overflow-x:auto}
table.flist{width:100%;border-collapse:collapse;font-size:14px}
.flist th{text-align:left;font-size:12.5px;font-weight:600;color:var(--muted);
padding:8px 12px;border-bottom:1px solid var(--line);white-space:nowrap}
.flist td{padding:9px 12px;border-bottom:1px solid var(--rowline);vertical-align:top}
.flist tr:last-child td{border-bottom:0}.flist tr.resolved td{color:var(--muted)}
.flist .num{white-space:nowrap;font-variant-numeric:tabular-nums}
.ftitle{color:var(--ink);font-weight:600}
.flist tr.resolved .ftitle{color:var(--text);font-weight:500}
.fid{font-size:12.5px;color:var(--muted)}
.sev{display:inline-block;min-width:58px;text-align:center;color:#fff;border-radius:999px;
font-size:12px;padding:2px 8px;text-transform:capitalize}
.flist tr.resolved .sev{opacity:.55}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--faint)}
.dot.on{background:#dc2626}
.gauges{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px;
margin:10px 0 0}
.gauge{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:8px 10px 10px;
text-align:center;box-shadow:0 1px 2px var(--glow)}
.gauge svg{margin:0 auto}
.gval{font-size:26px;font-weight:650;fill:var(--ink);font-variant-numeric:tabular-nums}
.gtext{font-size:11.5px;fill:var(--muted)}
.gtitle{font-size:14px;font-weight:600;color:var(--ink);margin-top:2px}
.garc{transition:stroke-dashoffset .6s}
.gnote{color:var(--muted);font-size:12.5px;margin:6px 0 0}
:root.dark header{box-shadow:0 1px 3px rgba(0,0,0,.5)}
:root.dark .tip{background:#020617;border:1px solid #334155}
:root.dark .tile,:root.dark .card,:root.dark .hbox{box-shadow:none}
"""


def script() -> str:
    """The drawing code, checked so it cannot end its own script element."""
    js = resources.files("bidoctor.dashboard").joinpath("dashboard.js").read_text("utf-8")
    if "</script" in js.lower():
        raise ValueError("dashboard.js must not contain '</script'")
    return js


def embed(doc: dict[str, Any]) -> str:
    """The document as JSON that is safe inside a script element."""
    text = json.dumps(doc, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def render(doc: dict[str, Any]) -> str:
    try:
        made = escape(
            timefmt.stamp(datetime.fromisoformat(str(doc.get("generated_at"))).astimezone())
        )
    except ValueError:
        made = ""
    js = script()
    return "".join([
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        f"<meta http-equiv='Content-Security-Policy' "
        f"content=\"{CSP.format(scripts=script_hash(js))}\">",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        "<title>bi-doctor dashboard</title>",
        f"<style>{CSS}</style></head><body>",
        "<header><h1>bi-doctor dashboard</h1>",
        f"<p id='bd-meta'>Made {made} (this PC's time).</p><div id='bd-controls'></div></header>",
        "<noscript><p>This page needs JavaScript to draw its charts. The same data is in "
        "dashboard.json next to this page.</p></noscript>",
        "<main id='bd-main'></main>",
        f"<script type='application/json' id='bd-data'>{embed(doc)}</script>",
        f"<script>{js}</script>",
        "</body></html>",
    ])  # fmt: skip
