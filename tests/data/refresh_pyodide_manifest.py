#!/usr/bin/env python3
"""Refresh the compact pinned Pyodide package manifest shipped with totobots-pub.

Usage:
    python tests/data/refresh_pyodide_manifest.py
    TOTOBOTS_REFRESH_PYODIDE_MANIFEST=1 pytest

Normal offline ``pytest`` reads the committed package-data snapshot and does not
hit the network.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

PYODIDE_VERSION = "0.29.5"
SOURCE_URL = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE_VERSION}/full/pyodide-lock.json"
REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = REPO_ROOT / "src" / "totobots_pub" / "data" / "pyodide_manifest.json"


def refresh_manifest(*, path: Path = MANIFEST_PATH, url: str = SOURCE_URL) -> Path:
    """Download ``pyodide-lock.json`` and write a compact name→imports snapshot."""
    with urllib.request.urlopen(url, timeout=60) as response:
        payload = json.load(response)

    packages = payload.get("packages")
    if not isinstance(packages, dict):
        raise RuntimeError(f"unexpected pyodide-lock.json shape from {url}")

    compact = {
        "pyodide_version": PYODIDE_VERSION,
        "source_url": url,
        "info": payload.get("info", {}),
        "packages": {
            name: {"imports": list(meta.get("imports") or [])}
            for name, meta in sorted(packages.items())
            if isinstance(meta, dict)
        },
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(compact, indent=2) + "\n", encoding="utf-8")
    return path


def main() -> int:
    written = refresh_manifest()
    print(f"Wrote {written} from {SOURCE_URL}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
