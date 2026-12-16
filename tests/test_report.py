"""The HTML report is opened in a browser, and camera names, log text and Blue Iris
error messages end up in it. None of that may become markup or script."""

from bidoctor.report.findings_html import render

EVIL = "<script>alert(1)</script>"
ATTR = "x' onmouseover='alert(1)"


def _data(**extra):
    finding = {
        "key": "NET-001@camera:x",
        "rule_id": "NET-001",
        "severity": "high",
        "title": f"Title {EVIL}",
        "summary": f"Summary {EVIL} & more",
        "evidence": [f"evidence {EVIL}", f"reg {EVIL}"],
        "fix": [f"fix {ATTR}"],
        "category": f"Network {EVIL}",
        "subject": f"Cam {EVIL}",
        "subject_key": "camera:x",
        "docs": "https://github.com/ryanmonro3/bi-doctor/blob/main/docs/rules/NET-001.md",
    }
    data = {
        "schema": "bi-doctor/findings",
        "schema_version": 1,
        "bi_doctor": f"0.1 {EVIL}",
        "started": f"2026-11-21T00:00:00 {EVIL}",
        "blue_iris_version": f"6 {EVIL}",
        "cameras": EVIL,
        "counts": {"high": 1, "medium": EVIL},
        "findings": [finding],
        "probes": [
            {
                "name": f"Cam {EVIL}",
                "address": f"{ATTR}",
                "port": 554,
                "port_ok": 1,
                "port_checks": 1,
                "loss_pct": 0.0,
                "median_ms": 5.0,
                "p95_ms": 6.0,
            }
        ],
        "notes": [f"note {EVIL}"],
        "rule_errors": [{"rule_id": f"X {EVIL}", "error": f"boom {EVIL}"}],
    }
    data.update(extra)
    return data


def test_everything_from_the_data_is_escaped():
    html = render(_data())
    assert "<script" not in html
    assert "onmouseover='" not in html  # quote escaped, so no new attribute
    assert "&lt;script&gt;" in html
    assert html.count("<a ") == 2  # the docs link and "Was this finding wrong?"
    assert "issues/new?template=wrong-finding.yml&amp;title=Wrong+finding%3A+NET-001" in html


def test_docs_link_must_be_https():
    data = _data()
    data["findings"][0]["docs"] = "javascript:alert(1)"
    html = render(data)
    assert "javascript:" not in html
    assert html.count("<a ") == 1  # only "Was this finding wrong?"
    assert "NET-001" in html  # the rule ID is still shown, just not as a link


def test_unknown_severity_uses_neutral_colour():
    data = _data()
    data["findings"][0]["severity"] = f"weird {EVIL}"
    html = render(data)
    assert "<script" not in html
    assert "#999" in html


def test_no_external_resources():
    html = render(_data())
    for marker in ("<script", "<link", "<img", "<iframe", "src=", "@import"):
        assert marker not in html
