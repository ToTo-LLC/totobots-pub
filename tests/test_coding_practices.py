"""Dogfood the public compatibility scanner for forbidden coding practices."""

from __future__ import annotations

from pathlib import Path

from totobots_pub.scanner import scan_source_for_tests, scan_totobots_compatibility

PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / "totobots_pub"


def test_package_has_no_forbidden_practices() -> None:
    report = scan_totobots_compatibility(
        PACKAGE_ROOT,
        allowed_third_party={"yaml"},
        check_raw_exceptions=True,
    )
    practice_rules = {
        "os_process_escape",
        "dynamic_execution",
        "raw_exception",
        "pool_primitive",
    }
    violations = [f for f in report.findings if f.rule in practice_rules]
    assert violations == [], (
        "Forbidden coding practices found in library sources.\n"
        + "\n".join(f"{f.path}:{f.line}: {f.rule} {f.symbol}" for f in violations)
    )


def test_reject_os_process_escapes() -> None:
    source = (
        "import os\n"
        "os.system('echo hi')\n"
        "os.popen('ls')\n"
        "os.fork()\n"
        "os.kill(1, 9)\n"
        "os.execv('/bin/true', ['true'])\n"
        "os.spawnv(1, '/bin/true', ['true'])\n"
        "from os import system, forkpty, killpg\n"
        "handler = os.system\n"
    )
    findings = scan_source_for_tests(source, filename="snippet.py")
    symbols = {(f.line, f.symbol) for f in findings if f.rule == "os_process_escape"}
    assert (2, "os.system") in symbols
    assert (3, "os.popen") in symbols
    assert (4, "os.fork") in symbols
    assert (5, "os.kill") in symbols
    assert (6, "os.execv") in symbols
    assert (7, "os.spawnv") in symbols
    assert (8, "os.system") in symbols
    assert (8, "os.forkpty") in symbols
    assert (8, "os.killpg") in symbols
    assert (9, "os.system") in symbols


def test_reject_dynamic_code_execution() -> None:
    source = "eval('1')\nexec('x=1')\ncompile('1', '<s>', 'eval')\n"
    findings = scan_source_for_tests(source, filename="snippet.py")
    assert [(f.line, f.symbol) for f in findings if f.rule == "dynamic_execution"] == [
        (1, "eval"),
        (2, "exec"),
        (3, "compile"),
    ]


def test_reject_raw_exceptions() -> None:
    source = (
        "raise Exception('nope')\n"
        "raise RuntimeError('nope')\n"
        "raise ValueError('ok for this guard')\n"
    )
    findings = scan_source_for_tests(source, filename="snippet.py")
    assert [(f.line, f.symbol) for f in findings if f.rule == "raw_exception"] == [
        (1, "Exception"),
        (2, "RuntimeError"),
    ]


def test_reject_thread_and_pool_primitives() -> None:
    source = (
        "from threading import Thread\n"
        "from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor\n"
        "Thread()\n"
        "ProcessPoolExecutor()\n"
        "ThreadPoolExecutor()\n"
    )
    findings = scan_source_for_tests(source, filename="snippet.py")
    pool = {(f.line, f.symbol) for f in findings if f.rule == "pool_primitive"}
    assert (1, "Thread") in pool
    assert (2, "ProcessPoolExecutor") in pool
    assert (2, "ThreadPoolExecutor") in pool
    assert (3, "Thread") in pool
    assert (4, "ProcessPoolExecutor") in pool
    assert (5, "ThreadPoolExecutor") in pool
