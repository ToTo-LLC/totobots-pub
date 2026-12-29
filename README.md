# totobots-pub

Lightweight, open-source, pure-Python (`py3-none-any`) library of reusable agent
patterns for LLM code-execution environments. Designed to load on demand on both
**Linux CPython** and **Pyodide/WASM**, and to be consumed primarily by automatic
code generators (paired with companion skills).

## Philosophy

- **Code-generator-first:** a small, strongly typed public surface with verbose,
  agent-recoverable errors that include suggested corrective actions.
- **Sandbox-safe:** stdlib-first; no OS file locks, subprocesses, multiprocessing,
  or hardcoded HTTP clients.
- **Clean-room:** independent of `totodev-pub`; no shared implementation coupling.

## Quickstart

```bash
pip install totobots-pub
```

### Agent-recoverable errors

```python
from totobots_pub import ValidationError

try:
    raise ValidationError(
        "expected a non-empty agent id",
        context={"field": "agent_id", "value": ""},
        suggested_actions=(
            "Provide a non-empty string for agent_id.",
            "Retry the call after correcting the input.",
        ),
    )
except ValidationError as exc:
    print(exc)           # multi-line human/agent-readable form
    print(exc.to_dict()) # structured serialization for logs / tool replies
```

### Diagnostic CLI

```bash
totobots --version
totobots doctor
totobots doctor --json
totobots doctor --path /tmp
totobots scan
totobots scan path/to/partner/code --json
# or:
python -m totobots_pub doctor --json
```

### Scanning partner code for Pyodide compatibility

Use the built-in scanner before shipping generator output or partner modules into
Linux CPython / Pyodide sandboxes:

```bash
totobots scan                 # scan cwd; write .totobots-compatible.tmp on pass
totobots scan ./src --no-marker
```

```python
from totobots_pub import assert_totobots_compatible, scan_totobots_compatibility

report = scan_totobots_compatibility(".")
assert_totobots_compatible("./partner_pkg")  # raises CompatibilityError on findings
```

A successful `totobots scan` inside a git repo writes `.totobots-compatible.tmp`
(git HEAD + scan metadata). Importing `totobots_pub` emits a one-time
`UserWarning` when that marker is missing or stale for the current HEAD (silence
with `TOTOBOTS_SKIP_COMPAT_CHECK=1`).

## Roadmap of Enhancements

1. **v0.1 — Foundation, Agent-Recoverable Errors & Diagnostics** *(current)*
   Packaging, Pyodide-safe env probe, verbose structured errors, thin CLI,
   and developer compatibility scanner.
2. **v0.2 — Persistence Bootstrap, Consistency & Crude Semaphore**
   YAML-backed human-readable persistence, schema/version bootstrap, integrity
   checks, atomic lockfile / optimistic concurrency without `fcntl`.
3. **v0.3 — Lightweight FSM-Pool**
   Clean-room, low-dependency folder-backed finite-state-machine pool.
4. **v0.4 — Lazy External-Knowledge Checker**
   Pluggable fetcher protocol—no hardcoded HTTP clients—with staleness checks,
   parsing, and validation.
5. **v0.5 — Persistent User-Feedback Capture, Retention & Summary**
   YAML-backed feedback log, retention policies, and concise agent-consumable
   summaries.
6. **v0.6 — Companion Skills & Pyodide Verification**
   `skills/` guides for automatic code generators, end-to-end examples, and a
   WASM/Pyodide test harness.

Early design brainstorm for the case FSM / fleet (half-baked draft): [docs/design/case-fsm-notes.md](docs/design/case-fsm-notes.md)

## Dependency Strategy

### Why `py3-none-any` + stdlib-first + PyYAML only

Ephemeral LLM sandboxes benefit from a pure-Python wheel that installs and
imports quickly with no compiled extensions. YAML keeps on-disk state
human-readable for operators and agents. `PyYAML` is widely available and ships
prebuilt for Pyodide, so it is the sole runtime dependency beyond the standard
library (`requires-python = ">=3.11"`).

### Sandbox-safety contract

This library must remain safe to import inside restricted code-execution
environments. Do **not** introduce:

- OS file locks via `fcntl`
- `subprocess` or `multiprocessing`
- Hardcoded HTTP clients (`requests`, `httpx`, `urllib3`)

Sanity checks keep the contract enforceable via `totobots_pub.scanner`
(dogfooded by `tests/`):

- Dynamic portable stdlib allowlist: `sys.stdlib_module_names -
  PYODIDE_UNSUPPORTED_STDLIB`, plus local modules and (by default) imports
  prebuilt in the pinned Pyodide `0.29.5` manifest shipped as package data.
- Library self-tests tighten third-party imports to `yaml` and enable
  `check_raw_exceptions=True`.
- Forbidden-practice AST scan: `os` process escapes, `eval`/`exec`/`compile`,
  thread/process pools, and (when enabled) raw `Exception`/`RuntimeError`.

Future locking uses atomic lockfiles or optimistic concurrency checks. External
fetches use pluggable fetcher callables supplied by the host environment.

### PyPI distribution

Releases are built and published manually from clean release commits:

```bash
uv build
uv publish
```

Pushing to git does **not** auto-publish to PyPI.

## Development

```bash
uv venv .venv
source .venv/bin/activate
uv pip install -e ".[dev]"
pytest
ruff check src tests
mypy src
```

## License

MIT — see [LICENSE](LICENSE).
