"""Unit tests for the public compatibility scanner, git helpers, and markers."""

from __future__ import annotations

import json
import warnings
from pathlib import Path

import pytest
import yaml

from totobots_pub.cli import main
from totobots_pub.errors import CompatibilityError
from totobots_pub.scanner import (
    COMPAT_MARKER_NAME,
    CompatibilityReport,
    assert_totobots_compatible,
    find_git_repo_root,
    gitignore_mentions_compat_marker,
    maybe_warn_compatibility_marker,
    read_compat_marker,
    read_git_head_sha,
    scan_totobots_compatibility,
    write_compat_marker,
)


def _init_git_repo(root: Path, *, head_sha: str = "a" * 40) -> Path:
    gitdir = root / ".git"
    gitdir.mkdir(parents=True)
    (gitdir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    ref = gitdir / "refs" / "heads" / "main"
    ref.parent.mkdir(parents=True)
    ref.write_text(head_sha + "\n", encoding="utf-8")
    return root


def test_scan_totobots_compatibility_clean_tmp_tree(tmp_path: Path) -> None:
    (tmp_path / "ok.py").write_text("import json\nprint(json.dumps({}))\n", encoding="utf-8")
    report = scan_totobots_compatibility(tmp_path)
    assert isinstance(report, CompatibilityReport)
    assert report.passed
    assert report.files_scanned == 1
    assert report.pyodide_version == "0.29.5"
    assert report.to_dict()["passed"] is True


def test_scan_totobots_compatibility_reports_findings(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_text("import requests\neval('1')\n", encoding="utf-8")
    report = scan_totobots_compatibility(tmp_path, allowed_third_party={"yaml"})
    assert not report.passed
    rules = {f.rule for f in report.findings}
    assert "unapproved_import" in rules
    assert "dynamic_execution" in rules
    summary = report.summary()
    assert "FAILED" in summary
    assert "bad.py:" in summary


def test_assert_totobots_compatible_raises(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_text("import fcntl\n", encoding="utf-8")
    with pytest.raises(CompatibilityError) as exc_info:
        assert_totobots_compatible(tmp_path, allowed_third_party={"yaml"})
    err = exc_info.value
    assert err.code == "compatibility_error"
    assert "bad.py:1" in err.context["locations"]
    assert err.suggested_actions


def test_assert_totobots_compatible_passes(tmp_path: Path) -> None:
    (tmp_path / "ok.py").write_text("import sys\n", encoding="utf-8")
    report = assert_totobots_compatible(tmp_path)
    assert report.passed


def test_find_git_repo_root_standard(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "repo")
    nested = repo / "a" / "b"
    nested.mkdir(parents=True)
    assert find_git_repo_root(nested, max_parents=5) == repo.resolve()
    assert read_git_head_sha(repo) == "a" * 40


def test_find_git_repo_root_worktree_gitdir_file(tmp_path: Path) -> None:
    real_git = tmp_path / "real.git"
    real_git.mkdir()
    (real_git / "HEAD").write_text("ref: refs/heads/feature\n", encoding="utf-8")
    ref = real_git / "refs" / "heads" / "feature"
    ref.parent.mkdir(parents=True)
    ref.write_text("b" * 40 + "\n", encoding="utf-8")

    worktree = tmp_path / "worktree"
    worktree.mkdir()
    (worktree / ".git").write_text(f"gitdir: {real_git}\n", encoding="utf-8")
    assert find_git_repo_root(worktree, max_parents=5) == worktree.resolve()
    assert read_git_head_sha(worktree) == "b" * 40


def test_find_git_repo_root_respects_parent_cap(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "repo")
    deep = repo / "1" / "2" / "3" / "4" / "5" / "6"
    deep.mkdir(parents=True)
    # 6 levels below repo: with max_parents=5 we cannot climb far enough.
    assert find_git_repo_root(deep, max_parents=5) is None
    assert find_git_repo_root(deep, max_parents=6) == repo.resolve()


def test_read_git_head_sha_packed_refs_fallback(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    gitdir = repo / ".git"
    gitdir.mkdir(parents=True)
    (gitdir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (gitdir / "packed-refs").write_text(
        "# pack-refs with: peeled fully-peeled sorted\n"
        f"{'c' * 40} refs/heads/main\n",
        encoding="utf-8",
    )
    assert read_git_head_sha(repo) == "c" * 40


def test_write_and_read_compat_marker(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "repo", head_sha="d" * 40)
    path = write_compat_marker(
        repo,
        git_head="d" * 40,
        pyodide_version="0.29.5",
        files_scanned=3,
    )
    assert path.name == COMPAT_MARKER_NAME
    payload = read_compat_marker(repo)
    assert payload is not None
    assert payload["git_head"] == "d" * 40
    assert payload["passed"] is True
    assert payload["files_scanned"] == 3
    assert payload["pyodide_version"] == "0.29.5"
    assert "scanned_at" in payload


def test_gitignore_mentions_compat_marker(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    assert gitignore_mentions_compat_marker(repo) is False
    (repo / ".gitignore").write_text(f"{COMPAT_MARKER_NAME}\n", encoding="utf-8")
    assert gitignore_mentions_compat_marker(repo) is True


def test_maybe_warn_on_missing_marker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_git_repo(tmp_path / "repo")
    monkeypatch.chdir(repo)
    monkeypatch.delenv("TOTOBOTS_SKIP_COMPAT_CHECK", raising=False)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        emitted = maybe_warn_compatibility_marker(force=True)
    assert emitted is True
    assert any(issubclass(item.category, UserWarning) for item in caught)
    assert any("totobots scan" in str(item.message) for item in caught)


def test_maybe_warn_skipped_when_marker_fresh(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_git_repo(tmp_path / "repo", head_sha="e" * 40)
    write_compat_marker(
        repo,
        git_head="e" * 40,
        pyodide_version="0.29.5",
        files_scanned=1,
    )
    monkeypatch.chdir(repo)
    monkeypatch.delenv("TOTOBOTS_SKIP_COMPAT_CHECK", raising=False)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        emitted = maybe_warn_compatibility_marker(force=True)
    assert emitted is False
    assert caught == []


def test_maybe_warn_honors_skip_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_git_repo(tmp_path / "repo")
    monkeypatch.chdir(repo)
    monkeypatch.setenv("TOTOBOTS_SKIP_COMPAT_CHECK", "1")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        emitted = maybe_warn_compatibility_marker(force=True)
    assert emitted is False
    assert caught == []


def test_cli_scan_json_pass(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "ok.py").write_text("import json\n", encoding="utf-8")
    assert main(["scan", str(tmp_path), "--json", "--no-marker"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True
    assert payload["files_scanned"] == 1


def test_cli_scan_writes_marker(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo = _init_git_repo(tmp_path / "repo", head_sha="f" * 40)
    (repo / "ok.py").write_text("import sys\n", encoding="utf-8")
    assert main(["scan", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "PASSED" in out
    marker = repo / COMPAT_MARKER_NAME
    assert marker.is_file()
    data = yaml.safe_load(marker.read_text(encoding="utf-8"))
    assert data["git_head"] == "f" * 40
    assert "add .totobots-compatible.tmp to .gitignore" in out


def test_cli_scan_fails_on_findings(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "bad.py").write_text("import subprocess\n", encoding="utf-8")
    assert main(["scan", str(tmp_path), "--no-marker"]) == 1
    assert "FAILED" in capsys.readouterr().out


def test_local_modules_are_allowed(tmp_path: Path) -> None:
    (tmp_path / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("import helper\n", encoding="utf-8")
    report = scan_totobots_compatibility(tmp_path, allowed_third_party=set())
    assert report.passed
