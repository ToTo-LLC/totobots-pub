"""Unit tests for the sandbox-safe environment probe."""

from __future__ import annotations

from pathlib import Path

from totobots_pub.env import EnvironmentInfo, probe_environment


def test_probe_environment_basic() -> None:
    info = probe_environment()
    assert isinstance(info, EnvironmentInfo)
    assert info.python_version
    assert info.platform
    assert info.runtime in {"cpython", "pyodide", "unknown"}
    assert info.pyyaml_available is True
    assert info.pyyaml_version is not None
    assert info.path_writable is None
    assert info.path_checked is None


def test_probe_environment_path_writable(tmp_path: Path) -> None:
    info = probe_environment(path=tmp_path)
    assert info.path_checked == str(tmp_path)
    assert info.path_writable is True


def test_probe_environment_path_missing(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist"
    info = probe_environment(path=missing)
    assert info.path_checked == str(missing)
    assert info.path_writable is False


def test_environment_info_to_dict() -> None:
    info = probe_environment()
    payload = info.to_dict()
    assert payload["python_version"] == info.python_version
    assert payload["runtime"] == info.runtime
    assert payload["pyyaml_available"] is True
    assert "path_writable" in payload
