"""Scan the repository, staged changes or a release zip for personal data.

Usage:
    python tools/pii_scan.py --staged        # pre-commit hook
    python tools/pii_scan.py --all           # every tracked file (CI)
    python tools/pii_scan.py --zip dist.zip  # release artefact
    python tools/pii_scan.py --message FILE  # commit message (commit-msg hook)
    python tools/pii_scan.py PATH [PATH ...]

Private blocklist: entries in private-blocklist.txt at the repository root (or the
file named by the BIDOCTOR_BLOCKLIST environment variable). The file is gitignored
and never leaves the machine it was created on.

Allowlist: exact harmless tokens in .pii-allowlist (committed), such as version
numbers that look like IPv4 addresses.

Exit code 0 = clean, 1 = findings, 2 = usage or git error.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from bidoctor.core.pii import Finding, load_list, mask, scan_bytes, scan_text  # noqa: E402

# Files that are allowed to contain patterns by design.
SKIP = {".pii-allowlist", "private-blocklist.txt"}


def _git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *args], check=True, capture_output=True).stdout


def _blocklist() -> list[str]:
    env = os.environ.get("BIDOCTOR_BLOCKLIST")
    return load_list(Path(env) if env else ROOT / "private-blocklist.txt")


def _allowlist() -> list[str]:
    return load_list(ROOT / ".pii-allowlist")


def scan_staged(block: list[str], allow: list[str]) -> list[Finding]:
    names = _git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z").split(b"\0")
    findings: list[Finding] = []
    for raw in filter(None, names):
        name = raw.decode("utf-8")
        if Path(name).name in SKIP:
            continue
        findings += scan_bytes(_git("show", f":{name}"), name, block, allow)
        findings += scan_text(name, f"{name} (path)", block, allow)
    findings += scan_identity(block)
    return findings


def scan_identity(block: list[str]) -> list[Finding]:
    """The commit author/committer must not be on the private blocklist."""
    findings: list[Finding] = []
    for var in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        try:
            ident = _git("var", var).decode("utf-8", errors="replace").strip()
        except subprocess.CalledProcessError:
            continue
        ident = ident.rsplit(">", 1)[0] + ">"  # drop the timestamp
        lowered = ident.lower()
        for entry in block:
            if entry and entry.lower() in lowered:
                findings.append(Finding(var, 0, "blocklist", mask(entry)))
    return findings


def scan_tracked(block: list[str], allow: list[str]) -> list[Finding]:
    names = _git("ls-files", "-z").split(b"\0")
    findings: list[Finding] = []
    for raw in filter(None, names):
        name = raw.decode("utf-8")
        path = ROOT / name
        if Path(name).name in SKIP or not path.is_file():
            continue
        findings += scan_bytes(path.read_bytes(), name, block, allow)
        findings += scan_text(name, f"{name} (path)", block, allow)
    return findings


NESTED = (".whl", ".zip", ".nupkg")  # archives inside the release zip are scanned too


def scan_zip(zip_path: Path, block: list[str], allow: list[str]) -> list[Finding]:
    with zipfile.ZipFile(zip_path) as zf:
        return _scan_archive(zf, zip_path.name, block, allow, depth=0)


def _scan_archive(
    zf: zipfile.ZipFile, label: str, block: list[str], allow: list[str], depth: int
) -> list[Finding]:
    import io

    findings: list[Finding] = []
    for info in zf.infolist():
        if info.is_dir():
            continue
        source = f"{label}!{info.filename}"
        data = zf.read(info)
        findings += scan_text(info.filename, f"{source} (path)", block, allow)
        if info.filename.lower().endswith(NESTED) and depth < 2:
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as inner:
                    findings += _scan_archive(inner, source, block, allow, depth + 1)
                continue
            except zipfile.BadZipFile:
                pass  # not really an archive: scan its bytes
        findings += scan_bytes(data, source, block, allow)
    return findings


def scan_paths(paths: list[str], block: list[str], allow: list[str]) -> list[Finding]:
    findings: list[Finding] = []
    for p in paths:
        path = Path(p)
        files = [f for f in path.rglob("*") if f.is_file()] if path.is_dir() else [path]
        for f in files:
            if f.name not in SKIP:
                findings += scan_bytes(f.read_bytes(), str(f), block, allow)
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true", help="scan staged changes")
    mode.add_argument("--all", action="store_true", help="scan all tracked files")
    mode.add_argument("--zip", type=Path, help="scan a zip archive")
    mode.add_argument("--message", type=Path, help="scan a commit message file")
    parser.add_argument("paths", nargs="*", help="files or directories to scan")
    args = parser.parse_args(argv)

    block, allow = _blocklist(), _allowlist()
    try:
        if args.staged:
            findings = scan_staged(block, allow)
        elif args.all:
            findings = scan_tracked(block, allow)
        elif args.zip:
            findings = scan_zip(args.zip, block, allow)
        elif args.message:
            text = args.message.read_text(encoding="utf-8", errors="replace")
            findings = scan_text(text, "commit message", block, allow)
        elif args.paths:
            findings = scan_paths(args.paths, block, allow)
        else:
            parser.error("choose --staged, --all, --zip, --message or give paths")
    except subprocess.CalledProcessError as exc:
        print(f"pii_scan: git failed: {exc}", file=sys.stderr)
        return 2

    if findings:
        print("Possible personal data or secrets found:", file=sys.stderr)
        for f in findings:
            print(f"  {f}", file=sys.stderr)
        print(
            "\nReplace real values with documentation values (192.0.2.x, example.com,"
            " 00:00:5E:00:53:xx). If a value is a harmless non-personal token, add it to"
            " .pii-allowlist.",
            file=sys.stderr,
        )
        return 1
    if not block:
        print("pii_scan: clean (no private blocklist loaded; generic checks only)")
    else:
        print(f"pii_scan: clean ({len(block)} private blocklist entries checked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
