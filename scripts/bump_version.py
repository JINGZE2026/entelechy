#!/usr/bin/env python3
"""Synchronise / verify the Entelechy version across every release sync point.

Usage:
    python scripts/bump_version.py --current
    python scripts/bump_version.py --check [--root DIR]
    python scripts/bump_version.py <new-version> [--root DIR] [--dry-run]

Design notes:
- Never performs a blind global replace on lockfiles: Cargo.lock may contain
  third-party crates that share a version number, so only the
  ``entelechy-desktop`` package block is touched.
- ``--check`` is safe for CI: it only reads files and exits non-zero on drift.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SEMVER = re.compile(r"^\d+\.\d+\.\d+$")

# (relative path, regex with 3 groups: prefix / version / suffix)
VERSION_LINE_SPECS: list[tuple[str, str, int]] = [
    ("entelechy/__init__.py", r'^(__version__ = ")([^"]+)(")$', re.M),
    ("pyproject.toml", r'^(version = ")([^"]+)(")$', re.M),
    ("client/package.json", r'^(  "version": ")([^"]+)(")', re.M),
    ("client/src-tauri/Cargo.toml", r'^(version = ")([^"]+)(")$', re.M),
    ("client/src-tauri/tauri.conf.json", r'^(  "version": ")([^"]+)(")', re.M),
    ("client/extensions/vscode-entelechy/package.json", r'^(  "version": ")([^"]+)(")', re.M),
]

LOCK_SPECS: list[tuple[str, str, str]] = [
    (
        "client/package-lock.json",
        r'^(  "version": ")([^"]+)(")',
        r'^(  "packages": \{\n    "": \{\n      "name": "[^"]+",\n      "version": ")([^"]+)(")',
    ),
    (
        "client/extensions/vscode-entelechy/package-lock.json",
        r'^(  "version": ")([^"]+)(")',
        r'^(  "packages": \{\n    "": \{\n      "name": "[^"]+",\n      "version": ")([^"]+)(")',
    ),
]

CARGO_LOCK = (
    "client/src-tauri/Cargo.lock",
    r'(name = "entelechy-desktop"\nversion = ")([^"]+)(")',
)

EXT_README = ("client/extensions/vscode-entelechy/README.md", "entelechy-vscode-{version}.vsix")

# Test files that pin the version as a literal and/or regex-escaped string.
LITERAL_TEST_FILES = [
    "tests/test_m0_w01_contracts.py",
    "tests/test_w13c_vscode_extension.py",
]


class VersionDrift(ValueError):
    """Raised when a sync point does not match the canonical version."""


def _read(path: Path) -> str:
    if not path.is_file():
        raise VersionDrift(f"missing file: {path}")
    return path.read_text(encoding="utf-8")


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def _extract(text: str, pattern: str, flags: int, label: str) -> str:
    matches = list(re.finditer(pattern, text, flags))
    if len(matches) != 1:
        raise VersionDrift(f"{label}: expected exactly one version field, found {len(matches)}")
    return matches[0].group(2)


def _replace(text: str, pattern: str, flags: int, new: str, label: str) -> str:
    def repl(match: re.Match[str]) -> str:
        return match.group(1) + new + match.group(3)

    updated, count = re.subn(pattern, repl, text, flags=flags)
    if count != 1:
        raise VersionDrift(f"{label}: expected exactly one version field, found {count}")
    return updated


def current_version(root: Path) -> str:
    text = _read(root / "entelechy/__init__.py")
    return _extract(text, r'^(__version__ = ")([^"]+)(")$', re.M, "entelechy/__init__.py")


def verify(root: Path, expected: str | None = None) -> str:
    version = expected or current_version(root)
    problems: list[str] = []

    for rel, pattern, flags in VERSION_LINE_SPECS:
        try:
            found = _extract(_read(root / rel), pattern, flags, rel)
            if found != version:
                problems.append(f"{rel}: {found} != {version}")
        except VersionDrift as exc:
            problems.append(str(exc))

    for rel, header_pattern, root_pattern in LOCK_SPECS:
        try:
            text = _read(root / rel)
            for label, pattern in ((f"{rel}#header", header_pattern), (f"{rel}#root", root_pattern)):
                found = _extract(text, pattern, re.M, label)
                if found != version:
                    problems.append(f"{label}: {found} != {version}")
        except VersionDrift as exc:
            problems.append(str(exc))

    rel, pattern = CARGO_LOCK
    try:
        found = _extract(_read(root / rel), pattern, 0, f"{rel}#entelechy-desktop")
        if found != version:
            problems.append(f"{rel}#entelechy-desktop: {found} != {version}")
    except VersionDrift as exc:
        problems.append(str(exc))

    rel, template = EXT_README
    try:
        text = _read(root / rel)
        if template.format(version=version) not in text:
            problems.append(f"{rel}: missing {template.format(version=version)}")
    except VersionDrift as exc:
        problems.append(str(exc))

    for rel in LITERAL_TEST_FILES:
        try:
            text = _read(root / rel)
            if f'"{version}"' not in text:
                problems.append(f"{rel}: literal {version} not found")
        except VersionDrift as exc:
            problems.append(str(exc))
    try:
        m0 = _read(root / "tests/test_m0_w01_contracts.py")
        escaped = version.replace(".", "\\.")
        if escaped not in m0:
            problems.append(f"tests/test_m0_w01_contracts.py: escaped {escaped} not found")
    except VersionDrift:
        pass

    if problems:
        raise VersionDrift("version drift:\n  - " + "\n  - ".join(problems))
    return version


def bump(root: Path, new: str, *, dry_run: bool = False) -> list[str]:
    if not SEMVER.match(new):
        raise VersionDrift(f"invalid semver: {new}")
    old = current_version(root)
    if old == new:
        verify(root, new)
        return []
    escaped_old = old.replace(".", "\\.")
    escaped_new = new.replace(".", "\\.")
    changes: list[str] = []

    def update(rel: str, transform) -> None:
        path = root / rel
        before = _read(path)
        after = transform(before)
        if after != before:
            if not dry_run:
                _write(path, after)
            changes.append(rel)

    for rel, pattern, flags in VERSION_LINE_SPECS:
        update(rel, lambda text, p=pattern, f=flags, r=rel: _replace(text, p, f, new, r))

    for rel, header_pattern, root_pattern in LOCK_SPECS:
        def transform_lock(text: str, hp=header_pattern, rp=root_pattern, r=rel) -> str:
            text = _replace(text, hp, re.M, new, f"{r}#header")
            return _replace(text, rp, re.M, new, f"{r}#root")

        update(rel, transform_lock)

    rel, pattern = CARGO_LOCK
    update(rel, lambda text, p=pattern, r=rel: _replace(text, p, 0, new, f"{r}#entelechy-desktop"))

    rel, template = EXT_README
    old_vsix, new_vsix = template.format(version=old), template.format(version=new)

    def transform_readme(text: str, old_s=old_vsix, new_s=new_vsix, r=rel) -> str:
        if old_s not in text:
            raise VersionDrift(f"{r}: missing {old_s}")
        return text.replace(old_s, new_s)

    update(rel, transform_readme)

    def transform_literal(text: str, r: str) -> str:
        updated = text.replace(escaped_old, escaped_new).replace(old, new)
        if updated == text:
            raise VersionDrift(f"{r}: no version literal for {old} found")
        if old in updated or escaped_old in updated:
            raise VersionDrift(f"{r}: leftover {old} after replacement")
        return updated

    for rel in LITERAL_TEST_FILES:
        update(rel, lambda text, r=rel: transform_literal(text, r))

    if not dry_run:
        verify(root, new)
    return changes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bump or verify Entelechy version sync points")
    parser.add_argument("version", nargs="?", help="new version (e.g. 0.9.4)")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent.parent), help="repository root")
    parser.add_argument("--check", action="store_true", help="verify all sync points agree")
    parser.add_argument("--current", action="store_true", help="print the current canonical version")
    parser.add_argument("--dry-run", action="store_true", help="show files that would change without writing")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()

    try:
        if args.current:
            print(current_version(root))
            return 0
        if args.check:
            version = verify(root)
            print(f"version parity OK: {version}")
            return 0
        if not args.version:
            parser.error("provide a new version, or use --check / --current")
        old = current_version(root)
        changed = bump(root, args.version, dry_run=args.dry_run)
        if not changed:
            print(f"already at {args.version}; version parity OK")
            return 0
        action = "would update" if args.dry_run else "updated"
        print(f"{action} {len(changed)} file(s): {old} -> {args.version}")
        for rel in changed:
            print(f"  - {rel}")
        if not args.dry_run:
            print(f"version parity OK: {args.version}")
        return 0
    except VersionDrift as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
