"""Allowlist import-safety check for CPython + Pyodide/WASM portability.

Portable stdlib is computed dynamically as
``sys.stdlib_module_names - PYODIDE_UNSUPPORTED_STDLIB``. Third-party deps must
be approved, listed in ``pyproject.toml``, and present in the pinned Pyodide
manifest (unless listed in ``APPROVED_PURE_PYTHON_OVERRIDES``).
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import sys
import tomllib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = REPO_ROOT / "src" / "totobots_pub"
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"
DATA_DIR = Path(__file__).resolve().parent / "data"
MANIFEST_PATH = DATA_DIR / "pyodide_manifest.json"
REFRESH_HELPER = DATA_DIR / "refresh_pyodide_manifest.py"

# Distribution name -> allowed import roots (PyYAML publishes as ``yaml``).
APPROVED_THIRD_PARTY: dict[str, frozenset[str]] = {
    "pyyaml": frozenset({"yaml"}),
}
APPROVED_DISTRIBUTIONS: frozenset[str] = frozenset(APPROVED_THIRD_PARTY)
APPROVED_THIRD_PARTY_IMPORTS: frozenset[str] = frozenset().union(
    *APPROVED_THIRD_PARTY.values()
)

# Future pure-Python ``py3-none-any`` exceptions not shipped in Pyodide's index.
APPROVED_PURE_PYTHON_OVERRIDES: frozenset[str] = frozenset()

APPROVED_INTERNAL_ROOTS: frozenset[str] = frozenset({"totobots_pub"})

# Pyodide-documented removed / non-working stdlib modules, plus socket- and
# process-dependent modules we forbid in sandbox-safe library code.
PYODIDE_UNSUPPORTED_STDLIB: frozenset[str] = frozenset(
    {
        # Documented removed / non-working under Pyodide/WASM
        "fcntl",
        "multiprocessing",
        "subprocess",
        "threading",
        "socket",
        "ssl",
        "curses",
        "dbm",
        "ensurepip",
        "grp",
        "idlelib",
        "msvcrt",
        "pwd",
        "resource",
        "syslog",
        "termios",
        "tkinter",
        "turtle",
        "turtledemo",
        "venv",
        "winreg",
        "winsound",
        # Socket- / process-dependent stdlib we also forbid
        "http",
        "urllib",
        "ftplib",
        "smtplib",
        "poplib",
        "imaplib",
        "xmlrpc",
        "concurrent",
        "selectors",
        "select",
        "signal",
    }
)


def approved_stdlib_imports() -> frozenset[str]:
    """Return portable stdlib roots shared by Linux CPython and Pyodide/WASM."""
    return frozenset(sys.stdlib_module_names) - PYODIDE_UNSUPPORTED_STDLIB


_ALLOWLIST_EXPLAIN = (
    "only approved CPython+Pyodide-safe dependencies are permitted "
    "(dynamic portable stdlib allowlist, approved third-party imports, "
    "and internal totobots_pub imports)"
)


def _top_level_name(module: str) -> str:
    return module.split(".", 1)[0]


def _is_allowed(module: str, *, stdlib: frozenset[str]) -> bool:
    root = _top_level_name(module)
    return (
        root in stdlib
        or root in APPROVED_THIRD_PARTY_IMPORTS
        or root in APPROVED_INTERNAL_ROOTS
    )


def _static_string(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _import_module_callee(func: ast.AST) -> bool:
    """Return True if ``func`` refers to importlib.import_module or __import__."""
    if isinstance(func, ast.Name):
        return func.id in {"__import__", "import_module"}
    return isinstance(func, ast.Attribute) and func.attr == "import_module"


def find_unapproved_imports(
    source: str,
    *,
    filename: str = "<string>",
    stdlib: frozenset[str] | None = None,
) -> list[str]:
    """Return ``file:line: module`` entries for imports outside the allowlist.

    Scans ``ast.Import``, ``ast.ImportFrom``, and static-string calls to
    ``importlib.import_module(...)`` / ``__import__(...)``. Relative imports
    (``from .…``) are always allowed.
    """
    allowed_stdlib = approved_stdlib_imports() if stdlib is None else stdlib
    tree = ast.parse(source, filename=filename)
    violations: list[str] = []

    def record(lineno: int, module: str) -> None:
        if not _is_allowed(module, stdlib=allowed_stdlib):
            violations.append(f"{filename}:{lineno}: {module}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                record(node.lineno, _top_level_name(alias.name))
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                continue
            if node.module is None:
                continue
            record(node.lineno, _top_level_name(node.module))
        elif isinstance(node, ast.Call) and _import_module_callee(node.func):
            if not node.args:
                continue
            module = _static_string(node.args[0])
            if module is None:
                continue
            record(node.lineno, _top_level_name(module))

    return violations


def _scan_package_sources() -> list[str]:
    stdlib = approved_stdlib_imports()
    violations: list[str] = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        relative = path.relative_to(REPO_ROOT).as_posix()
        source = path.read_text(encoding="utf-8")
        violations.extend(
            find_unapproved_imports(source, filename=relative, stdlib=stdlib)
        )
    return violations


def _declared_runtime_distributions() -> set[str]:
    data = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    deps = data.get("project", {}).get("dependencies", [])
    names: set[str] = set()
    for dep in deps:
        if not isinstance(dep, str):
            continue
        token = dep.strip().split(";", 1)[0].strip()
        for sep in ("[", "=", "<", ">", "~", "!"):
            if sep in token:
                token = token.split(sep, 1)[0].strip()
        names.add(token.lower())
    return names


def _maybe_refresh_manifest() -> None:
    if os.environ.get("TOTOBOTS_REFRESH_PYODIDE_MANIFEST") != "1":
        return
    spec = importlib.util.spec_from_file_location(
        "_totobots_refresh_pyodide_manifest",
        REFRESH_HELPER,
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"unable to load refresh helper: {REFRESH_HELPER}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.refresh_manifest(path=MANIFEST_PATH)


def _load_pyodide_manifest() -> dict[str, Any]:
    _maybe_refresh_manifest()
    payload = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or "packages" not in payload:
        raise AssertionError(f"invalid pinned Pyodide manifest: {MANIFEST_PATH}")
    return payload


def test_package_imports_are_allowlisted() -> None:
    violations = _scan_package_sources()
    assert violations == [], (
        "Unapproved imports found (allowlist violation). "
        f"{_ALLOWLIST_EXPLAIN}.\n" + "\n".join(violations)
    )


def test_pyproject_dependencies_match_approved_distributions() -> None:
    declared = _declared_runtime_distributions()
    assert declared == set(APPROVED_DISTRIBUTIONS), (
        "pyproject.toml [project].dependencies drifted from the approved "
        f"distribution set {sorted(APPROVED_DISTRIBUTIONS)!r}; "
        f"found {sorted(declared)!r}. Packaging and import allowlists must stay aligned."
    )


def test_approved_third_party_present_in_pinned_pyodide_manifest() -> None:
    manifest = _load_pyodide_manifest()
    packages = manifest["packages"]
    assert isinstance(packages, dict)

    missing: list[str] = []
    import_mismatches: list[str] = []
    for distribution, import_names in sorted(APPROVED_THIRD_PARTY.items()):
        if distribution in APPROVED_PURE_PYTHON_OVERRIDES:
            continue
        entry = packages.get(distribution)
        if entry is None:
            missing.append(distribution)
            continue
        manifest_imports = {
            _top_level_name(str(name)) for name in entry.get("imports", [])
        }
        unexpected = set(import_names) - manifest_imports
        if unexpected:
            import_mismatches.append(
                f"{distribution}: approved imports {sorted(import_names)!r} "
                f"not covered by manifest imports {sorted(manifest_imports)!r} "
                f"(missing {sorted(unexpected)!r})"
            )

    assert not missing and not import_mismatches, (
        "Approved third-party distributions must exist in the pinned Pyodide "
        f"manifest ({MANIFEST_PATH.name}, version "
        f"{manifest.get('pyodide_version')!r}) unless listed in "
        f"APPROVED_PURE_PYTHON_OVERRIDES.\n"
        + "\n".join([*(f"missing: {name}" for name in missing), *import_mismatches])
    )


def test_reject_unapproved_third_party_import() -> None:
    source = "import requests\n"
    violations = find_unapproved_imports(source, filename="snippet.py")
    assert violations == ["snippet.py:1: requests"]


def test_reject_unapproved_stdlib_imports() -> None:
    source = "import fcntl\nimport subprocess\n"
    violations = find_unapproved_imports(source, filename="snippet.py")
    assert violations == [
        "snippet.py:1: fcntl",
        "snippet.py:2: subprocess",
    ]


def test_reject_static_importlib_and_dunder_import() -> None:
    source = (
        "import importlib\n"
        "importlib.import_module('httpx')\n"
        "__import__('urllib3')\n"
    )
    violations = find_unapproved_imports(source, filename="snippet.py")
    assert violations == [
        "snippet.py:2: httpx",
        "snippet.py:3: urllib3",
    ]


def test_allow_approved_and_internal_imports() -> None:
    source = (
        "from __future__ import annotations\n"
        "import json\n"
        "import sys\n"
        "import yaml\n"
        "from totobots_pub.errors import TotobotsError\n"
        "from .env import probe_environment\n"
    )
    assert find_unapproved_imports(source, filename="snippet.py") == []


def test_dynamic_stdlib_allowlist_excludes_unsupported() -> None:
    portable = approved_stdlib_imports()
    for name in ("fcntl", "subprocess", "multiprocessing", "http", "urllib"):
        assert name not in portable
    for name in ("json", "pathlib", "sys", "platform", "__future__"):
        assert name in portable
