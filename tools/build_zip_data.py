"""Build ``src/bidoctor/core/zipcodes.txt.gz`` from the US Census Bureau's ZCTA gazetteer.

The gazetteer (public domain, US government work) lists every ZIP Code Tabulation Area with
the latitude and longitude of a point inside it. bi-doctor keeps the ZIP code and that point
rounded to two decimals (about 1 km), which is far closer than dawn and dusk need.

Usage: python tools/build_zip_data.py <YYYY_Gaz_zcta_national.txt>
Download: https://www.census.gov/geographies/reference-files/time-series/geo/gazetteer-files.html
"""

from __future__ import annotations

import gzip
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "src" / "bidoctor" / "core" / "zipcodes.txt.gz"


def build(source: Path, out: Path = OUT) -> int:
    rows = []
    with source.open(encoding="utf-8") as f:
        head = [h.strip() for h in f.readline().split("\t")]
        z, lat, lon = head.index("GEOID"), head.index("INTPTLAT"), head.index("INTPTLONG")
        for line in f:
            cols = [c.strip() for c in line.split("\t")]
            rows.append(f"{cols[z]} {float(cols[lat]):.2f} {float(cols[lon]):.2f}")
    rows.sort()
    text = f"# {source.name} (US Census Bureau, public domain): ZIP latitude longitude\n"
    text += "\n".join(rows) + "\n"
    # mtime=0 so the same source always gives the same bytes.
    out.write_bytes(gzip.compress(text.encode("ascii"), compresslevel=9, mtime=0))
    return len(rows)


if __name__ == "__main__":
    n = build(Path(sys.argv[1]))
    print(f"{OUT}: {n} ZIP codes, {OUT.stat().st_size} bytes")
