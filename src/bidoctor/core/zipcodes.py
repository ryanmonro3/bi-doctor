"""US ZIP code to latitude and longitude, from a file shipped with bi-doctor (nothing is
looked up online). The file is built by ``tools/build_zip_data.py`` from the US Census
Bureau's ZCTA gazetteer (public domain); each point is rounded to about 1 km.
"""

from __future__ import annotations

import gzip
import re
from importlib import resources

# 10001, ZIP+4 such as 10001-1234, or "ZIP 10001" as setup shows it; ASCII digits only.
ZIP = re.compile(r"^(?:zip\s*)?([0-9]{5})(?:-[0-9]{4})?$", re.IGNORECASE)


def normalise(text: str) -> str | None:
    """The five-digit ZIP code in ``text``, or None if it does not look like one."""
    m = ZIP.match(text.strip())
    return m.group(1) if m else None


def lookup(zip_code: str) -> tuple[float, float] | None:
    """(latitude, longitude) of a five-digit ZIP code, or None if it is not in the list."""
    data = resources.files("bidoctor.core").joinpath("zipcodes.txt.gz").read_bytes()
    prefix = zip_code + " "
    for line in gzip.decompress(data).decode("ascii").splitlines():
        if line.startswith(prefix):
            _, lat, lon = line.split()
            return float(lat), float(lon)
    return None
