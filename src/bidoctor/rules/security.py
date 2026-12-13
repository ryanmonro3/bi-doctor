"""Security rules."""

from __future__ import annotations

from bidoctor.analysis.logsummary import version_tuple
from bidoctor.core import timefmt
from bidoctor.rules.engine import Context, Severity, make, rule
from bidoctor.rules.helpers import plural, recent_items, sysinfo_section

CAT = "Security"

VPN_FIX = (
    "For access from outside your home, use a VPN such as Tailscale or WireGuard instead "
    "of forwarding the port on your router."
)


@rule("SEC-001", "Web server may be reachable from the internet without HTTPS", CAT)
def http_external(ctx: Context):
    if not ctx.bi:
        return
    w = ctx.bi.web
    if w.enabled and w.external_address and not w.https_enabled:
        yield make(
            "SEC-001",
            Severity.HIGH,
            "Blue Iris's web server uses plain HTTP and Blue Iris has an external (internet) "
            "address configured. If your router forwards this port, logins and video cross "
            "the internet unencrypted.",
            evidence=[
                f"Web server port {w.port}, HTTPS off",
                "External address is set in Settings > Web server",
                "bi-doctor cannot see your router, so it cannot confirm the port is forwarded.",
            ],
            fix=[VPN_FIX, "If you must expose it, turn on HTTPS in Settings > Web server."],
        )


@rule("SEC-002", "Firewall allows Blue Iris on public networks", CAT)
def firewall_public(ctx: Context):
    """Judged on the network the PC is on now (0.5): a rule that allows Blue Iris on Public
    networks matters when Windows treats this network as Public; and on a Public network,
    no rule letting Blue Iris in is the problem users actually meet (phones, UI3)."""
    section = sysinfo_section(ctx, "firewall_rules")  # None: could not be read
    rules = section or []
    allow = [r for r in rules if str(r.get("action")).lower() == "allow"]
    public = [r for r in allow if any(p in str(r.get("profile", "")) for p in ("Public", "Any"))]
    profiles = sysinfo_section(ctx, "network_profiles")
    # Only the PC's own network cards: a VPN or virtual adapter marked Public is not the
    # network the cameras and phones are on. Without the adapter list, every profile.
    physical = {str(a.get("name")) for a in sysinfo_section(ctx, "adapters") or []}
    profiles = [p for p in profiles or [] if not physical or str(p.get("interface")) in physical]
    known = bool(profiles)
    public_nets = [p for p in profiles if str(p.get("category")) == "Public"]
    on_public = bool(public_nets)
    fw = {
        str(p.get("name")): p.get("enabled")
        for p in sysinfo_section(ctx, "firewall_profiles") or []
    }
    public_fw_off = fw.get("Public") is False
    evidence = list(
        dict.fromkeys(
            f"{r.get('name')}: {r.get('profile')}, "
            + (f"{r['protocol']} " if r.get("protocol") else "")
            + f"port {r.get('local_port')}"
            for r in public
        )
    )
    if public and (on_public or not known):
        yield make(
            "SEC-002",
            Severity.MEDIUM if on_public else Severity.LOW,
            (
                "Windows treats the network this PC is on as Public, and the firewall lets "
                "other devices on it reach Blue Iris."
            )
            if on_public
            else (
                "Windows Firewall lets other devices reach Blue Iris even when the PC is on "
                "a network marked Public (bi-doctor could not see which kind of network it "
                "is on now)."
            ),
            evidence=evidence,
            fix=[
                "If this is your home network, set it to Private (Settings > Network & "
                "internet > the connection > Network profile type).",
                "In Windows Defender Firewall > Advanced settings > Inbound Rules, limit the "
                "Blue Iris rules to the Private profile.",
            ],
        )
    elif on_public and section is not None and not public and not public_fw_off:
        nets = ", ".join(
            sorted({str(p.get("interface")) for p in public_nets if p.get("interface")})
        )
        yield make(
            "SEC-002",
            Severity.LOW,
            "Windows treats the network this PC is on as Public, and no firewall rule lets "
            "Blue Iris in on Public networks: phones, other PCs and UI3 on this network may "
            "not reach Blue Iris.",
            evidence=["Network profile: Public" + (f" ({nets})" if nets else "")]
            + (
                [f"Blue Iris rules: {len(allow)} for other profiles only"]
                if allow
                else ["No inbound rule for Blue Iris"]
            ),  # fmt: skip
            fix=[
                "If this is your home network, set it to Private (Settings > Network & "
                "internet > the connection > Network profile type) rather than opening Blue "
                "Iris on Public networks.",
            ],
            subject="blocked on a Public network",
            title="Blue Iris is blocked on the Public network this PC is on",
        )


