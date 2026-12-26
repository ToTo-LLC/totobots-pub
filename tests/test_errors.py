"""Unit tests for agent-recoverable errors."""

from __future__ import annotations

from totobots_pub.errors import (
    ConcurrencyError,
    ConfigurationError,
    ConsistencyError,
    TotobotsError,
    ValidationError,
)


def test_totobots_error_defaults_and_str() -> None:
    err = TotobotsError(
        "something failed",
        context={"key": "value"},
        suggested_actions=("Retry the operation.", "Inspect context."),
    )
    text = str(err)
    assert "[totobots_error] something failed" in text
    assert "Context:" in text
    assert "key: 'value'" in text
    assert "Suggested actions:" in text
    assert "1. Retry the operation." in text
    assert "2. Inspect context." in text


def test_totobots_error_to_dict() -> None:
    err = ValidationError(
        "bad input",
        context={"field": "name"},
        suggested_actions=["Provide a valid name."],
    )
    payload = err.to_dict()
    assert payload == {
        "type": "ValidationError",
        "code": "validation_error",
        "message": "bad input",
        "context": {"field": "name"},
        "suggested_actions": ["Provide a valid name."],
    }


def test_subclass_default_codes() -> None:
    assert ValidationError("x").code == "validation_error"
    assert ConsistencyError("x").code == "consistency_error"
    assert ConcurrencyError("x").code == "concurrency_error"
    assert ConfigurationError("x").code == "configuration_error"


def test_code_override() -> None:
    err = ValidationError("x", code="custom_validation")
    assert err.code == "custom_validation"
    assert err.to_dict()["code"] == "custom_validation"


def test_empty_context_and_actions() -> None:
    err = TotobotsError("plain")
    assert err.context == {}
    assert err.suggested_actions == ()
    assert str(err) == "[totobots_error] plain"
    assert "Context:" not in str(err)
    assert "Suggested actions:" not in str(err)
