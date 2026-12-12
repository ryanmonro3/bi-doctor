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
.vhead{margin:18px 0 6px}.vhead .intro{margin-bottom:8px}
.fbar .back{border:1px solid var(--edge);border-radius:8px}
.fcard{background:var(--card);border:1px solid var(--line);border-radius:10px;margin:8px 0;
padding:2px 14px 8px}
.fcard.resolved{opacity:.75}
.ftop{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;width:100%;font:inherit;
text-align:left;background:none;border:0;padding:8px 0 2px;color:var(--ink);cursor:pointer}
.ftop .ftitle{font-weight:600;font-size:15px}
.fsub{color:var(--text)}.fid{color:var(--muted);font-size:12.5px;margin-left:auto}
.sevpill{display:inline-block;min-width:62px;text-align:center;color:#fff;border-radius:999px;
font-size:12px;padding:2px 8px;text-transform:capitalize;background:#6b7280}
.sevpill.critical,.sevpill.high{background:#dc2626}.sevpill.medium{background:#ea580c}
.sevpill.low{background:#2563eb}
.fmeta{font-size:13px;color:var(--muted);margin:2px 0}.fmeta.held{color:var(--wifi)}
.fbody{border-top:1px solid var(--line);margin-top:8px;padding-top:6px;font-size:14px}
.fbody ul{margin:2px 0 8px 18px;padding:0}.flabel{font-weight:600;color:var(--ink);margin-top:6px}
.fbody a{color:var(--accent)}
.rlist{display:flex;flex-direction:column;gap:4px;max-width:720px}
.ritem{display:flex;justify-content:space-between;gap:12px;font:inherit;text-align:left;
background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 14px;
color:var(--ink);cursor:pointer}
.ritem:hover{border-color:var(--softedge)}.rwhen{color:var(--muted);font-variant-numeric:tabular-nums}
.fbar>button{font:inherit;font-size:14px;padding:5px 14px;border:1px solid var(--edge);
border-radius:8px;background:var(--card);color:var(--text);cursor:pointer}
.fbar>button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
.fbar>button:disabled{opacity:.6;cursor:default}
pre.scanlog{background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:12px 14px;
font:13px/1.5 Consolas,"Cascadia Mono",monospace;color:var(--text);max-height:60vh;overflow:auto;
white-space:pre-wrap;margin:8px 0}
.err{color:#dc2626}
.form{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:6px 20px 14px;
max-width:900px}
.form h3{margin:14px 0 2px}#app-view>h3{margin:18px 0 4px}
.form .group,.fbar .group{display:inline-flex;border:1px solid var(--edge);border-radius:8px;
overflow:hidden}
.form .group button{font:inherit;font-size:13.5px;padding:4px 12px;border:0;
background:var(--card);color:var(--text);cursor:pointer}
.form .group button+button{border-left:1px solid var(--edge)}
.form .group button.on{background:var(--accent);color:#fff}
.frow{display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px;padding:5px 0;
border-bottom:1px solid var(--rowline)}
.fname{font-weight:600;color:var(--ink);min-width:180px}.frow .group{margin-left:auto}
.tin{font:inherit;font-size:14px;padding:6px 10px;border:1px solid var(--edge);border-radius:8px;
background:var(--bg);color:var(--ink);width:100%;max-width:520px;box-sizing:border-box}
.tin.short{width:auto}
iframe.report{width:100%;border:1px solid var(--line);border-radius:10px;background:#fff;
min-height:400px}"""
)


def script() -> str:
    js = resources.files("bidoctor.app").joinpath("app.js").read_text("utf-8")
    if "</script" in js.lower():
        raise ValueError("app.js must not contain '</script'")
    return js


def script_hashes() -> tuple[str, ...]:
    """The CSP hashes of the page's two scripts (for the server's header)."""
    return (
        dashboard_page.script_hash(dashboard_page.script()),
        dashboard_page.script_hash(script()),
    )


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