REMOTE_PORTS = {
    3389: (  # info since 0.5: usually deliberate, and bi-doctor cannot see a forward
        "Remote Desktop",
        Severity.INFO,
        "Make sure Remote Desktop is not forwarded on your router; turn it off if unused.",
    ),
    623: (
        "Intel AMT (remote management)",
        Severity.MEDIUM,
        "Check that Intel AMT has a strong password or turn it off in the BIOS, and never "
        "forward these ports.",
    ),
    16992: (
        "Intel AMT web interface",
        Severity.MEDIUM,
        "Check that Intel AMT has a strong password or turn it off in the BIOS, and never "
        "forward these ports.",
    ),
    16993: (
        "Intel AMT web interface (TLS)",
        Severity.MEDIUM,
        "Check that Intel AMT has a strong password or turn it off in the BIOS.",
    ),
}


@rule("SEC-003", "Remote administration is listening on the network", CAT)
def remote_admin(ctx: Context):
    ports = {
        int(p.get("port")): p.get("process")
        for p in sysinfo_section(ctx, "listening") or []
        if str(p.get("port", "")).isdigit()
    }
    amt = sorted(p for p in ports if p in (623, 16992, 16993))
    if 3389 in ports:
        name, sev, fix = REMOTE_PORTS[3389]
        yield make(
            "SEC-003",
            sev,
            "Remote Desktop is accepting connections on port 3389.",
            evidence=["TCP 3389 listening on all interfaces"],
            fix=[fix],
            subject="Remote Desktop",
        )
    if amt:
        name, sev, fix = REMOTE_PORTS[amt[0]]
        yield make(
            "SEC-003",
            sev,
            "Intel AMT (out-of-band remote management) is active on this PC.",
            evidence=[f"TCP {p} listening ({ports[p]})" for p in amt],
            fix=[fix],
            subject="Intel AMT",
        )


@rule("SEC-004", "A newer Blue Iris version is available", CAT)
def update_available(ctx: Context):
    if not ctx.bi or not ctx.logs or not ctx.logs.update_available:
        return
    have, new = version_tuple(ctx.bi.version), version_tuple(ctx.logs.update_available)
    if not have or not new or new <= have:
        return
    security = ctx.logs.security_notice is not None
    yield make(
        "SEC-004",
        Severity.HIGH if security else Severity.MEDIUM,
        f"Blue Iris {ctx.logs.update_available} is available; this PC runs {ctx.bi.version}."
        + (" Blue Iris has also announced critical security updates." if security else ""),
        evidence=[f"Blue Iris log: 'Version {ctx.logs.update_available} is now available'"]
        + (["Blue Iris log: 'Critical Security Updates' news item"] if security else []),
        fix=[
            "Export your settings first (Settings > About > Export), then update from "
            "Settings > About.",
            "Updates often fix crashes as well as security problems.",
        ],
    )


@rule("SEC-005", "Web server does not require a login", CAT)
def no_auth(ctx: Context):
    if ctx.bi and ctx.bi.web.enabled and ctx.bi.web.authenticate == 0:
        yield make(
            "SEC-005",
            Severity.HIGH,
            "Anyone who can reach Blue Iris's web server can view the cameras without logging in.",
            evidence=["Settings > Web server: authentication is off"],
            fix=["Turn on authentication for all connections in Settings > Web server.", VPN_FIX],
        )


