"""The app's one HTML page. It holds no data: only, when it answers a launch key, the
session token for this tab. Everything else is asked for with the token. The dashboard
is drawn by the dashboard page's own code, inlined here too."""

from __future__ import annotations

from importlib import resources

from bidoctor.dashboard import page as dashboard_page
from bidoctor.dashboard.page import embed

CSS = (
    dashboard_page.CSS
    + """
.apphead{display:flex;flex-wrap:wrap;align-items:center;gap:6px 18px}
#app-nav{display:flex;flex-wrap:wrap;gap:4px}
#app-nav button{font:inherit;font-size:14px;padding:5px 12px;border:1px solid transparent;
border-radius:8px;background:none;color:var(--text);cursor:pointer}
#app-nav button:hover{background:var(--soft)}
#app-nav button.on{background:var(--accent);color:#fff}
#app-nav button.refresh{border-color:var(--edge);margin-left:6px}
#bd-status{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:6px 0 2px;font-size:13.5px}
.pill{padding:3px 10px;border-radius:999px;background:var(--chip);color:var(--text)}
.pill.ok{background:var(--wiredbg);color:var(--wired)}
.pill.warn{background:var(--wifibg);color:var(--wifi)}
.pill.bad{background:#fee2e2;color:#991b1b}
:root.dark .pill.bad{background:#450a0a;color:#fca5a5}
.ver{color:var(--muted);margin-left:auto}
#dash-head{border-top:1px solid var(--line);margin-top:8px;padding-top:6px}
#app-view{padding:8px 20px 40px;max-width:1500px;margin:0 auto}
.card.msg{margin-top:18px;padding:16px 20px}
.card.msg h2{margin-bottom:6px}
"""
)


def script() -> str:
    js = resources.files("bidoctor.app").joinpath("app.js").read_text("utf-8")
    if "</script" in js.lower():
        raise ValueError("app.js must not contain '</script'")
    return js


def shell(token: str | None, expired: bool) -> str:
    boot = {"token": token, "expired": expired}
    return "".join([
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        "<meta name='referrer' content='no-referrer'>",
        "<title>bi-doctor</title>",
        f"<style>{CSS}</style></head><body>",
        "<header><div class='apphead'><h1>bi-doctor</h1><nav id='app-nav'></nav></div>",
        "<div id='bd-status'></div>",
        "<div id='dash-head'><p id='bd-meta'></p><div id='bd-controls'></div></div></header>",
        "<noscript><p>bi-doctor needs JavaScript in this window.</p></noscript>",
        "<main id='bd-main'></main><div id='app-view'></div>",
        f"<script type='application/json' id='bd-boot'>{embed(boot)}</script>",
        f"<script>{dashboard_page.script()}</script>",
        f"<script>{script()}</script>",
        "</body></html>",
    ])  # fmt: skip
