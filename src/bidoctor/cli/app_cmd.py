"""``bidoctor app``: open the bi-doctor app in the browser.

Starts the app's local server (or, if one is already running, asks it for a new launch
key) and opens the default browser at a one-time address. The browser is opened through
Explorer, so it runs as the signed-in user, never as administrator. The server stops 20
minutes after the app was last used.
"""

from __future__ import annotations

import argparse
import sys

NOT_ADMIN = (
    "bi-doctor's data is readable only by administrators. Use the Start menu shortcut "
    "(bi-doctor) or an administrator window."
)


def add_parser(sub) -> None:
    p = sub.add_parser("app", help="open the bi-doctor app in your browser")
    p.add_argument(
        "--no-open", action="store_true", help="print the address instead of opening the browser"
    )
    p.set_defaults(handler=cmd_app)


def _open(url: str, args: argparse.Namespace) -> None:
    if args.no_open or sys.platform != "win32":
        print(f"bi-doctor: {url}")
        print("The address works once. bi-doctor stops 20 minutes after its window was last used.")
        return
    import subprocess

    from bidoctor.core import winpaths
    from bidoctor.core.open_report import view_redirect

    # Explorer opens a file in the user's own (not elevated) browser; given the address
    # itself by an elevated program, it opens a folder instead. The file holds the
    # one-time key, so it is deleted as soon as the key is used (and the key lapses
    # after 2 minutes anyway).
    subprocess.Popen([winpaths.explorer(), str(view_redirect(url))])  # noqa: S603


def cmd_app(args: argparse.Namespace) -> int:
    from bidoctor.app import page
    from bidoctor.app.routes import ROUTES, scan_running
    from bidoctor.app.server import App, ask_running_server, read_state, same_build
    from bidoctor.core.paths import Paths

    if sys.platform == "win32":
        from bidoctor.monitor import task

        if not task.is_admin():
            print(NOT_ADMIN, file=sys.stderr)
            return 1
    paths = Paths.default()
    state = read_state(paths)
    if state and same_build(state):
        key = ask_running_server(state)
        if key:  # already running: a new window on the same server
            _open(f"http://127.0.0.1:{state['port']}/?key={key}", args)
            return 0
    elif state:  # left running from before an update: it stops, and a new one starts
        ask_running_server(state, path="/internal/stop")
    from bidoctor.core.open_report import remove_view_redirect

    app = App(
        paths,
        ROUTES,
        shell=page.shell,
        on_session=remove_view_redirect,
        busy=scan_running,
        script_hashes=page.script_hashes(),
    )
    app.write_state()
    try:
        _open(app.url(app.new_key()), args)
        app.serve_until_idle()
    finally:
        app.remove_state()
    return 0
