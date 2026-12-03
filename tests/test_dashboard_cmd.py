"""bidoctor dashboard: writes the page and its data, copies the period's reports, keeps the
last ten, and says clearly when there is nothing to show."""

import json
from datetime import datetime, timedelta

import pytest

from bidoctor.cli import dashboard_cmd
from bidoctor.cli.main import main
from bidoctor.core.paths import Paths
from bidoctor.dashboard.data import build
from bidoctor.monitor.store import Store
from bidoctor.monitor.summary import Sample, Series


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("BIDOCTOR_HOME", str(tmp_path))
    monkeypatch.setattr(dashboard_cmd, "_names", lambda: {"camera:gate": "Gate"})
    return Paths(tmp_path)


def fill(paths, minutes=180):
    paths.data.mkdir(parents=True, exist_ok=True)
    now = int(datetime.now().timestamp()) // 60 * 60
    fps = Series("api", "camera:gate", "fps", "fps")
    with Store(paths.data / "monitor.db", free_bytes=lambda: 10 << 30) as st:
        st.write([Sample(fps, now - 60 * i, 4, 15.0, 15.0, 15.0, 15.0) for i in range(minutes)])
    return now


def test_no_monitor_data_says_so(home, capsys):
    assert main(["dashboard", "--no-open"]) == 1
    assert "no data yet" in capsys.readouterr().err


def test_a_damaged_store_is_reported(home, capsys):
    home.data.mkdir(parents=True)
    (home.data / "monitor.db").write_bytes(b"not a database" * 100)
    assert main(["dashboard", "--no-open"]) == 1
    assert "could not be read" in capsys.readouterr().err


def test_days_out_of_range(home, capsys):
    fill(home)
    assert main(["dashboard", "--days", "400", "--no-open"]) == 2
    assert "8 to 365" in capsys.readouterr().err


def test_writes_page_data_and_report_copies(home, capsys):
    fill(home)
    today = datetime.now()
    daily = home.reports / "daily" / f"{today - timedelta(days=1):%Y-%m-%d}"
    daily.mkdir(parents=True)
    (daily / "daily.html").write_text("<html>day</html>", "utf-8")
    old = home.reports / "daily" / f"{today - timedelta(days=60):%Y-%m-%d}"
    old.mkdir(parents=True)
    (old / "daily.html").write_text("<html>old</html>", "utf-8")
    crash = home.reports / "crashes" / f"{today - timedelta(hours=5):%Y%m%d-%H%M%S}"
    crash.mkdir(parents=True)
    (crash / "crash.html").write_text("<html>crash</html>", "utf-8")
    (home.reports / "daily" / "not-a-date").mkdir()
    assert main(["dashboard", "--no-open"]) == 0
    out = capsys.readouterr().out
    assert "Dashboard:" in out
    (folder,) = (home.reports / "dashboard").iterdir()
    assert (folder / "dashboard.html").is_file()
    doc = json.loads((folder / "dashboard.json").read_text("utf-8"))
    assert doc["schema"] == "bi-doctor/dashboard" and doc["names"] == {"camera:gate": "Gate"}
    kinds = [(link["kind"], link["href"]) for link in doc["links"]]
    assert kinds == [
        ("daily", f"reports/daily-{daily.name}.html"),
        ("crash", f"reports/crash-{crash.name}.html"),
    ]  # the 60-day-old one is out
    assert (folder / "reports" / f"crash-{crash.name}.html").read_text(
        "utf-8"
    ) == "<html>crash</html>"


def test_keeps_the_last_ten(home):
    fill(home)
    with Store(home.data / "monitor.db", readonly=True) as st:
        doc = build(st)
    start = datetime(2026, 12, 1, 10, 0, 0)
    for i in range(12):
        dashboard_cmd.write(doc, home.reports, now=start + timedelta(minutes=i))
    names = sorted(d.name for d in (home.reports / "dashboard").iterdir())
    assert len(names) == 10 and names[0] == "20261201-100200"


def test_a_longer_period(home):
    fill(home)
    assert main(["dashboard", "--days", "90", "--no-open"]) == 0
    (folder,) = (home.reports / "dashboard").iterdir()
    doc = json.loads((folder / "dashboard.json").read_text("utf-8"))
    assert list(doc["ranges"]) == ["24h", "7d", "90d"]
    assert [r["label"] for r in doc["ranges"].values()] == ["24 hours", "7 days", "90 days"]
