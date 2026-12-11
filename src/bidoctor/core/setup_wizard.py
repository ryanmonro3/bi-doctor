"""``bidoctor setup``: asks for what discovery cannot find out by itself."""

from __future__ import annotations

from collections.abc import Callable

from bidoctor.core import config as config_mod
from bidoctor.core import zipcodes
from bidoctor.core.config import Config, Location
from bidoctor.core.paths import Paths
from bidoctor.discovery import model, registry

Ask = Callable[[str], str]
Say = Callable[[str], None]

ANSWERS = {"w": "wired", "wired": "wired", "f": "wifi", "wifi": "wifi", "wi-fi": "wifi"}


def parse_location(text: str) -> Location | None:
    parts = [p.strip() for p in text.replace(";", ",").split(",")]
    if len(parts) != 2:
        return None
    try:
        lat, lon = float(parts[0]), float(parts[1])
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return Location(round(lat, 4), round(lon, 4), "user")


def run_setup(
    ask: Ask = input,
    say: Say = print,
    *,
    paths: Paths | None = None,
    tree: registry.Tree | None = None,
) -> Config:
    cfg = config_mod.load(paths)
    tree = tree if tree is not None else registry.read_windows_registry()
    bi = model.from_tree(tree)

    say("bi-doctor setup. Press Enter to keep the value in brackets.\n")
    say("1. How is each camera connected to your network?")
    say("   Answer w for wired (Ethernet/PoE), f for Wi-Fi, or Enter to skip.")
    for cam in bi.cameras:
        if not cam.enabled:
            continue
        # Stored by short name, which survives renaming the camera in Blue Iris.
        # Older config files used the display name; move those entries over.
        old = cfg.connections.pop(cam.name, None) if cam.name != cam.short_name else None
        if old and cam.short_name not in cfg.connections:
            cfg.connections[cam.short_name] = old
        current = cfg.connections.get(cam.short_name, "unknown")
        label = f"{cam.name} ({cam.ip or 'no address'})"
        while True:
            answer = ask(f"   {label} [{current}]: ").strip().lower()
            if not answer:
                break
            if answer in ANSWERS:
                cfg.connections[cam.short_name] = ANSWERS[answer]
                break
            say("   Please answer w, f or press Enter.")

    say("\n2. Where is this PC? bi-doctor uses it to tell day from night.")
    say("   Enter its US ZIP code, or outside the US its latitude, longitude (from a map app;")
    say("   two decimals are enough). The ZIP code is looked up on this PC, not online.")
    lat, lon = bi.location.latitude, bi.location.longitude
    if cfg.location:
        default = (
            f"ZIP {cfg.location.zip}"
            if cfg.location.zip
            else f"{cfg.location.latitude}, {cfg.location.longitude}"
        )
    elif lat is not None and lon is not None:
        default = f"{lat}, {lon}"
        say(f"   Blue Iris has {default}. Press Enter to use it if that is where the PC is.")
    else:
        default = ""
    while True:
        answer = ask(f"   ZIP code or latitude, longitude [{default or 'not set'}]: ").strip()
        if not answer:
            if cfg.location is None and lat is not None and lon is not None:
                cfg.location = Location(lat, lon, "blue-iris")
            break
        zip_code = zipcodes.normalise(answer)
        if zip_code:
            point = zipcodes.lookup(zip_code)
            if point:
                cfg.location = Location(point[0], point[1], "zip", zip_code)
                say(f"   ZIP {zip_code}: about {point[0]}, {point[1]}.")
                break
            say(f"   ZIP code {zip_code} is not in bi-doctor's list. Try a nearby one, or")
            say("   enter latitude, longitude instead.")
            continue
        loc = parse_location(answer)
        if loc:
            cfg.location = loc
            break
        say("   Enter a five-digit ZIP code, or two numbers such as 40.71, -74.01")
    say("\n3. Show times on a 24-hour clock (14:05) or a 12-hour clock (2:05 PM)?")
    while True:
        answer = ask(f"   Answer 24 or 12 [{cfg.clock}]: ").strip().lower().rstrip("h")
        if not answer:
            break
        if answer in ("24", "12"):
            cfg.clock = answer + "h"
            break
        say("   Please answer 24, 12 or press Enter.")
    cfg.setup_done = True
    path = config_mod.save(cfg, paths)
    wifi = sum(1 for v in cfg.connections.values() if v == "wifi")
    wired = sum(1 for v in cfg.connections.values() if v == "wired")
    say(f"\nSaved to {path}: {wired} wired, {wifi} Wi-Fi cameras tagged.")
    say("Run a scan next: Start menu > bi-doctor > bi-doctor, then Scan (or 'bidoctor scan').")
    return cfg
