"""Unit tests for the diagnostic CLI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from totobots_pub import __version__
from totobots_pub.cli import main


def test_doctor_human_output(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert f"totobots-pub {__version__}" in out
    assert "python_version:" in out
    assert "runtime:" in out
    assert "pyyaml:" in out


def test_doctor_json_output(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["doctor", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert "python_version" in payload
    assert "runtime" in payload
    assert payload["pyyaml_available"] is True
    assert payload["path_checked"] is None


def test_doctor_path_check(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["doctor", "--path", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert str(tmp_path) in out
    assert "path_writable:  yes" in out


def test_doctor_json_with_path(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["doctor", "--json", "--path", str(tmp_path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["path_checked"] == str(tmp_path)
    assert payload["path_writable"] is True


def test_version_flag(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])
    assert exc_info.value.code == 0
    assert f"totobots-pub {__version__}" in capsys.readouterr().out


def test_help_when_no_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    out = capsys.readouterr().out
    assert "doctor" in out
    assert "scan" in out
