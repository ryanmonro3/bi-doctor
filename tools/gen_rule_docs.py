"""Create a docs/rules/<ID>.md page for every rule that does not have one yet.

Existing pages are never overwritten. Run after adding a rule, then edit the page.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from bidoctor.rules.engine import iter_rules  # noqa: E402

TEMPLATE = """# {rule_id}: {title}

Category: {category}

## What it checks

{doc}

## Why it matters

_To be written._

## How to fix it

See the "What to do" list in the finding. _Expand here with screenshots or details._
"""


def main() -> int:
    out = ROOT / "docs" / "rules"
    out.mkdir(parents=True, exist_ok=True)
    created = 0
    for r in iter_rules():
        page = out / f"{r.rule_id}.md"
        if page.exists():
            continue
        doc = (r.func.__doc__ or "_To be written._").strip()
        page.write_text(
            TEMPLATE.format(rule_id=r.rule_id, title=r.title, category=r.category, doc=doc),
            encoding="utf-8",
        )
        created += 1
    print(f"created {created} pages in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
