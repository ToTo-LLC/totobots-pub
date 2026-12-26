"""AST guards against sandbox-unsafe and non-recoverable coding practices."""

from __future__ import annotations

import ast
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = REPO_ROOT / "src" / "totobots_pub"

# Exact ``os`` APIs that escape the process / sandbox model.
_OS_FORBIDDEN_EXACT: frozenset[str] = frozenset(
    {
        "system",
        "popen",
        "fork",
        "forkpty",
        "kill",
        "killpg",
    }
)

# Dynamic code-execution builtins.
_DYNAMIC_EXEC_NAMES: frozenset[str] = frozenset({"eval", "exec", "compile"})

# Raw exceptions; library code should raise TotobotsError subclasses instead.
_RAW_EXCEPTION_NAMES: frozenset[str] = frozenset({"Exception", "RuntimeError"})

# Thread / process pool primitives.
_POOL_PRIMITIVE_NAMES: frozenset[str] = frozenset(
    {
        "Thread",
        "ProcessPoolExecutor",
        "ThreadPoolExecutor",
    }
)


def _is_forbidden_os_attr(name: str) -> bool:
    if name in _OS_FORBIDDEN_EXACT:
        return True
    # ``os.exec*`` / ``os.spawn*`` process-replacement helpers.
    return name.startswith(("execl", "execv", "spawn"))


def _call_name(func: ast.AST) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _raise_exception_name(node: ast.Raise) -> str | None:
    exc = node.exc
    if exc is None:
        return None
    if isinstance(exc, ast.Call):
        return _call_name(exc.func)
    return _call_name(exc)


def find_forbidden_practices(
    source: str,
    *,
    filename: str = "<string>",
) -> list[str]:
    """Return ``file:line: practice`` entries for forbidden coding patterns."""
    tree = ast.parse(source, filename=filename)
    parents = {
        child: parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }
    violations: list[str] = []

    def record(lineno: int, practice: str) -> None:
        violations.append(f"{filename}:{lineno}: {practice}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and isinstance(func.value, ast.Name)
                and func.value.id == "os"
                and _is_forbidden_os_attr(func.attr)
            ):
                record(node.lineno, f"os.{func.attr}(...)")
            if isinstance(func, ast.Name) and func.id in _DYNAMIC_EXEC_NAMES:
                record(node.lineno, f"{func.id}(...)")
            name = _call_name(func)
            if name in _POOL_PRIMITIVE_NAMES:
                record(node.lineno, f"{name}(...)")

        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            root = module.split(".", 1)[0]
            for alias in node.names:
                imported = alias.name
                if root == "os" and _is_forbidden_os_attr(imported):
                    record(node.lineno, f"from os import {imported}")
                if imported in _POOL_PRIMITIVE_NAMES:
                    record(node.lineno, f"from {module} import {imported}")

        elif isinstance(node, ast.Raise):
            exc_name = _raise_exception_name(node)
            if exc_name in _RAW_EXCEPTION_NAMES:
                record(node.lineno, f"raise {exc_name}")

        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            # Catch unbound references such as ``handler = os.system``.
            parent = parents.get(node)
            called = isinstance(parent, ast.Call) and parent.func is node
            if (
                isinstance(node.value, ast.Name)
                and node.value.id == "os"
                and _is_forbidden_os_attr(node.attr)
                and not called
            ):
                record(node.lineno, f"os.{node.attr}")

    return violations


def _scan_package_sources() -> list[str]:
    violations: list[str] = []
    for path in sorted(PACKAGE_ROOT.rglob("*.py")):
        relative = path.relative_to(REPO_ROOT).as_posix()
        source = path.read_text(encoding="utf-8")
        violations.extend(find_forbidden_practices(source, filename=relative))
    return violations


def test_package_has_no_forbidden_practices() -> None:
    violations = _scan_package_sources()
    assert violations == [], (
        "Forbidden coding practices found in library sources. Prefer "
        "TotobotsError subclasses and sandbox-safe APIs.\n" + "\n".join(violations)
    )


def test_reject_os_process_escapes() -> None:
    source = (
        "import os\n"
        "os.system('echo hi')\n"
        "os.popen('ls')\n"
        "os.fork()\n"
        "os.kill(1, 9)\n"
        "os.execv('/bin/true', ['true'])\n"
        "os.spawnv(1, '/bin/true', ['true'])\n"
        "from os import system, forkpty, killpg\n"
        "handler = os.system\n"
    )
    violations = find_forbidden_practices(source, filename="snippet.py")
    assert "snippet.py:2: os.system(...)" in violations
    assert "snippet.py:3: os.popen(...)" in violations
    assert "snippet.py:4: os.fork(...)" in violations
    assert "snippet.py:5: os.kill(...)" in violations
    assert "snippet.py:6: os.execv(...)" in violations
    assert "snippet.py:7: os.spawnv(...)" in violations
    assert "snippet.py:8: from os import system" in violations
    assert "snippet.py:8: from os import forkpty" in violations
    assert "snippet.py:8: from os import killpg" in violations
    assert "snippet.py:9: os.system" in violations


def test_reject_dynamic_code_execution() -> None:
    source = "eval('1')\nexec('x=1')\ncompile('1', '<s>', 'eval')\n"
    assert find_forbidden_practices(source, filename="snippet.py") == [
        "snippet.py:1: eval(...)",
        "snippet.py:2: exec(...)",
        "snippet.py:3: compile(...)",
    ]


def test_reject_raw_exceptions() -> None:
    source = (
        "raise Exception('nope')\n"
        "raise RuntimeError('nope')\n"
        "raise ValueError('ok for this guard')\n"
    )
    violations = find_forbidden_practices(source, filename="snippet.py")
    assert violations == [
        "snippet.py:1: raise Exception",
        "snippet.py:2: raise RuntimeError",
    ]


def test_reject_thread_and_pool_primitives() -> None:
    source = (
        "from threading import Thread\n"
        "from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor\n"
        "Thread()\n"
        "ProcessPoolExecutor()\n"
        "ThreadPoolExecutor()\n"
    )
    violations = find_forbidden_practices(source, filename="snippet.py")
    assert "snippet.py:1: from threading import Thread" in violations
    assert (
        "snippet.py:2: from concurrent.futures import ProcessPoolExecutor" in violations
    )
    assert (
        "snippet.py:2: from concurrent.futures import ThreadPoolExecutor" in violations
    )
    assert "snippet.py:3: Thread(...)" in violations
    assert "snippet.py:4: ProcessPoolExecutor(...)" in violations
    assert "snippet.py:5: ThreadPoolExecutor(...)" in violations
