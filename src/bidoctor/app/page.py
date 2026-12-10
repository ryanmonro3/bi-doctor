"""The app's one HTML page. It holds no data: only, when it answers a launch key, the
session token for this tab. Everything else is asked for with the token."""

from __future__ import annotations

from importlib import resources

from bidoctor.dashboard.page import CSS as DASHBOARD_CSS
from bidoctor.dashboard.page import embed

CSS = (
    DASHBOARD_CSS
    + """
#bd-status{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:6px 0 2px;font-size:13.5px}
.pill{padding:3px 10px;border-radius:999px;background:var(--chip);color:var(--text)}
.pill.ok{background:var(--wiredbg);color:var(--wired)}
.pill.warn{background:var(--wifibg);color:var(--wifi)}
.pill.bad{background:#fee2e2;color:#991b1b}
:root.dark .pill.bad{background:#450a0a;color:#fca5a5}
.ver{color:var(--muted);margin-left:auto}
.card.msg,.card{margin-top:18px;padding:16px 20px}
.card h2{margin-bottom:6px}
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
        "<header><h1>bi-doctor</h1><div id='bd-status'></div></header>",
        "<noscript><p>bi-doctor needs JavaScript in this window.</p></noscript>",
        "<main id='bd-main'></main>",
        f"<script type='application/json' id='bd-boot'>{embed(boot)}</script>",
        f"<script>{script()}</script>",
        "</body></html>",
    ])  # fmt: skip
