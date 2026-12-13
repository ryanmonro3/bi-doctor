"""Normalised view of a Blue Iris installation, built from the registry tree.

Field mapping notes (verified on Blue Iris 6.0.9.17, compatible with 5.x):
  * ``mainxres/mainyres`` is the camera's main-stream resolution.
  * ``fullxres/fullyres`` is the sub-stream resolution when a sub stream is set.
  * ``xres/yres`` is the size Blue Iris processes and displays.
  * ``interval`` is the camera's "max frame rate" as a frame interval in units of
    100 ns (333334 = 30 fps). For network cameras this is not a setting: Blue Iris
    records the highest rate it has seen and only ever raises it (Blue Iris guide,
    camera Video tab). ``Camera.expected_fps`` holds it as frames per second.
  * ``clips\\db`` is the Blue Iris database folder.
  * ``Watchdog\\timeout`` is in seconds. ``Watchdog\\1`` ... ``\\7`` hold
    per-profile values, which win over the top-level ones for that profile
    (verified on Blue Iris 6: top level 10, profiles 30, the UI shows 30). Use
    ``Camera.watchdog_for(profile)``.
  * ``Clips\\groupgb`` and ``Clips\\breaktime`` are "Combine or cut video each": the size in
    tenths of a GB (40 = 4.0 GB; recordings stop at 3.91 GiB on 6.1.6) and the time in
    seconds (28800 = 8 hours). Some cameras keep them only in the numbered profile
    subkeys (``Clips\\1`` ... ``\\7``); ``Camera.cut_gb`` and ``cut_hours`` take the top
    level, else the lowest-numbered profile that has them.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Any

from bidoctor.discovery.redact import scrub_url
from bidoctor.discovery.registry import Tree, subtree, value


def _int(v: Any, default: int | None = None) -> int | None:
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        try:
            return int(v.strip())
        except ValueError:
            return default
    return default


def _bool(v: Any) -> bool | None:
    i = _int(v)
    return None if i is None else i != 0


def _str(v: Any) -> str | None:
    if v is None or isinstance(v, dict):
        return None
    s = str(v)
    return s if s != "" else None


@dataclass(frozen=True)
class Resolution:
    width: int
    height: int

    @property
    def megapixels(self) -> float:
        return round(self.width * self.height / 1_000_000, 1)

    def __str__(self) -> str:
        return f"{self.width}x{self.height}"


def _res(w: Any, h: Any) -> Resolution | None:
    wi, hi = _int(w), _int(h)
    if wi and hi and wi > 0 and hi > 0:
        return Resolution(wi, hi)
    return None


@dataclass(frozen=True)
class Watchdog:
    enabled: bool | None
    timeout: int | None
    retries: int | None
    reboot: bool | None
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    def over(self, base: Watchdog | None) -> Watchdog:
        """These settings, with any value this one does not set taken from ``base``."""
        if base is None:
            return self
        return Watchdog(
            enabled=self.enabled if self.enabled is not None else base.enabled,
            timeout=self.timeout if self.timeout is not None else base.timeout,
            retries=self.retries if self.retries is not None else base.retries,
            reboot=self.reboot if self.reboot is not None else base.reboot,
            raw={**base.raw, **self.raw},
        )


@dataclass(frozen=True)
class Camera:
    name: str
    short_name: str
    enabled: bool
    hidden: bool
    ip: str | None
    http_port: int | None
    rtsp_port: int | None
    onvif_port: int | None
    https: int | None
    main_path: str | None
    sub_path: str | None
    main_resolution: Resolution | None
    sub_resolution: Resolution | None
    processing_resolution: Resolution | None
    expected_fps: float | None
    hardware_decode: int | None
    smart_decode: bool | None
    device_type: int | None
    mac: str | None
    last_error: str | None
    watchdog: Watchdog | None  # values directly under the camera's Watchdog key
    connection: str | None = None  # "wifi", "wired" or None (from bi-doctor config)
    # Blue Iris profile number -> that profile's watchdog values (Watchdog\1 ... \7).
    watchdog_profiles: dict[int, Watchdog] = field(default_factory=dict)
    # "Combine or cut video each": size (GB) and time (hours); see the module notes.
    cut_gb: float | None = None
    cut_hours: float | None = None

    def watchdog_for(self, profile: int | None) -> Watchdog | None:
        """The watchdog settings Blue Iris uses in ``profile``.

        A profile's own values win; anything it does not set comes from the
        top-level values. Seen live: top-level timeout 10, every profile 30, and
        Blue Iris showing 30.
        """
        per_profile = self.watchdog_profiles.get(profile) if profile is not None else None
        if per_profile is None:
            return self.watchdog
        return per_profile.over(self.watchdog)

    @property
    def has_sub_stream(self) -> bool:
        return bool(self.sub_path)

    @property
    def same_main_and_sub(self) -> bool:
        return bool(self.main_path and self.sub_path and self.main_path == self.sub_path)


@dataclass(frozen=True)
class StorageFolder:
    index: int
    name: str
    path: str | None
    root: str | None
    limit_by_size: bool
    size_limit_gb: float | None
    limit_by_age: bool
    age_limit_hours: float | None


@dataclass(frozen=True)
class WebServer:
    enabled: bool
    port: int | None
    https_enabled: bool
    https_port: int | None
    lan_ip: str | None
    external_address: str | None
    authenticate: int | None
    autoban: bool | None
    ban_attempts: int | None


@dataclass(frozen=True)
class Location:
    latitude: float | None
    longitude: float | None


@dataclass(frozen=True)
class BlueIris:
    version: str | None
    version_from_registry: str | None
    exe_path: str | None
    install_path: str | None
    runs_as_service: bool | None
    system_name: str | None
    log_enabled: bool | None
    log_path_pattern: str | None
    cameras: list[Camera]
    storage: list[StorageFolder]
    web: WebServer
    location: Location
    ai: dict[str, Any]
    hardware_decode_global: int | None
    auto_update: bool | None
    db_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for cam in data["cameras"]:
            if cam.get("watchdog"):
                cam["watchdog"].pop("raw", None)
            profiles = cam.get("watchdog_profiles") or {}
            for wd in profiles.values():
                wd.pop("raw", None)
            cam["watchdog_profiles"] = {str(k): v for k, v in profiles.items()}  # JSON keys
        return data


def decode_registry_version(v: Any) -> str | None:
    """Blue Iris stores its version as a packed integer: 100665617 -> 6.0.9.17."""
    i = _int(v)
    if not i or i <= 0:
        return None
    return f"{i >> 24}.{(i >> 16) & 0xFF}.{(i >> 8) & 0xFF}.{i & 0xFF}"


def _fps(interval: Any) -> float | None:
    i = _int(interval)
    if not i or i <= 0:
        return None
    return round(10_000_000 / i, 1)


def _watchdog(t: Tree) -> Watchdog | None:
    if not t["values"]:
        return None
    return Watchdog(
        enabled=_bool(value(t, "enabled")),
        timeout=_int(value(t, "timeout")),
        retries=_int(value(t, "retries")),
        reboot=_bool(value(t, "reboot")),
        raw=dict(t["values"]),
    )


def _clip_cut(t: Tree) -> tuple[float | None, float | None]:
    """(size GB, time hours) of "Combine or cut video each", from Clips or a profile."""
    clips = subtree(t, "Clips")
    numbered = sorted(
        (n, sub) for key, sub in clips["keys"].items() if (n := _int(key)) is not None
    )
    gb = secs = None
    for src in [clips] + [sub for _, sub in numbered]:  # each value from the first that has it
        gb = gb or _int(value(src, "groupgb"))
        secs = secs or _int(value(src, "breaktime"))
    return (gb / 10 if gb else None), (secs / 3600 if secs else None)


def camera_from_tree(name: str, t: Tree) -> Camera:
    wd_tree = subtree(t, "Watchdog")
    watchdog = _watchdog(wd_tree)
    # Numbered subkeys are per-profile settings; others (e.g. "OnLoss") are not.
    profiles = {}
    for key, sub in wd_tree["keys"].items():
        number, wd = _int(key), _watchdog(sub)
        if number is not None and wd is not None:
            profiles[number] = wd
    sub_path = scrub_url(_str(value(t, "ip_subpath")))  # stream paths can carry credentials
    cut_gb, cut_hours = _clip_cut(t)
    main = _res(value(t, "mainxres"), value(t, "mainyres")) or _res(
        value(t, "xres"), value(t, "yres")
    )
    return Camera(
        name=name,
        short_name=_str(value(t, "shortname")) or name,
        enabled=bool(_bool(value(t, "enabled"))),
        hidden=bool(_bool(value(t, "hidden"))),
        ip=_str(value(t, "ip")),
        http_port=_int(value(t, "ip_port")),
        rtsp_port=_int(value(t, "ip_port2")),
        onvif_port=_int(value(t, "ip_onvif")),
        https=_int(value(t, "https")),
        main_path=scrub_url(_str(value(t, "ip_path"))),
        sub_path=sub_path,
        main_resolution=main,
        sub_resolution=_res(value(t, "fullxres"), value(t, "fullyres")) if sub_path else None,
        processing_resolution=_res(value(t, "xres"), value(t, "yres")),
        expected_fps=_fps(value(t, "interval64") or value(t, "interval")),
        hardware_decode=_int(value(t, "ip_hwaccel")),
        smart_decode=_bool(value(t, "smartdecode")),
        device_type=_int(value(t, "ip_device")),
        mac=_str(value(t, "mac")),
        last_error=_str(value(t, "err_text")),
        watchdog=watchdog,
        watchdog_profiles=profiles,
        cut_gb=cut_gb,
        cut_hours=cut_hours,
    )


def storage_from_tree(t: Tree) -> list[StorageFolder]:
    folders = []
    for key, f in subtree(t, "clips", "folders")["keys"].items():
        index = _int(key, -1)
        archmb = _int(value(f, "archmb"))
        archdays = _int(value(f, "archdays"))
        archhours = _int(value(f, "archhours")) or 0
        folders.append(
            StorageFolder(
                index=index if index is not None else -1,
                name=_str(value(f, "name")) or key,
                path=_str(value(f, "path")),
                root=_str(value(f, "root")),
                limit_by_size=bool(_bool(value(f, "limitsize"))),
                size_limit_gb=round(archmb / 1024, 1) if archmb else None,
                limit_by_age=bool(_bool(value(f, "limitage"))),
                age_limit_hours=(archdays or 0) * 24 + archhours
                if (archdays or archhours)
                else None,
            )
        )
    return sorted(folders, key=lambda f: f.index)


def web_from_tree(t: Tree) -> WebServer:
    s = subtree(t, "server")
    return WebServer(
        enabled=bool(_bool(value(s, "enable"))),
        port=_int(value(s, "port")),
        https_enabled=bool(_bool(value(s, "https"))),
        https_port=_int(value(s, "sport")),
        lan_ip=_str(value(s, "lanip")),
        external_address=_str(value(s, "ip")),
        authenticate=_int(value(s, "authenticate")),
        autoban=_bool(value(s, "autoban")),
        ban_attempts=_int(value(s, "banattempts")),
    )


def _float(v: Any) -> float | None:
    try:
        return float(v) if v not in (None, "") else None
    except TypeError, ValueError:
        return None


def from_tree(
    tree: Tree,
    *,
    exe_version: str | None = None,
    exe_path: str | None = None,
    connections: dict[str, str] | None = None,
) -> BlueIris:
    """Build the model. ``connections`` maps camera names to "wifi"/"wired"."""
    options = subtree(tree, "Options")
    install = subtree(tree, "Install")
    install_path = _str(value(install, "AppPath4")) or _str(value(install, "AppPath"))
    connections = connections or {}
    cameras = []
    for name, cam_tree in subtree(tree, "Cameras")["keys"].items():
        cam = camera_from_tree(name, cam_tree)
        conn = connections.get(cam.name) or connections.get(cam.short_name)
        if conn:
            cam = replace(cam, connection=conn)
        cameras.append(cam)
    cameras.sort(key=lambda c: c.name.lower())
    return BlueIris(
        version=exe_version or decode_registry_version(value(tree, "version")),
        version_from_registry=decode_registry_version(value(tree, "version")),
        exe_path=exe_path or (f"{install_path}\\BlueIris.exe" if install_path else None),
        install_path=install_path,
        runs_as_service=_bool(value(options, "Service")),
        system_name=_str(value(options, "sysname")),
        log_enabled=_bool(value(options, "LogEnable")),
        log_path_pattern=_str(value(options, "LogPath")),
        cameras=cameras,
        storage=storage_from_tree(tree),
        web=web_from_tree(tree),
        location=Location(_float(value(options, "latitude")), _float(value(options, "longitude"))),
        ai=dict(subtree(tree, "AI")["values"]),
        hardware_decode_global=_int(value(options, "hwaccel")),
        auto_update=_bool(value(options, "autoupdate")),
        db_path=_str(value(subtree(tree, "clips"), "db")),
    )
