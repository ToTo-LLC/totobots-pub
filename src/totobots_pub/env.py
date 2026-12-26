"""Sandbox-safe environment probe for CPython and Pyodide/WASM."""

from __future__ import annotations

import platform
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

RuntimeKind = Literal["cpython", "pyodide", "unknown"]


@dataclass(frozen=True, slots=True)
class EnvironmentInfo:
    """Strongly typed snapshot of the current Python runtime environment."""

    python_version: str
    platform: str
    runtime: RuntimeKind
    pyyaml_available: bool
    pyyaml_version: str | None
    path_writable: bool | None
    path_checked: str | None

    def to_dict(self) -> dict[str, Any]:
        """Serialize this probe result into a JSON-friendly dictionary."""
        return asdict(self)


def _detect_runtime() -> RuntimeKind:
    """Classify the interpreter as CPython, Pyodide, or unknown."""
    if sys.platform == "emscripten" or "pyodide" in sys.modules:
        return "pyodide"
    implementation = platform.python_implementation().lower()
    if implementation == "cpython":
        return "cpython"
    return "unknown"


def _probe_pyyaml() -> tuple[bool, str | None]:
    """Return whether PyYAML is importable and its version string."""
    try:
        import yaml
    except ImportError:
        return False, None
    version = getattr(yaml, "__version__", None)
    return True, str(version) if version is not None else None


def _check_directory_writable(path: Path) -> bool:
    """Return True if ``path`` exists as a directory and is writable."""
    if not path.exists() or not path.is_dir():
        return False
    probe = path / ".totobots_write_probe"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def probe_environment(path: str | Path | None = None) -> EnvironmentInfo:
    """Probe the current runtime without sandbox-unsafe facilities.

    This helper intentionally avoids ``fcntl``, ``subprocess``,
    ``multiprocessing``, and hardcoded HTTP clients.

    Args:
        path: Optional directory to check for writability. When omitted,
            ``path_writable`` and ``path_checked`` are ``None``.

    Returns:
        An :class:`EnvironmentInfo` describing the interpreter and tooling.
    """
    pyyaml_available, pyyaml_version = _probe_pyyaml()
    path_writable: bool | None = None
    path_checked: str | None = None
    if path is not None:
        checked = Path(path)
        path_checked = str(checked)
        path_writable = _check_directory_writable(checked)

    return EnvironmentInfo(
        python_version=platform.python_version(),
        platform=sys.platform,
        runtime=_detect_runtime(),
        pyyaml_available=pyyaml_available,
        pyyaml_version=pyyaml_version,
        path_writable=path_writable,
        path_checked=path_checked,
    )
