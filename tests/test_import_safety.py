"""Dogfood the public compatibility scanner for import allowlisting."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

from totobots_pub.scanner import (
    PYODIDE_UNSUPPORTED_STDLIB,
    approved_stdlib_imports,
    assert_totobots_compatible,
    load_pyodide_manifest,
    scan_source_for_tests,
    scan_totobots_compatibility,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = REPO_ROOT / "src" / "totobots_pub"
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"
REFRESH_HELPER = Path(__file__).resolve().parent / "data" / "refresh_pyodide_manifest.py"

APPROVED_DISTRIBUTIONS = frozenset({"pyyaml"})
APPROVED_THIRD_PARTY_IMPORTS = frozenset({"yaml"})


def _maybe_refresh_manifest() -> None:
    if os.environ.get("TOTOBOTS_REFRESH_PYODIDE_MANIFEST") != "1":
        return
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "_totobots_refresh_pyodide_manifest",
        REFRESH_HELPER,
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.refresh_manifest()


def _declared_runtime_distributions() -> set[str]:
    data = tomllib.loads(PYPROJECT_PATH.read_text(encoding="utf-8"))
    deps = data.get("project", {}).get("dependencies", [])
    names: set[str] = set()
    for dep in deps:
        if not isinstance(dep, str):
            continue
        token = dep.strip().split(";", 1)[0].strip()
        for sep in ("[", "=", "<", ">", "~", "!"):
            if sep in token:
                token = token.split(sep, 1)[0].strip()
        names.add(token.lower())
    return names


def test_package_imports_are_allowlisted() -> None:
    report = scan_totobots_compatibility(
        PACKAGE_ROOT,
        allowed_third_party={"yaml"},
        check_raw_exceptions=True,
    )
    import_findings = [f for f in report.findings if f.rule == "unapproved_import"]
    assert import_findings == [], (
        "Unapproved imports found (allowlist violation).\n"
        + "\n".join(f"{f.path}:{f.line}: {f.symbol}" for f in import_findings)
    )


def test_package_self_scan_passes_strict_mode() -> None:
    report = assert_totobots_compatible(
        PACKAGE_ROOT,
        allowed_third_party={"yaml"},
        check_raw_exceptions=True,
    )
    assert report.passed
    assert report.files_scanned >= 1


def test_pyproject_dependencies_match_approved_distributions() -> None:
    declared = _declared_runtime_distributions()
    assert declared == set(APPROVED_DISTRIBUTIONS)


def test_approved_third_party_present_in_pinned_pyodide_manifest() -> None:
    _maybe_refresh_manifest()
    manifest = load_pyodide_manifest()
    packages = manifest["packages"]
    assert isinstance(packages, dict)
    entry = packages["pyyaml"]
    imports = {str(name).split(".", 1)[0] for name in entry["imports"]}
    assert imports >= APPROVED_THIRD_PARTY_IMPORTS
    assert manifest["pyodide_version"] == "0.29.5"


def test_reject_unapproved_third_party_import() -> None:
    findings = scan_source_for_tests("import requests\n", filename="snippet.py")
    assert any(
        f.rule == "unapproved_import" and f.symbol == "requests" and f.line == 1
        for f in findings
    )


def test_reject_unapproved_stdlib_imports() -> None:
    findings = scan_source_for_tests(
        "import fcntl\nimport subprocess\n",
        filename="snippet.py",
    )
    symbols = {(f.line, f.symbol) for f in findings if f.rule == "unapproved_import"}
    assert (1, "fcntl") in symbols
    assert (2, "subprocess") in symbols


def test_reject_static_importlib_and_dunder_import() -> None:
    source = (
        "import importlib\n"
        "importlib.import_module('httpx')\n"
        "__import__('urllib3')\n"
    )
    findings = scan_source_for_tests(source, filename="snippet.py")
    symbols = {(f.line, f.symbol) for f in findings if f.rule == "unapproved_import"}
    assert (2, "httpx") in symbols
    assert (3, "urllib3") in symbols


def test_allow_approved_and_internal_imports() -> None:
    source = (
        "from __future__ import annotations\n"
        "import json\n"
        "import sys\n"
        "import yaml\n"
        "from totobots_pub.errors import TotobotsError\n"
        "from .env import probe_environment\n"
    )
    findings = scan_source_for_tests(source, filename="snippet.py")
    assert [f for f in findings if f.rule == "unapproved_import"] == []


def test_dynamic_stdlib_allowlist_excludes_unsupported() -> None:
    portable = approved_stdlib_imports()
    for name in ("fcntl", "subprocess", "multiprocessing", "http", "urllib"):
        assert name in PYODIDE_UNSUPPORTED_STDLIB
        assert name not in portable
    for name in ("json", "pathlib", "sys", "platform", "__future__"):
        assert name in portable
