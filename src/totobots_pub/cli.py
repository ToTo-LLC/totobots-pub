"""Thin diagnostic CLI for totobots-pub (stdlib argparse only)."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from totobots_pub import __version__
from totobots_pub.env import probe_environment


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


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ``totobots`` console script."""
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command is None:
        parser.print_help()
        return 0

    if args.command == "doctor":
        return _run_doctor(as_json=bool(args.json), path=args.path)

    parser.error(f"unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
