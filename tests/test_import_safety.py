"""Static AST scan guaranteeing sandbox-unsafe modules are never imported."""

from __future__ import annotations

import ast
from pathlib import Path

FORBIDDEN_MODULES = frozenset(
    {
        "fcntl",
        "subprocess",
        "multiprocessing",
        "requests",
        "httpx",
        "urllib3",
    }
)

PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / "totobots_pub"


def _imported_modules(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            names.add(node.module.split(".")[0])
    return names


def test_no_forbidden_sandbox_imports() -> None:
    violations: list[str] = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
        imported = _imported_modules(tree)
        bad = sorted(imported & FORBIDDEN_MODULES)
        for module in bad:
            violations.append(f"{path.relative_to(PACKAGE_ROOT.parent.parent)}: {module}")

    assert violations == [], "Forbidden sandbox-unsafe imports found:\n" + "\n".join(
        violations
    )
