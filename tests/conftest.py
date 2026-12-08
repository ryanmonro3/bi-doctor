"""Shared pytest configuration."""

import pytest


@pytest.fixture(autouse=True)
def _clock_24h():
    """Each test starts on the default 24-hour clock, whatever an earlier test chose."""
    from bidoctor.core import timefmt

    timefmt.configure(None)
    yield
    timefmt.configure(None)
