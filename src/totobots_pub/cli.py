"""Thin diagnostic CLI for totobots-pub (stdlib argparse only)."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from totobots_pub import __version__
from totobots_pub.env import probe_environment
from totobots_pub.scanner import (
    COMPAT_MARKER_NAME,
    find_git_repo_root,
    gitignore_mentions_compat_marker,
    read_git_head_sha,
    scan_totobots_compatibility,
    write_compat_marker,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="totobots",
        description="Diagnostic utilities for the totobots-pub library.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"totobots-pub {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command")

    doctor = subparsers.add_parser(
        "doctor",
        help="Probe the current runtime environment.",
    )
    doctor.add_argument(
        "--json",
        action="store_true",
        help="Emit EnvironmentInfo as JSON.",
    )
    doctor.add_argument(
        "--path",
        metavar="DIR",
        help="Optional directory to check for writability.",
    )

    scan = subparsers.add_parser(
        "scan",
        help="Scan a tree for Pyodide/sandbox compatibility issues.",
    )
    scan.add_argument(
        "path",
        nargs="?",
        default=".",
        help="File or directory to scan (default: current directory).",
    )
    scan.add_argument(
        "--json",
        action="store_true",
        help="Emit CompatibilityReport as JSON.",
    )
    scan.add_argument(
        "--no-marker",
        action="store_true",
        help=f"Do not write {COMPAT_MARKER_NAME} after a clean pass.",
    )
    return parser


def _run_doctor(*, as_json: bool, path: str | None) -> int:
    info = probe_environment(path=path)
    if as_json:
        print(json.dumps(info.to_dict(), indent=2, sort_keys=True))
        return 0

    print(f"totobots-pub {__version__}")
    print(f"python_version: {info.python_version}")
    print(f"platform:       {info.platform}")
    print(f"runtime:        {info.runtime}")
    pyyaml = info.pyyaml_version if info.pyyaml_available else "unavailable"
    print(f"pyyaml:         {pyyaml}")
    if info.path_checked is not None:
        writable = "yes" if info.path_writable else "no"
        print(f"path_checked:   {info.path_checked}")
        print(f"path_writable:  {writable}")
    return 0


def _run_scan(*, path: str, as_json: bool, no_marker: bool) -> int:
    report = scan_totobots_compatibility(path)
    if as_json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    else:
        print(report.summary())

    if report.passed and not no_marker:
        repo_root = find_git_repo_root(Path(path).resolve(), max_parents=5)
        if repo_root is not None:
            head = read_git_head_sha(repo_root)
            if head is not None:
                marker = write_compat_marker(
                    repo_root,
                    git_head=head,
                    pyodide_version=report.pyodide_version,
                    files_scanned=report.files_scanned,
                )
                if not as_json:
                    print(f"wrote marker: {marker}")
                    if not gitignore_mentions_compat_marker(repo_root):
                        print(
                            f"note: add {COMPAT_MARKER_NAME} to .gitignore "
                            "so the marker is not committed."
                        )

    return 0 if report.passed else 1


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``totobots`` console script."""
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "doctor":
        return _run_doctor(as_json=bool(args.json), path=args.path)

    if args.command == "scan":
        return _run_scan(
            path=str(args.path),
            as_json=bool(args.json),
            no_marker=bool(args.no_marker),
        )

    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
