"""Verbose, agent-recoverable error hierarchy for totobots-pub."""

from __future__ import annotations

from typing import Any


class TotobotsError(Exception):
    """Base error with structured, agent-recoverable context.

    Attributes:
        code: Stable machine-readable error code.
        message: Human-readable summary of the failure.
        context: Structured details useful for diagnosis and recovery.
        suggested_actions: Ordered corrective steps an agent or operator can take.
    """

    code: str = "totobots_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        context: dict[str, Any] | None = None,
        suggested_actions: tuple[str, ...] | list[str] | None = None,
    ) -> None:
        self.message = message
        if code is not None:
            self.code = code
        self.context: dict[str, Any] = dict(context) if context else {}
        actions = suggested_actions if suggested_actions is not None else ()
        self.suggested_actions: tuple[str, ...] = tuple(actions)
        super().__init__(self.__str__())

    def to_dict(self) -> dict[str, Any]:
        """Serialize this error into a JSON-friendly dictionary."""
        return {
            "type": type(self).__name__,
            "code": self.code,
            "message": self.message,
            "context": dict(self.context),
            "suggested_actions": list(self.suggested_actions),
        }

    def __str__(self) -> str:
        lines = [
            f"[{self.code}] {self.message}",
        ]
        if self.context:
            lines.append("Context:")
            for key, value in self.context.items():
                lines.append(f"  - {key}: {value!r}")
        if self.suggested_actions:
            lines.append("Suggested actions:")
            for index, action in enumerate(self.suggested_actions, start=1):
                lines.append(f"  {index}. {action}")
        return "\n".join(lines)


class ValidationError(TotobotsError):
    """Raised when input data fails schema or value validation."""

    code = "validation_error"


class ConsistencyError(TotobotsError):
    """Raised when persisted state fails integrity or consistency checks."""

    code = "consistency_error"


class ConcurrencyError(TotobotsError):
    """Raised when optimistic concurrency or lockfile contention is detected."""

    code = "concurrency_error"


class ConfigurationError(TotobotsError):
    """Raised when runtime configuration is missing or invalid."""

    code = "configuration_error"


class CompatibilityError(TotobotsError):
    """Raised when a Pyodide/sandbox compatibility scan reports findings."""

    code = "compatibility_error"
