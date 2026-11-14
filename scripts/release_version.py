#!/usr/bin/env python3
"""Set and verify the DeepSteam release identity.

The canonical version lives in RELEASE-IDENTITY.json. Packaging metadata in
LOCAL-BUILD-INFO.json, PACKAGE-STATUS.json and DISTRIBUTION-INFO.json is
synchronized from it, never edited independently.

Examples:
    python scripts/release_version.py --set 2026.11.14-r11.6.9-settings \
        --package-dir E:\\TEST\\DeepSteam-r11.6-settings-x64 \
        --installed-dir E:\\TEST\\DeepSteam
    python scripts/release_version.py --check --package-dir ... --installed-dir ...
    python scripts/release_version.py --next
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_RE = re.compile(r"^(\d{4})\.(\d{2})\.(\d{2})-r(\d+)\.(\d+)\.(\d+)-settings$")


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _short(version: str) -> str:
    match = VERSION_RE.match(version)
    if not match:
        raise SystemExit(f"Invalid DeepSteam version: {version!r}")
    return f"r{match.group(4)}.{match.group(5)}.{match.group(6)}-settings"


def _candidate_date(version: str) -> str:
    match = VERSION_RE.match(version)
    if not match:
        raise SystemExit(f"Invalid DeepSteam version: {version!r}")
    return f"{match.group(1)}-{match.group(2)}-{match.group(3)}"


def _next() -> str:
    release = _load(ROOT / "RELEASE-IDENTITY.json")
    current = str(release.get("version") or "")
    match = VERSION_RE.match(current)
    today = dt.date.today()
    if not match:
        return f"{today.isoformat()}-r11.6.9-settings"
    return f"{today.isoformat()}-r{match.group(4)}.{match.group(5)}.{int(match.group(6)) + 1}-settings"


def _paths(args) -> list[tuple[Path, str]]:
    rows: list[tuple[Path, str]] = [
        (ROOT / "RELEASE-IDENTITY.json", "release"),
        (ROOT / "LOCAL-BUILD-INFO.json", "local"),
    ]
    if args.package_dir:
        rows.append((Path(args.package_dir) / "PACKAGE-STATUS.json", "package"))
    if args.installed_dir:
        installed = Path(args.installed_dir)
        rows.extend([
            (installed / "RELEASE-IDENTITY.json", "release-installed"),
            (installed / "LOCAL-BUILD-INFO.json", "local-installed"),
            (installed / "DISTRIBUTION-INFO.json", "distribution"),
        ])
    return rows


def _check(rows: list[tuple[Path, str]], expected: str | None) -> int:
    versions: dict[str, str] = {}
    failures: list[str] = []
    for path, kind in rows:
        if not path.is_file():
            failures.append(f"missing {kind}: {path}")
            continue
        try:
            version = str(_load(path).get("version") or "").strip()
        except Exception as exc:
            failures.append(f"unreadable {kind}: {path}: {exc}")
            continue
        if not version:
            failures.append(f"missing version in {kind}: {path}")
            continue
        versions[kind] = version
    canonical = versions.get("release") or expected
    if canonical:
        for kind, version in versions.items():
            if version != canonical:
                failures.append(f"version mismatch {kind}: {version} != {canonical}")
    if expected and canonical and canonical != expected:
        failures.append(f"expected {expected}, release identity has {canonical}")
    for item in failures:
        print(f"FAIL {item}")
    if not failures:
        print(f"PASS version={canonical} files={len(versions)}")
    return 0 if not failures else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", dest="version", help="new full DeepSteam version")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--next", action="store_true")
    parser.add_argument("--package-dir")
    parser.add_argument("--installed-dir")
    args = parser.parse_args()

    if args.next:
        print(_next())
        return 0

    rows = _paths(args)
    if args.check:
        return _check(rows, args.version)

    if not args.version:
        parser.error("--set, --check or --next is required")
    version = args.version
    short = _short(version)
    candidate_date = _candidate_date(version)

    for path, kind in rows:
        if not path.is_file():
            continue
        data = _load(path)
        data["version"] = version
        if kind in {"release", "release-installed"}:
            data["candidate_date"] = candidate_date
            if "repackaged_patch" in data:
                data["repackaged_patch"] = short
        if kind == "local":
            data["publication_scope"] = f"DeepSteam {short} local installer build"
        _write(path, data)

    return _check(rows, version)


if __name__ == "__main__":
    sys.exit(main())
