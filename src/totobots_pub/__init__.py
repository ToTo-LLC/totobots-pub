"""totobots-pub: reusable agent patterns for LLM code-execution environments."""

from __future__ import annotations

from totobots_pub.env import EnvironmentInfo, probe_environment
from totobots_pub.errors import (
    CompatibilityError,
    ConcurrencyError,
    ConfigurationError,
    ConsistencyError,
    TotobotsError,
    ValidationError,
)
from totobots_pub.scanner import (
    CompatibilityFinding,
    CompatibilityReport,
    assert_totobots_compatible,
    find_git_repo_root,
    maybe_warn_compatibility_marker,
    scan_totobots_compatibility,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "CompatibilityError",
    "CompatibilityFinding",
    "CompatibilityReport",
    "ConcurrencyError",
    "ConfigurationError",
    "ConsistencyError",
    "EnvironmentInfo",
    "TotobotsError",
    "ValidationError",
    "assert_totobots_compatible",
    "find_git_repo_root",
    "probe_environment",
    "scan_totobots_compatibility",
]


def _run_import_nudge() -> None:
    try:
        maybe_warn_compatibility_marker()
    except Exception:
        return


_run_import_nudge()
