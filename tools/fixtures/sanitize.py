"""Turn a raw capture (tools/fixtures/capture_bi.ps1) into a shareable test fixture.

Usage:
    python tools/fixtures/sanitize.py CAPTURE_DIR OUT_DIR [--replace WORD ...]

Replaces, consistently across all files:
  * camera names and short names       -> cam-1 / cam1 ...
  * private IPv4 addresses             -> 192.0.2.x (same last octet)
  * other IPv4 addresses               -> 203.0.113.x
  * MAC addresses                      -> 00:00:5E:00:53:xx
  * email addresses (and display name) -> userN@example.com
  * Windows user names in paths, machine SIDs, computer names
  * every entry of private-blocklist.txt and every --replace WORD -> redacted-N
  * user names in Blue Iris web login log lines -> webuser

Version numbers listed in .pii-allowlist are left alone. Always review the output
and let tools/pii_scan.py check it before committing.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from bidoctor.core.pii import load_list  # noqa: E402
from bidoctor.discovery.registry import load_tree  # noqa: E402

IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.]*\d)")
MAC = re.compile(r"(?<![0-9A-Fa-f:-])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:-])")
EMAIL_WITH_NAME = re.compile(r"([^;<>\t\"]*?)\s*<([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})>")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
USER_PATH = re.compile(r"(?i)(\\Users\\)([^\\/\"<>\s]+)")
MACHINE_SID = re.compile(r"S-1-5-21-\d+-\d+-\d+")
COMPUTER = re.compile(r"<Computer>[^<]*</Computer>")
HOSTNAME = re.compile(r"\b(?:DESKTOP|LAPTOP)-[A-Z0-9]{7}\b|\bWIN-[A-Z0-9]{11}\b")
LOGIN_LINE = re.compile(r"^\[[^\]]*\]: (Login|Logout)")
KEEP_IPS = {"127.0.0.1", "0.0.0.0", "1.1.1.1", "255.255.255.255"}  # noqa: S104

# Root-level values that only describe the current process.
DROP_ROOT_VALUES = {"servicepid", "consolepid", "uuid", "serviceuser"}


class Sanitizer:
    def __init__(self, words: list[str], allow: set[str]):
        self.allow = allow
        self.words = sorted({w for w in words if w}, key=len, reverse=True)
        self.ips: dict[str, str] = {}
        self.macs: dict[str, str] = {}
        self.emails: dict[str, str] = {}
        self.names: dict[str, str] = {}

    def add_name(self, real: str, fake: str) -> None:
        if real and real not in self.names:
            self.names[real] = fake

    def _ip(self, m: re.Match) -> str:
        text = m.group()
        if text in self.allow or text in KEEP_IPS:
            return text
        before = m.string[max(0, m.start() - 9) : m.start()].lower()
        after = m.string[m.end() : m.end() + 1]
        if "version" in before or before.endswith("(") or after == "/":
            return text  # a Blue Iris version number such as "Version 6.1.5.5"
        try:
            ip = ipaddress.ip_address(text)
        except ValueError:
            return text
        if text not in self.ips:
            last = text.rsplit(".", 1)[1]
            if ip.is_private:
                self.ips[text] = f"192.0.2.{last}"
            else:
                self.ips[text] = f"203.0.113.{10 + len(self.ips) % 240}"
        return self.ips[text]

    def _mac(self, m: re.Match) -> str:
        key = m.group().upper().replace("-", ":")
        if key not in self.macs:
            self.macs[key] = f"00:00:5E:00:53:{len(self.macs) + 1:02X}"
        return self.macs[key]

    def _email(self, addr: str) -> str:
        key = addr.lower()
        if key not in self.emails:
            self.emails[key] = f"user{len(self.emails) + 1}@example.com"
        return self.emails[key]

    def text(self, s: str) -> str:
        if not s:
            return s
        s = EMAIL_WITH_NAME.sub(
            lambda m: (
                f"User {self._email(m.group(2)).split('@')[0][4:]} <{self._email(m.group(2))}>"
            ),
            s,
        )
        s = EMAIL.sub(lambda m: self._email(m.group()), s)
        for i, word in enumerate(self.words, start=1):
            s = re.sub(re.escape(word), f"redacted-{i}", s, flags=re.I)
        s = USER_PATH.sub(r"\1user", s)
        s = MACHINE_SID.sub("S-1-5-21-0-0-0", s)
        s = HOSTNAME.sub("NVR-HOST", s)
        s = IPV4.sub(self._ip, s)
        s = MAC.sub(self._mac, s)
        for real, fake in sorted(self.names.items(), key=lambda kv: len(kv[0]), reverse=True):
            s = re.sub(rf"(?<![A-Za-z0-9]){re.escape(real)}(?![A-Za-z0-9])", fake, s)
        return s

    def value(self, v):
        if isinstance(v, str):
            return self.text(v)
        if isinstance(v, list):
            return [self.value(x) for x in v]
        if isinstance(v, dict):
            return {k: self.value(x) for k, x in v.items()}
        return v

    def tree(self, t: dict, depth: int = 0) -> dict:
        values = {}
        for name, v in t["values"].items():
            if depth == 0 and name.lower() in DROP_ROOT_VALUES:
                continue
            if name.lower() in {"serviceun", "ipid", "ipid2", "username", "user"}:
                values[name] = "user" if v else v
                continue
            values[name] = self.value(v)
        keys = {}
        for name, child in t["keys"].items():
            keys[self.text(name)] = self.tree(child, depth + 1)
        return {"values": values, "keys": keys}


def sanitize_log(lines: list[str], s: Sanitizer) -> list[str]:
    out = []
    for line in lines:
        parts = line.split("\t")
        if len(parts) >= 4 and LOGIN_LINE.match(parts[3].strip()):
            parts[2] = "webuser".ljust(len(parts[2]))
            line = "\t".join(parts)
        out.append(s.text(line))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("capture", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--replace", action="append", default=[], help="extra word to redact")
    ap.add_argument("--max-log-lines", type=int, default=3000)
    ap.add_argument("--max-events", type=int, default=80)
    args = ap.parse_args(argv)

    words = load_list(ROOT / "private-blocklist.txt") + args.replace
    allow = set(load_list(ROOT / ".pii-allowlist"))
    s = Sanitizer(words, allow)

    tree = load_tree(args.capture / "registry.json")
    cams = sorted(tree["keys"].get("Cameras", {"keys": {}})["keys"].items())
    for i, (name, cam) in enumerate(cams, start=1):
        s.add_name(name, f"cam-{i}")
        short = cam["values"].get("shortname")
        if short:
            s.add_name(short, f"cam{i}")
    for i, name in enumerate(sorted(tree["keys"].get("Groups", {"keys": {}})["keys"]), start=1):
        s.add_name(name, f"group-{i}")

    args.out.mkdir(parents=True, exist_ok=True)
    clean = s.tree(tree)
    (args.out / "registry.json").write_text(
        json.dumps(clean, indent=1, sort_keys=False, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    log_name = (args.capture / "log-name.txt").read_text(encoding="utf-8-sig").strip()
    raw = (args.capture / "log-sample.txt").read_text(encoding="utf-8-sig").splitlines()
    head, rest = raw[:30], raw[30:]
    if len(rest) > args.max_log_lines:
        restarts = [x for x in rest if "Restarted after" in x or "now available" in x]
        others = [x for x in rest if x not in set(restarts)]
        step = max(1, len(others) // max(1, args.max_log_lines - len(restarts)))
        keep = set(restarts) | set(others[::step])
        rest = [x for x in rest if x in keep]
    (args.out / "log").mkdir(exist_ok=True)
    (args.out / "log" / log_name).write_text(
        "\n".join(sanitize_log(head + rest, s)) + "\n", encoding="utf-8"
    )

    events = (args.capture / "events.xml").read_text(encoding="utf-8-sig")
    items = re.findall(r"<Event\b.*?</Event>", events, flags=re.S)[: args.max_events * 4]
    body = "\n".join(COMPUTER.sub("<Computer>NVR-HOST</Computer>", s.text(e)) for e in items)
    (args.out / "events.xml").write_text(f"<Events>\n{body}\n</Events>\n", encoding="utf-8")

    sysinfo = args.capture / "sysinfo.json"
    if sysinfo.is_file():
        data = json.loads(sysinfo.read_text(encoding="utf-8-sig"))
        (args.out / "sysinfo.json").write_text(json.dumps(s.value(data), indent=1) + "\n", "utf-8")

    version = json.loads((args.capture / "version.json").read_text(encoding="utf-8-sig"))
    (args.out / "version.json").write_text(json.dumps(s.value(version), indent=1) + "\n", "utf-8")

    print(f"cameras={len(cams)} ips={len(s.ips)} macs={len(s.macs)} emails={len(s.emails)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
