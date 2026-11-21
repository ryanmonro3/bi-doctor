"""Imports every rule module so their rules register with the engine."""

from bidoctor.rules import (  # noqa: F401
    api,
    cameras,
    network,
    security,
    stability,
    storage,
    system,
)
