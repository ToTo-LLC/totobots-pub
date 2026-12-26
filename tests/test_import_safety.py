"""Allowlist import-safety check for CPython + Pyodide/WASM portability.

Only approved third-party modules, an explicit portable stdlib set, and
internal ``totobots_pub`` / relative imports may appear under ``src/totobots_pub/``.
"""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = REPO_ROOT / "src" / "totobots_pub"
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"

# Distribution names declared in pyproject.toml [project].dependencies.
APPROVED_DISTRIBUTIONS: frozenset[str] = frozenset({"pyyaml"})

# Import names corresponding to APPROVED_DISTRIBUTIONS (PyYAML -> ``yaml``).
APPROVED_THIRD_PARTY_IMPORTS: frozenset[str] = frozenset({"yaml"})

# Portable stdlib modules shared by Linux CPython 3.11+ and Pyodide/WASM.
# Sorted alphabetically. Intentionally omits non-portable / sandbox-unsafe
# modules such as: fcntl, subprocess, multiprocessing, ctypes, socket, http,
# urllib, ssl, asyncio (event-loop / browser differences), threading, etc.
APPROVED_STDLIB_IMPORTS: frozenset[str] = frozenset(
    (
        "__future__",
        "abc",
        "argparse",
        "collections",
        "contextlib",
        "dataclasses",
        "datetime",
        "enum",
        "functools",
        "hashlib",
        "importlib",
        "io",
        "itertools",
        "json",
        "logging",
        "math",
        "os",
        "pathlib",
        "platform",
        "re",
        "shutil",
        "stat",
        "string",
        "sys",
        "tempfile",
        "textwrap",
        "time",
        "typing",
        "uuid",
        "warnings",
    )
)

APPROVED_INTERNAL_ROOTS: frozenset[str] = frozenset({"totobots_pub"})

_ALLOWLIST_EXPLAIN = (
    "only approved CPython+Pyodide-safe dependencies are permitted "
    "(portable stdlib allowlist, third-party {yaml}, and internal totobots_pub imports)"
)


def _top_level_name(module: str) -> str:
    return module.split(".", 1)[0]


def _is_allowed(module: str) -> bool:
    root = _top_level_name(module)
    return (
        root in APPROVED_STDLIB_IMPORTS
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
        # Bare ``import_module`` covers ``from importlib import import_module``.
        return func.id in {"__import__", "import_module"}
    return isinstance(func, ast.Attribute) and func.attr == "import_module"


def find_unapproved_imports(
    source: str,
    *,
    filename: str = "<string>",
) -> list[str]:
    """Return ``file:line: module`` entries for imports outside the allowlist.

    Scans ``ast.Import``, ``ast.ImportFrom``, and static-string calls to
    ``importlib.import_module(...)`` / ``__import__(...)``. Relative imports
    (``from .…``) are always allowed.
    """
    tree = ast.parse(source, filename=filename)
    violations: list[str] = []

    def record(lineno: int, module: str) -> None:
        if not _is_allowed(module):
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
    violations: list[str] = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        relative = path.relative_to(REPO_ROOT).as_posix()
        source = path.read_text(encoding="utf-8")
        violations.extend(find_unapproved_imports(source, filename=relative))
    return violations


def _declared_runtime_distributions() -> set[str]:
    data = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    deps = data.get("project", {}).get("dependencies", [])
    names: set[str] = set()
    for dep in deps:
        if not isinstance(dep, str):
            continue
        # Strip extras / version markers: "pyyaml>=6.0" -> "pyyaml"
        token = dep.strip().split(";", 1)[0].strip()
        for sep in ("[", "=", "<", ">", "~", "!"):
            if sep in token:
                token = token.split(sep, 1)[0].strip()
        names.add(token.lower())
    return names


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
