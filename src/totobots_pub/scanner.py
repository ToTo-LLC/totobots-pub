"""Pyodide/sandbox compatibility scanner for partner and library code."""

from __future__ import annotations

import ast
import json
import os
import sys
import warnings
from collections.abc import Iterable, Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any, Final

import yaml

from totobots_pub.errors import CompatibilityError

COMPAT_MARKER_NAME: Final[str] = ".totobots-compatible.tmp"
SKIP_COMPAT_ENV: Final[str] = "TOTOBOTS_SKIP_COMPAT_CHECK"
DEFAULT_EXCLUDE_DIRS: Final[tuple[str, ...]] = (
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "build",
    "dist",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
)

# Pyodide-documented removed / non-working stdlib modules, plus socket- and
# process-dependent modules we forbid in sandbox-safe library code.
PYODIDE_UNSUPPORTED_STDLIB: Final[frozenset[str]] = frozenset(
    {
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

_OS_FORBIDDEN_EXACT: Final[frozenset[str]] = frozenset(
    {
        "system",
        "popen",
        "fork",
        "forkpty",
        "kill",
        "killpg",
    }
)
_DYNAMIC_EXEC_NAMES: Final[frozenset[str]] = frozenset({"eval", "exec", "compile"})
_RAW_EXCEPTION_NAMES: Final[frozenset[str]] = frozenset({"Exception", "RuntimeError"})
_POOL_PRIMITIVE_NAMES: Final[frozenset[str]] = frozenset(
    {
        "Thread",
        "ProcessPoolExecutor",
        "ThreadPoolExecutor",
    }
)

_INTERNAL_ROOTS: Final[frozenset[str]] = frozenset({"totobots_pub"})
_nudge_emitted: bool = False


@dataclass(frozen=True, slots=True)
class CompatibilityFinding:
    """One compatibility finding at a specific source location."""

    path: str
    line: int
    rule: str
    symbol: str
    message: str
    suggested_action: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize this finding into a JSON-friendly dictionary."""
        return asdict(self)


@dataclass(frozen=True, slots=True)
class CompatibilityReport:
    """Aggregate result of scanning a tree for Pyodide/sandbox compatibility."""

    root: str
    files_scanned: int
    findings: tuple[CompatibilityFinding, ...]
    pyodide_version: str
    passed: bool = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "passed", len(self.findings) == 0)

    def to_dict(self) -> dict[str, Any]:
        """Serialize this report into a JSON-friendly dictionary."""
        return {
            "root": self.root,
            "files_scanned": self.files_scanned,
            "findings": [finding.to_dict() for finding in self.findings],
            "pyodide_version": self.pyodide_version,
            "passed": self.passed,
        }

    def summary(self) -> str:
        """Return a human/agent-readable multi-line summary."""
        status = "PASSED" if self.passed else "FAILED"
        lines = [
            f"totobots compatibility scan: {status}",
            f"root: {self.root}",
            f"files_scanned: {self.files_scanned}",
            f"pyodide_version: {self.pyodide_version}",
            f"findings: {len(self.findings)}",
        ]
        for finding in self.findings:
            lines.append(
                f"- {finding.path}:{finding.line}: [{finding.rule}] "
                f"{finding.symbol} — {finding.message}"
            )
            lines.append(f"  suggested: {finding.suggested_action}")
        return "\n".join(lines)


def approved_stdlib_imports() -> frozenset[str]:
    """Return portable stdlib roots shared by Linux CPython and Pyodide/WASM."""
    return frozenset(sys.stdlib_module_names) - PYODIDE_UNSUPPORTED_STDLIB


def load_pyodide_manifest() -> dict[str, Any]:
    """Load the pinned Pyodide package manifest shipped with this package."""
    text = (
        resources.files("totobots_pub.data")
        .joinpath("pyodide_manifest.json")
        .read_text(encoding="utf-8")
    )
    payload = json.loads(text)
    if not isinstance(payload, dict) or "packages" not in payload:
        raise CompatibilityError(
            "pinned Pyodide manifest is malformed",
            context={"resource": "totobots_pub.data/pyodide_manifest.json"},
            suggested_actions=(
                "Reinstall totobots-pub so package data is present.",
                "Refresh the manifest with tests/data/refresh_pyodide_manifest.py.",
            ),
        )
    return payload


def pyodide_prebuilt_imports(manifest: dict[str, Any] | None = None) -> frozenset[str]:
    """Return all top-level import names prebuilt in the pinned Pyodide index."""
    payload = load_pyodide_manifest() if manifest is None else manifest
    packages = payload.get("packages", {})
    names: set[str] = set()
    if isinstance(packages, dict):
        for meta in packages.values():
            if not isinstance(meta, dict):
                continue
            for item in meta.get("imports", []) or []:
                names.add(_top_level_name(str(item)))
    return frozenset(names)


def _top_level_name(module: str) -> str:
    return module.split(".", 1)[0]


def _static_string(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _import_module_callee(func: ast.AST) -> bool:
    if isinstance(func, ast.Name):
        return func.id in {"__import__", "import_module"}
    return isinstance(func, ast.Attribute) and func.attr == "import_module"


def _is_forbidden_os_attr(name: str) -> bool:
    if name in _OS_FORBIDDEN_EXACT:
        return True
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


def _is_excluded_dir(name: str, exclude_dirs: frozenset[str]) -> bool:
    if name in exclude_dirs:
        return True
    return name.endswith(".egg-info")


def _iter_python_files(root: Path, exclude_dirs: frozenset[str]) -> Iterator[Path]:
    if root.is_file() and root.suffix == ".py":
        yield root
        return
    if not root.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [
            name for name in dirnames if not _is_excluded_dir(name, exclude_dirs)
        ]
        for filename in filenames:
            if filename.endswith(".py"):
                yield Path(dirpath) / filename


def discover_local_import_roots(root: Path) -> frozenset[str]:
    """Discover local top-level module/package names under ``root`` and ``root/src``."""
    names: set[str] = set()
    for base in (root, root / "src"):
        if not base.is_dir():
            continue
        for child in base.iterdir():
            if child.name.startswith(".") or _is_excluded_dir(
                child.name, frozenset(DEFAULT_EXCLUDE_DIRS)
            ):
                continue
            if child.is_file() and child.suffix == ".py" and child.stem != "__init__":
                names.add(child.stem)
            elif child.is_dir():
                names.add(child.name)
    return frozenset(names)


def _resolve_gitdir(repo_root: Path) -> Path | None:
    git_entry = repo_root / ".git"
    if git_entry.is_dir():
        return git_entry
    if git_entry.is_file():
        try:
            text = git_entry.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        if text.lower().startswith("gitdir:"):
            gitdir = text.split(":", 1)[1].strip()
            path = Path(gitdir)
            if not path.is_absolute():
                path = (repo_root / path).resolve()
            return path if path.exists() else None
    return None


def find_git_repo_root(
    start: Path | None = None,
    max_parents: int = 5,
) -> Path | None:
    """Locate a git repo root by walking up at most ``max_parents`` parents.

    Supports standard ``.git/`` directories and worktree/submodule ``.git`` files
    containing ``gitdir: <path>``. Stops early at the filesystem root or the
    current user's home directory. Uses pure ``pathlib`` (no subprocess).
    """
    current = (start or Path.cwd()).resolve()
    home = Path.home().resolve()
    for _ in range(max_parents + 1):
        if current == home:
            return None
        if _resolve_gitdir(current) is not None:
            return current
        parent = current.parent
        if parent == current:
            return None
        current = parent
    return None


def _read_packed_ref(gitdir: Path, ref_name: str) -> str | None:
    packed = gitdir / "packed-refs"
    if not packed.is_file():
        return None
    try:
        lines = packed.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("^"):
            continue
        parts = stripped.split()
        if len(parts) >= 2 and parts[1] == ref_name:
            return parts[0]
    return None


def read_git_head_sha(repo_root: Path) -> str | None:
    """Return the current commit SHA for ``repo_root``, or ``None`` on failure."""
    gitdir = _resolve_gitdir(repo_root)
    if gitdir is None:
        return None
    head_path = gitdir / "HEAD"
    try:
        head_text = head_path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if head_text.startswith("ref:"):
        ref_name = head_text.split(":", 1)[1].strip()
        ref_path = gitdir / ref_name
        try:
            if ref_path.is_file():
                return ref_path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return _read_packed_ref(gitdir, ref_name)
    return head_text or None


def compat_marker_path(repo_root: Path) -> Path:
    """Return the path of the compatibility marker for ``repo_root``."""
    return repo_root / COMPAT_MARKER_NAME


def write_compat_marker(
    repo_root: Path,
    *,
    git_head: str,
    pyodide_version: str,
    files_scanned: int,
) -> Path:
    """Write ``.totobots-compatible.tmp`` for a successful scan."""
    payload = {
        "git_head": git_head,
        "scanned_at": datetime.now(UTC).isoformat(),
        "pyodide_version": pyodide_version,
        "files_scanned": files_scanned,
        "passed": True,
    }
    path = compat_marker_path(repo_root)
    path.write_text(
        yaml.safe_dump(payload, sort_keys=False, default_flow_style=False),
        encoding="utf-8",
    )
    return path


def read_compat_marker(repo_root: Path) -> dict[str, Any] | None:
    """Read and parse the compatibility marker, or ``None`` if absent/invalid."""
    path = compat_marker_path(repo_root)
    if not path.is_file():
        return None
    try:
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return None
    return loaded if isinstance(loaded, dict) else None


def gitignore_mentions_compat_marker(repo_root: Path) -> bool:
    """Return True if ``.gitignore`` already ignores the compatibility marker."""
    gitignore = repo_root / ".gitignore"
    if not gitignore.is_file():
        return False
    try:
        lines = gitignore.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    targets = {COMPAT_MARKER_NAME, f"/{COMPAT_MARKER_NAME}"}
    return any(line.strip() in targets for line in lines)


def maybe_warn_compatibility_marker(*, force: bool = False) -> bool:
    """Emit at most one import-time nudge when the compat marker is stale/missing.

    Never raises. Skipped when ``TOTOBOTS_SKIP_COMPAT_CHECK=1`` or no git repo is
    found within five parents of the current working directory.
    """
    global _nudge_emitted
    if not force and _nudge_emitted:
        return False
    if os.environ.get(SKIP_COMPAT_ENV) == "1":
        return False
    try:
        repo_root = find_git_repo_root(Path.cwd(), max_parents=5)
        if repo_root is None:
            return False
        head = read_git_head_sha(repo_root)
        if head is None:
            return False
        marker = read_compat_marker(repo_root)
        if marker is not None and marker.get("git_head") == head and marker.get("passed"):
            return False
        warnings.warn(
            "totobots-pub: no fresh .totobots-compatible.tmp for this git HEAD. "
            "Run `totobots scan` to verify Pyodide/sandbox compatibility and write "
            f"{COMPAT_MARKER_NAME}. Set {SKIP_COMPAT_ENV}=1 to silence this warning.",
            UserWarning,
            stacklevel=2,
        )
        _nudge_emitted = True
        return True
    except Exception:
        return False


def _scan_source(
    source: str,
    *,
    rel_path: str,
    allowed_imports: frozenset[str],
    check_raw_exceptions: bool,
) -> list[CompatibilityFinding]:
    try:
        tree = ast.parse(source, filename=rel_path)
    except SyntaxError as exc:
        return [
            CompatibilityFinding(
                path=rel_path,
                line=exc.lineno or 1,
                rule="syntax_error",
                symbol="<module>",
                message=f"unable to parse Python source: {exc.msg}",
                suggested_action="Fix the syntax error, then re-run `totobots scan`.",
            )
        ]

    parents = {
        child: parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }
    findings: list[CompatibilityFinding] = []

    def add(
        lineno: int,
        *,
        rule: str,
        symbol: str,
        message: str,
        suggested_action: str,
    ) -> None:
        findings.append(
            CompatibilityFinding(
                path=rel_path,
                line=lineno,
                rule=rule,
                symbol=symbol,
                message=message,
                suggested_action=suggested_action,
            )
        )

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = _top_level_name(alias.name)
                if root not in allowed_imports:
                    add(
                        node.lineno,
                        rule="unapproved_import",
                        symbol=root,
                        message="import is outside the CPython+Pyodide allowlist",
                        suggested_action=(
                            "Replace with a portable stdlib module, a Pyodide-prebuilt "
                            "package, a local module, or pass it via "
                            "extra_allowed_imports / allowed_third_party."
                        ),
                    )
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                pass
            elif node.module is not None:
                root = _top_level_name(node.module)
                if root not in allowed_imports:
                    add(
                        node.lineno,
                        rule="unapproved_import",
                        symbol=root,
                        message="import is outside the CPython+Pyodide allowlist",
                        suggested_action=(
                            "Replace with a portable stdlib module, a Pyodide-prebuilt "
                            "package, a local module, or pass it via "
                            "extra_allowed_imports / allowed_third_party."
                        ),
                    )
            module = node.module or ""
            module_root = module.split(".", 1)[0] if module else ""
            for alias in node.names:
                imported = alias.name
                if module_root == "os" and _is_forbidden_os_attr(imported):
                    add(
                        node.lineno,
                        rule="os_process_escape",
                        symbol=f"os.{imported}",
                        message="sandbox-unsafe os process/API import",
                        suggested_action=(
                            "Remove os process helpers; use pure-Python alternatives "
                            "or host-provided capabilities."
                        ),
                    )
                if imported in _POOL_PRIMITIVE_NAMES:
                    add(
                        node.lineno,
                        rule="pool_primitive",
                        symbol=imported,
                        message="thread/process pool primitive is not Pyodide-safe",
                        suggested_action=(
                            "Avoid Thread/ProcessPoolExecutor/ThreadPoolExecutor; "
                            "use sequential or host-scheduled work."
                        ),
                    )
        elif isinstance(node, ast.Call) and _import_module_callee(node.func):
            if node.args:
                imported_module = _static_string(node.args[0])
                if imported_module is not None:
                    root = _top_level_name(imported_module)
                    if root not in allowed_imports:
                        add(
                            node.lineno,
                            rule="unapproved_import",
                            symbol=root,
                            message=(
                                "dynamic import is outside the CPython+Pyodide allowlist"
                            ),
                            suggested_action=(
                                "Avoid importing sandbox-unsafe modules via "
                                "importlib.import_module / __import__."
                            ),
                        )
        elif isinstance(node, ast.Call):
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and isinstance(func.value, ast.Name)
                and func.value.id == "os"
                and _is_forbidden_os_attr(func.attr)
            ):
                add(
                    node.lineno,
                    rule="os_process_escape",
                    symbol=f"os.{func.attr}",
                    message="sandbox-unsafe os process escape",
                    suggested_action=(
                        "Remove os.system/popen/fork/exec/spawn/kill usage; "
                        "keep the library pure-Python and sandbox-safe."
                    ),
                )
            if isinstance(func, ast.Name) and func.id in _DYNAMIC_EXEC_NAMES:
                add(
                    node.lineno,
                    rule="dynamic_execution",
                    symbol=func.id,
                    message="dynamic code execution is forbidden in sandbox-safe code",
                    suggested_action=(
                        f"Remove {func.id}(...); use explicit typed APIs instead."
                    ),
                )
            name = _call_name(func)
            if name in _POOL_PRIMITIVE_NAMES:
                add(
                    node.lineno,
                    rule="pool_primitive",
                    symbol=name,
                    message="thread/process pool primitive is not Pyodide-safe",
                    suggested_action=(
                        "Avoid Thread/ProcessPoolExecutor/ThreadPoolExecutor; "
                        "use sequential or host-scheduled work."
                    ),
                )
        elif isinstance(node, ast.Raise) and check_raw_exceptions:
            exc_name = _raise_exception_name(node)
            if exc_name in _RAW_EXCEPTION_NAMES:
                add(
                    node.lineno,
                    rule="raw_exception",
                    symbol=exc_name,
                    message="raw Exception/RuntimeError lacks agent-recoverable context",
                    suggested_action=(
                        "Raise a TotobotsError subclass with code, context, and "
                        "suggested_actions instead."
                    ),
                )
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
            parent = parents.get(node)
            called = isinstance(parent, ast.Call) and parent.func is node
            if (
                isinstance(node.value, ast.Name)
                and node.value.id == "os"
                and _is_forbidden_os_attr(node.attr)
                and not called
            ):
                add(
                    node.lineno,
                    rule="os_process_escape",
                    symbol=f"os.{node.attr}",
                    message="sandbox-unsafe os process API reference",
                    suggested_action=(
                        "Do not bind or pass os process helpers; remove the reference."
                    ),
                )

    return findings


def scan_totobots_compatibility(
    path: Path | str = ".",
    *,
    allowed_third_party: Iterable[str] | None = None,
    extra_allowed_imports: Iterable[str] = (),
    exclude_dirs: Iterable[str] = DEFAULT_EXCLUDE_DIRS,
    check_raw_exceptions: bool = False,
) -> CompatibilityReport:
    """Scan ``path`` for Pyodide/sandbox-incompatible imports and practices.

    When ``allowed_third_party`` is ``None``, all import names prebuilt in the
    pinned Pyodide manifest are allowed. Pass an explicit iterable (e.g.
    ``{\"yaml\"}``) to tighten third-party imports for library self-tests.
    """
    root = Path(path).resolve()
    manifest = load_pyodide_manifest()
    pyodide_version = str(manifest.get("pyodide_version", "unknown"))
    stdlib = approved_stdlib_imports()
    local_roots = discover_local_import_roots(root if root.is_dir() else root.parent)
    if allowed_third_party is None:
        third_party = pyodide_prebuilt_imports(manifest)
    else:
        third_party = frozenset(allowed_third_party)

    allowed_imports = frozenset(
        set(stdlib)
        | set(third_party)
        | set(extra_allowed_imports)
        | set(_INTERNAL_ROOTS)
        | set(local_roots)
    )
    excluded = frozenset(exclude_dirs)
    findings: list[CompatibilityFinding] = []
    files = list(_iter_python_files(root, excluded))
    for file_path in files:
        try:
            rel = str(file_path.relative_to(root if root.is_dir() else root.parent))
        except ValueError:
            rel = str(file_path)
        source = file_path.read_text(encoding="utf-8")
        findings.extend(
            _scan_source(
                source,
                rel_path=rel,
                allowed_imports=allowed_imports,
                check_raw_exceptions=check_raw_exceptions,
            )
        )

    return CompatibilityReport(
        root=str(root),
        files_scanned=len(files),
        findings=tuple(findings),
        pyodide_version=pyodide_version,
    )


def assert_totobots_compatible(
    path: Path | str = ".",
    *,
    allowed_third_party: Iterable[str] | None = None,
    extra_allowed_imports: Iterable[str] = (),
    exclude_dirs: Iterable[str] = DEFAULT_EXCLUDE_DIRS,
    check_raw_exceptions: bool = False,
) -> CompatibilityReport:
    """Scan ``path`` and raise :class:`CompatibilityError` when findings exist."""
    report = scan_totobots_compatibility(
        path,
        allowed_third_party=allowed_third_party,
        extra_allowed_imports=extra_allowed_imports,
        exclude_dirs=exclude_dirs,
        check_raw_exceptions=check_raw_exceptions,
    )
    if report.passed:
        return report

    locations = [f"{item.path}:{item.line}" for item in report.findings]
    suggestions = tuple(
        dict.fromkeys(item.suggested_action for item in report.findings)
    )
    raise CompatibilityError(
        "totobots compatibility scan reported findings",
        context={
            "root": report.root,
            "files_scanned": report.files_scanned,
            "pyodide_version": report.pyodide_version,
            "finding_count": len(report.findings),
            "locations": locations,
            "summary": report.summary(),
        },
        suggested_actions=suggestions
        or (
            "Run `totobots scan` and resolve each file:line finding.",
            "Prefer portable stdlib, Pyodide-prebuilt packages, and TotobotsError.",
        ),
    )


def scan_source_for_tests(
    source: str,
    *,
    filename: str = "<string>",
    allowed_third_party: Iterable[str] | None = ("yaml",),
    extra_allowed_imports: Iterable[str] = (),
    local_roots: Iterable[str] = (),
    check_raw_exceptions: bool = True,
) -> list[CompatibilityFinding]:
    """Scan a synthetic source string (used by unit tests)."""
    manifest = load_pyodide_manifest()
    stdlib = approved_stdlib_imports()
    if allowed_third_party is None:
        third_party: frozenset[str] = pyodide_prebuilt_imports(manifest)
    else:
        third_party = frozenset(allowed_third_party)
    allowed = frozenset(
        set(stdlib)
        | set(third_party)
        | set(extra_allowed_imports)
        | set(_INTERNAL_ROOTS)
        | set(local_roots)
    )
    return _scan_source(
        source,
        rel_path=filename,
        allowed_imports=allowed,
        check_raw_exceptions=check_raw_exceptions,
    )


__all__ = [
    "COMPAT_MARKER_NAME",
    "DEFAULT_EXCLUDE_DIRS",
    "PYODIDE_UNSUPPORTED_STDLIB",
    "SKIP_COMPAT_ENV",
    "CompatibilityFinding",
    "CompatibilityReport",
    "approved_stdlib_imports",
    "assert_totobots_compatible",
    "compat_marker_path",
    "discover_local_import_roots",
    "find_git_repo_root",
    "gitignore_mentions_compat_marker",
    "load_pyodide_manifest",
    "maybe_warn_compatibility_marker",
    "pyodide_prebuilt_imports",
    "read_compat_marker",
    "read_git_head_sha",
    "scan_source_for_tests",
    "scan_totobots_compatibility",
    "write_compat_marker",
]
