"""The dashboard page: one self-contained HTML file that draws a dashboard document.

The document is embedded as JSON in a non-executed script element, with ``<``, ``>``
and ``&`` escaped so no value (a camera name, a note) can end the element. The drawing
code (dashboard.js) is inlined. A content security policy forbids loading anything from
elsewhere, so the page works offline and sends nothing anywhere.
"""

from __future__ import annotations

import json
from html import escape
from importlib import resources
from typing import Any

CSP = (
    "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
    "img-src data: blob:; base-uri 'none'; form-action 'none'"
)

CSS = """
body{font:14px/1.4 system-ui,Segoe UI,Arial,sans-serif;margin:0;color:#222;background:#fff}
header{position:sticky;top:0;background:#fff;border-bottom:1px solid #ddd;padding:8px 12px;
z-index:2}
h1{font-size:18px;margin:0 0 2px}h2{font-size:16px;margin:18px 0 4px}
h3{font-size:14px;margin:6px 0 2px}
#bd-meta{color:#555;margin:0 0 6px;font-size:13px}
#bd-controls button{font:inherit;margin:0 4px 0 0;padding:3px 10px;border:1px solid #bbb;
background:#f7f7f7;border-radius:4px;cursor:pointer}
#bd-controls button.on{background:#1f6fb2;color:#fff;border-color:#1f6fb2}
#bd-controls .shown{color:#555;margin:0 10px;font-size:13px}
main{padding:0 12px 24px}section{margin:0 0 10px}.note{color:#666;margin:0 0 6px;font-size:13px}
.card{border-top:1px solid #eee;padding:2px 0 6px}
.chart{margin:0}.chead{display:flex;justify-content:space-between;font-size:12px;color:#555;
padding-left:48px;padding-right:10px}.ctitle{font-weight:600;color:#333}.cval{color:#1f4f7a}
svg{display:block}.tick{font-size:10px;fill:#888}.flabel{font-size:11px;fill:#333}
.hit{cursor:crosshair}.hours{display:flex;flex-wrap:wrap;gap:12px}.hbox{width:220px}
ul.notes{margin:4px 0 0 48px;padding:0;font-size:13px;color:#4a235a}
noscript p{background:#fff3cd;padding:8px;border:1px solid #e0c36b}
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
    made = escape(str(doc.get("generated_at") or ""))
    return "".join([
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        f"<meta http-equiv='Content-Security-Policy' content=\"{CSP}\">",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        "<title>bi-doctor dashboard</title>",
        f"<style>{CSS}</style></head><body>",
        "<header><h1>bi-doctor dashboard</h1>",
        f"<p id='bd-meta'>Made {made} (UTC).</p><div id='bd-controls'></div></header>",
        "<noscript><p>This page needs JavaScript to draw its charts. The same data is in "
        "dashboard.json next to this page.</p></noscript>",
        "<main id='bd-main'></main>",
        f"<script type='application/json' id='bd-data'>{embed(doc)}</script>",
        f"<script>{script()}</script>",
        "</body></html>",
    ])  # fmt: skip
