# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] - 2026-12-26

### Added

- Packaging foundation: `pyproject.toml` (`setuptools` + `wheel`), `src/` layout, MIT license, `py.typed`.
- Agent-recoverable error hierarchy with structured attributes and `to_dict()` serialization.
- Sandbox-safe environment probe (`probe_environment`) for CPython and Pyodide/WASM.
- Thin diagnostic CLI: `totobots doctor`, `totobots scan`, and `totobots --version`.
- Public Pyodide/sandbox compatibility scanner (`scan_totobots_compatibility`,
  `assert_totobots_compatible`) with pinned Pyodide `0.29.5` manifest package data,
  `.totobots-compatible.tmp` marker, and import-time developer nudge.
- Unit tests dogfooding the scanner (import allowlist + forbidden practices).
- Companion skills placeholder under `skills/`.
