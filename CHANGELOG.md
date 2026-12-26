# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-26

### Added

- Packaging foundation: `pyproject.toml` (`setuptools` + `wheel`), `src/` layout, MIT license, `py.typed`.
- Agent-recoverable error hierarchy with structured attributes and `to_dict()` serialization.
- Sandbox-safe environment probe (`probe_environment`) for CPython and Pyodide/WASM.
- Thin diagnostic CLI: `totobots doctor [--json] [--path DIR]` and `totobots --version`.
- Unit tests plus static AST import-safety guard against sandbox-unsafe modules.
- Companion skills placeholder under `skills/`.
