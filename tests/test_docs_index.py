"""The docs that list things must list all of them."""

import subprocess
import sys
from pathlib import Path

from bidoctor.rules.engine import iter_rules

ROOT = Path(__file__).resolve().parents[1]


def test_rules_index_is_up_to_date():
    p = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "rules_index.py"), "--check"],
        capture_output=True,
        text=True,
    )
    assert p.returncode == 0, p.stdout


def test_every_check_has_a_page():
    missing = [
        r.rule_id for r in iter_rules() if not (ROOT / "docs/rules" / f"{r.rule_id}.md").exists()
    ]
    assert missing == []


def test_docs_index_links_exist():
    import re

    text = (ROOT / "docs" / "README.md").read_text(encoding="utf-8")
    for link in re.findall(r"\]\(([^)#]+)\)", text):
        assert (ROOT / "docs" / link).resolve().exists(), link
