# Case FSM + case fleet — design notes (HALF-BAKED DRAFT)

> **Status: half-baked brainstorm, not a spec.** Captured 2026-12-26 (AZ) from a late-evening
> spitball between Dave Foster and the Totobots Pub assistant, then shelved for a few days.
> Many points below are leanings, not decisions. Items marked **Decided** were explicitly
> agreed; everything else is open. Re-read with fresh eyes before writing code.

## Goal

A lightweight facility for managing a fleet of FSM-governed "entities", casually called
**cases** (same nomenclature as `totodev-pub`'s `FolderBackedCase`). Think "simpler little
brother of `FolderBackedCase`": pure Python, Pyodide-safe, YAML persistence, code-generator
friendly. Target milestone: probably v0.2 (alongside persistence bootstrap / consistency /
crude semaphore from the roadmap).

## 1. FSM engine — no third-party library

- The pinned Pyodide 0.29.5 manifest has **no FSM library** (`transitions`,
  `python-statemachine`, `automat`, `sismic` all absent). `FolderBackedCase` itself compiles
  to `transitions`, which we cannot depend on.
- `pydantic`/`attrs` are prebuilt but are modeling libs, not FSMs, and would break our
  `yaml`-only rule. `networkx` is prebuilt; maybe a later optional dev-time graph lint only.
- micropip could pull a pure-Python FSM lib at runtime, but needs network + a second dep.
- **Leaning:** our own small table-driven engine on stdlib `enum` + `dataclasses`.

## 2. Definition dialect — reuse FolderBackedCase's Mermaid-flavoured chains

Definitions are written in (a subset of) the `FolderBackedCase` chain DSL; the internal
representation is a table. Source of truth for the existing grammar:
`totodev-pub/src/totodev_pub/folder_backed_case_support/state_chain_parser.py`.

Concepts to keep:

| Concept | Notation (from FolderBackedCase) |
| --- | --- |
| Auto edge (may fire spontaneously when guards pass) | `a -- trig --> b` or `a --> b : trig` |
| Manual edge (must be explicitly invoked) | `a == trig ==> b` or Mermaid-safe `a --> b : == trig` |
| Multiple guards (conjunction, evaluated left-to-right) | `trig [funded, @FAIL<3]` |
| Ordering | auto candidates from a state are tried in declaration order; first passing edge fires (enables retry-then-divert: `retry [@FAIL<3]` then `divert [@FAIL>=3]`) |
| Predefined (factual) guards | `@DWELL<op><dur>` (time in source state), `@FAIL<op>N` (failed exit attempts this dwell); only `< <= > >=` |
| Method guards | bare identifier → user guard function |
| Initial / terminal | `[*] --> x` / `x --> [*]` |
| Wildcard source | `* -- t --> x` (explicit edge from a state overrules the wildcard) |
| Comments / pasted Mermaid | `%%` comments; `stateDiagram-v2` etc. header lines ignored |
| Auto self-loop safety | auto self-loop must carry a method guard |

**Decided — drop:** trigger chokes (exist for high-volume processing; overkill here) and
`~<dur>` soft timeouts.

Ideas (open): extra predefined guards `@VISITS` (times this state entered) and `@AGE`
(time since case creation). Mermaid round-trip: render `stateDiagram-v2` with the
`: == trig` manual form; parse it back.

Sketch of the internal table (open):

```python
@dataclass(frozen=True)
class Edge:
    order: int          # declaration order
    source: str         # or "*" before wildcard expansion
    trigger: str
    dest: str
    auto: bool
    guards: tuple[Guard, ...]   # method or factual, in declared order
```

Guards (open): plain **sync** callables `guard(case, ctx) -> bool` in a registry rather
than async `guard_<name>` methods bound to a class.

## 3. One way to trigger — `trigger()`

**Decided:** FolderBackedCase had two ways to fire a transition; Dave disliked that.
Ours has exactly one method:

- `case.trigger("approve")` → fire that event (manual or auto edge).
- `case.trigger()` (no event) → try the available auto transitions in declared order.

Leaning: returns a result object (edge fired, or `None` + reason such as "no matching edge"
or "guard X failed") so agents branch without parsing exceptions.

## 4. Sync core — no async/sync dual API

Why FolderBackedCase is async (broadly): a long-running manager/host driving **many cases
concurrently** in one process (`create_task`/`gather`, concurrency ceiling, chokes);
offloading slow blocking work (`run_in_executor`, async subprocess) so one case doesn't
stall neighbors; timeouts/cancellation/signalling (`wait_for`, `Event`, `Future`); and
inheriting async hooks from `transitions`' async machine.

**Decided:** build it **sync**, and do not ship both sync and async versions. Keep in mind
we may later add minor considerations for performance.

Agent-flow model: agent hydrates a case → `trigger()` → if a guard/action is slow the agent
blocks → agent proceeds. Each `trigger()` is one step and persists immediately (YAML), so
work is resumable across scripts/turns. A fleet runs sequentially unless the agent
subdivides it (see §5).

Leanings: slow external calls are a pattern ("do the call outside the FSM, then
`trigger(event, ctx=...)`") or go through the planned pluggable fetcher. Caveat: Pyodide
HTTP is natively async (`pyfetch`), so the fetcher layer may be the one place async shows up.
Parallel bulk requests: out of scope for v0.2; maybe later an optional batch-fetch helper.

## 5. Fleet subdivision across sub-agents (open, leaning yes)

Question raised: should subdividing the pool across sub-agents be a conscious capability,
while preventing two sub-agents from working the same case? Leaning **yes**, two layers:

1. **Partitioning:** `pool.partition(n)` → deterministic disjoint shards (hash of case id
   mod n). Parent hands shard k to sub-agent k. No locks needed in the happy path.
2. **Per-case lease as safety net:** model on `totodev-pub`'s `HeartbeatLease`
   (`folder_backed_case_support/heartbeat_lease.py`; filespace variant in
   `case_manager_support/manager_lease.py`): content-free-ish lease file whose **mtime is
   the valid-until time**, plus an ownership token; `acquire()` claims if absent/expired,
   throttled `heartbeat()` extends, token mismatch ⇒ ownership lost. Dead-vs-live owner is
   distinguished by watching whether the expiry advances (frozen ⇒ dead).
   - Sync adaptation (open): `trigger()` acquires → beats between guard/action → releases.
     A single slow blocking guard can't beat, so use a generous TTL plus a public
     `case.heartbeat()` for long user code. Maybe simplify takeover to "refuse fresh, take
     over expired".
   - Plus optimistic version check on save so stale writers fail loudly
     (`ConcurrencyError` with holder + expiry + suggested actions).

## 6. How this works mechanically in Pyodide (open)

Pyodide's default FS is in-memory; the **host** decides how files get in/out:

- **Copy-in / copy-out** (most LLM code sandboxes): harness writes files in, runs code,
  copies changed files back.
- **Mounted:** Node (real folder) or browser (user-picked folder / IndexedDB) — behaves like
  a local folder.
- **No FS:** host passes data in/out.

Leanings:

- Case storage sits behind one small backend (default: a folder path); library doesn't care
  which host mode.
- **Unit of copy = the whole shard** by default: `pool.export_shard(k)` → one portable bundle
  → sandbox loops `trigger()` over its cases → `import_shard` copies back only cases whose
  version changed and **rejects** any case whose version also moved on the host. Per-case
  `export_case`/`import_case` also available.
- Keep cases light (YAML state + history + small attachments); large artifacts by reference
  (path/URL) and fetched lazily.
- **Important caveat:** in copy-in/copy-out mode, leases taken inside a sandbox protect
  nothing (each sandbox has a private copy). Safety there comes from disjoint shard
  assignment by the orchestrator + version check on copy-back. Leases only help with shared
  storage. Pyodide sandboxes usually have isolated FS, so a pool there is effectively
  single-worker. Document all three host modes honestly.

## Open questions / to revisit

- Exact grammar subset and its error messages (agent-recoverable).
- Guard registry API shape; how `ctx` is passed; action/`perform` hooks (sync) and naming.
- Result object shape for `trigger()`.
- On-disk layout of a case (YAML state, history/journal, lease file, attachments).
- Shard bundle format (single YAML? zip?) and version/consistency scheme.
- Whether `@VISITS` / `@AGE` are worth it; whether to keep FolderBackedCase's implicit
  `@FAIL<1` cap on auto edges.
- What "minor performance considerations" we might add later without an async API.