@rule(
    "SEC-006",
    "Failed logins to the Blue Iris web server",
    CAT,
    thresholds={"min_local": 3, "min_outside": 1, "high_outside": 10},
)
def failed_logins(ctx: Context):
    """Counts only: where a failed login came from is reduced to this PC, the local
    network or outside. Addresses and user names are never shown or stored."""
    if not ctx.logs:
        return
    failed = [x for x in recent_items(ctx, ctx.logs.logins) if not x.ok]
    if not failed:
        return
    where: dict[str, int] = {}
    for x in failed:
        where[x.where] = where.get(x.where, 0) + 1
    outside = where.get("outside", 0)
    local = len(failed) - outside
    if outside >= ctx.threshold("SEC-006", "min_outside"):
        sev = (
            Severity.HIGH
            if outside >= ctx.threshold("SEC-006", "high_outside")
            else Severity.MEDIUM
        )
        summary = (
            f"{outside} failed logins to Blue Iris came from outside your network in the "
            "last 30 days. Someone on the internet can reach the web server and is trying "
            "passwords."
        )
        fix = [
            "Check that your router does not forward the Blue Iris port, or that you meant it to.",
            VPN_FIX,
            "Turn on Blue Iris's option to ban an address after repeated failed logins "
            "(web server settings).",
        ]
    elif local >= ctx.threshold("SEC-006", "min_local"):
        sev = Severity.LOW
        summary = (
            f"{local} failed logins to Blue Iris came from your own network in the last "
            "30 days. Usually an app or browser has an old saved password."
        )
        fix = [
            "Check which phone app, browser or tool connects to Blue Iris with an old "
            "password, and update it.",
        ]
    else:
        return
    per_day: dict = {}
    for x in failed:
        per_day[x.time.date()] = per_day.get(x.time.date(), 0) + 1
    day, most = max(per_day.items(), key=lambda kv: kv[1])
    order = ("outside", "local network", "this PC", "unknown")
    ev = [
        "Failed logins: " + ", ".join(f"{w} {where[w]}" for w in order if where.get(w)),
        f"Most in one day: {most} on {day:%Y-%m-%d}",
        f"Last: {timefmt.stamp(failed[-1].time)} (Blue Iris log time)",
    ]
    web = ctx.bi.web if ctx.bi else None
    if web and web.autoban is False:
        ev.append("Blue Iris does not ban addresses after failed logins")
    elif web and web.autoban and web.ban_attempts:
        ev.append(f"Blue Iris bans an address after {web.ban_attempts} failed attempts")
    yield make("SEC-006", sev, summary, evidence=ev, fix=fix)


@rule("SEC-007", "Blue Iris banned an address on this PC or the local network", CAT)
def local_ban(ctx: Context):
    """Blue Iris bans addresses that make bad requests. When it bans this PC, a proxy or a
    device on the local network, remote access and UI3 stop while recording goes on, and
    only a restart of Blue Iris clears the ban. The wording ("Banning [address]: reason")
    is from user reports; it has not been seen on the test PC."""
    if not ctx.logs:
        return
    bans = [b for b in recent_items(ctx, ctx.logs.bans) if b.where in ("this PC", "local network")]
    for where in ("this PC", "local network"):
        mine = [b for b in bans if b.where == where]
        if not mine:
            continue
        reasons = {}
        for b in mine:
            reasons[b.reason] = reasons.get(b.reason, 0) + 1
        last = mine[-1].time
        yield make(
            "SEC-007",
            Severity.HIGH,
            f"Blue Iris banned an address on {where} {plural(len(mine), 'time')} in the last 30 "
            f"days, the last on {last:%Y-%m-%d}. While it is banned, remote access, UI3 and "
            "apps going through it stop working, although recording goes on.",
            evidence=[f"{r}: {n}" for r, n in sorted(reasons.items(), key=lambda x: -x[1])][:5]
            + ["The address itself is not kept (it is personal data)"],
            fix=[
                "In Blue Iris, Settings > Web server > Advanced > Limit access by IP address: "
                "add your local network's address range (or the proxy's address) with a '+' in "
                "front, so it is never banned.",
                "If you use a reverse proxy, have it send X-Forwarded-For and set Blue Iris "
                "to use it; otherwise every client looks like the proxy.",
                "Restart Blue Iris to clear the current ban list.",
            ],
            subject=where,
        )
