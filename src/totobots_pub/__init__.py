"""totobots-pub: reusable agent patterns for LLM code-execution environments."""

from __future__ import annotations

from totobots_pub.env import EnvironmentInfo, probe_environment
from totobots_pub.errors import (
    ConcurrencyError,
    ConfigurationError,
    ConsistencyError,
    TotobotsError,
    ValidationError,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "ConcurrencyError",
    "ConfigurationError",
    "ConsistencyError",
    "EnvironmentInfo",
    "TotobotsError",
    "ValidationError",
    "probe_environment",
]
