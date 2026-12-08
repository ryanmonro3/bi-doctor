"""The dashboard page: self-contained, safe embedding, nothing from elsewhere."""

import json
import re

import pytest

from bidoctor.dashboard import page
from bidoctor.dashboard.data import build
from bidoctor.monitor.store import Event, Store
from bidoctor.monitor.summary import Sample, Series

NOW = 1_796_000_000 // 3600 * 3600
EVIL = "</script><script>alert(1)</script>"


@pytest.fixture
def doc(tmp_path):
    with Store(tmp_path / "monitor.db", free_bytes=lambda: 10 << 30) as st:
        fps = Series("api", "camera:gate", "fps", "fps")
        st.write(
            [Sample(fps, NOW - 60 * i, 4, 15.0, 15.0, 15.0, 15.0) for i in range(120)],
            [Event(NOW - 600, "api", "camera_down", "camera:gate", {"error": EVIL})],
        )
        st.add_note(f"note {EVIL} & <b>bold</b>", NOW - 300)
        yield build(st, NOW, names={"camera:gate": f"Gate {EVIL}"})


def embedded(html):
    m = re.search(r"<script type='application/json' id='bd-data'>(.*?)</script>", html, re.S)
    return json.loads(m.group(1))


def test_the_document_round_trips_and_cannot_end_its_element(doc):
    html = page.render(doc)
    assert embedded(html) == json.loads(json.dumps(doc))  # the same data
    data_block = re.search(r"id='bd-data'>(.*?)</script>", html, re.S).group(1)
    assert "<" not in data_block and ">" not in data_block and "&" not in data_block
    # Exactly two script elements: the data and the code. The camera name, the note and
    # the error text did not open a third.
    assert html.count("<script") == 2 and html.lower().count("</script") == 2


def test_nothing_is_loaded_from_elsewhere(doc):
    html = page.render(doc)
    assert not re.search(r"(src|href)\s*=\s*['\"]?(https?:)?//", html, re.I)
    assert "@import" not in html and "url(" not in html
    assert "default-src 'none'" in html  # the browser refuses anything else too
    without_ns = html.replace("http://www.w3.org/2000/svg", "")
    assert "http://" not in without_ns and "https://" not in without_ns


def test_the_drawing_code_is_checked_and_inlined():
    js = page.script()
    assert "innerHTML" not in js and "eval(" not in js and "new Function" not in js
    assert "textContent" in js  # data goes into the page as text only


def test_a_script_that_could_end_its_element_is_refused(monkeypatch):
    class Fake:
        def joinpath(self, _):
            return self

        def read_text(self, _):
            return "var a = '</SCRIPT>';"

    monkeypatch.setattr(page.resources, "files", lambda _: Fake())
    with pytest.raises(ValueError):
        page.script()


def test_the_page_has_a_message_without_scripts_and_a_title(doc):
    html = page.render(doc)
    assert "<noscript>" in html and "<title>bi-doctor dashboard</title>" in html
    assert html.startswith("<!doctype html>")


def test_light_and_dark_colours_and_reports_follow_windows():
    from bidoctor.report import crash_html, daily_html, findings_html

    assert ":root.dark{" in page.CSS and "color-scheme:dark" in page.CSS
    for css in (findings_html.CSS, crash_html.CSS, daily_html.CSS):
        assert "@media (prefers-color-scheme:dark)" in css
