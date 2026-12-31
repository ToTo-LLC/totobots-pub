# Case FSM + case fleet — design notes (HALF-BAKED DRAFT)

> **Status: half-baked brainstorm, not a spec.** Captured 2026-12-26 (AZ) from a late-evening
> spitball between Dave Foster and the Totobots Pub assistant, then shelved for a few days.
> Many points below are leanings, not decisions. Items marked **Decided** were explicitly
> agreed; everything else is open. Re-read with fresh eyes before writing code.
> Updated 2026-12-31 with §7 (reclassify) and §8 (bulk remote operations / async op batch).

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

## 7. Reclassify — swapping FSM models while resting in a state (Decided to retain; details open)

Added 2026-12-31. `FolderBackedCase` lets a case switch to a different FSM model mid-life
(`case_reclassify_to(NewCls)`; see `case_design_patterns.md` #11 "Classifier front-door" in
`totodev-pub`). Dave wants to **retain** this: it is a simple way to fragment large FSMs or
model sub-states.

**Decided:**

- The swap happens **only while resting in a state** (e.g. `Idle`), never during a transition.
- The only built-in compatibility rule: the target model must contain a state with the
  **same name** as the case's current state.
- Case data files and core plumbing are **model-agnostic**: any model can load any other
  model's case data as long as it conforms on the current state.
- The journal records **which model was in force** for every transition.

Leanings (open):

- Case YAML stores id, current state, counters, assets, and the current model's **name**;
  model definitions live separately in a registry keyed by name.
- One call: `case.reclassify("InvoiceModel")`. Refused while a `trigger()` holds the lease.
  Missing state ⇒ agent-recoverable error listing the target model's states.
- Journal: every transition entry carries the model name (ideally plus a short hash of the
  model definition so model edits are visible). A reclassify is its own journal entry
  (from-model, to-model, at-state), not a transition.
- Atomicity: a single atomic temp-file-and-rename write of the case YAML (FBC needed a
  two-phase commit; we likely don't). A crash leaves either the old or the new model.
- Open: does reclassify reset `@DWELL` / `@FAIL` counters? (Leaning no — the case never left
  the state.) FBC forced the hand-off state to be declared initial (`[*] --> classified`) to
  satisfy reachability; consider a cleaner "entered by reclassify" marker later, but avoid
  inventing syntax for now.

## 8. Bulk remote operations — the op batch, `@ASYNC`, and `@ASYNC_DONE` (Leading design)

Added 2026-12-31. **Decided:** case models stay **sync across the board**. The main use case
that would need async is performing bulk remote operations in parallel. Options considered:

1. An optional async prefetch hook on each case (Dave's first idea): pre-performs
   high-latency, idempotent, non-state-modifying work for an upcoming transition. Rejected
   as the main mechanism: pushes async into every case author's code and only works for reads.
2. Declared read "needs" + a library-owned `pool.prefetch()`. Still a possible read-only
   optimization later.
3. **Outbox / waiting states** — chosen direction, refined into the design below.

### The design Dave liked ("the combination")

**Adoption path (Decided, 2026-12-31).** The mechanism is entirely opt-in. Simple case models ignore it and write plain sync flows. Complex models that need async start with a working sync version, then add the `@ASYNC` path later as an optimization, declared first so it has higher priority; the sync edge remains the fallback for synchronous callers.

- **Op batch ("accumulator").** Callers that permit async pass an accumulator into
  `trigger()`, e.g. `case.trigger(accumulator=batch)`. When a transition wants async work it
  enqueues it into the accumulator before returning. **No accumulator ⇒ the case is
  forbidden from using async.** Working names: `OpBatch` or `Outbox` (Dave's descriptive
  name: "async accumulator").
- **`@ASYNC` guard.** A context guard that passes only when an accumulator was passed in.
  The case implementer declares an async path by putting `@ASYNC` on an edge. It describes
  the *caller's* capability, not the case, so treat it as a special guard. **Recommendation:**
  always offer a sync sibling edge for the same event so purely synchronous callers can use
  the full lifecycle; declaration ordering makes this natural (list the `@ASYNC` edge first).
  The parser can warn when an `@ASYNC` edge has no sync sibling.
- **Async edges land in an awaiting state.** The transition must not claim the work is done
  before it has run; the result arrives later as its own event.
- **Ops are plain data, not coroutines:** e.g.
  `(case_id, op_name, args, idempotency_key, allowed_outcomes)`. Serializable, inspectable,
  code-generator friendly, re-runnable.
- **Ops return an outcome name.** The async op returns a valid transition (event) name out of
  the awaiting state, e.g. `"fetch_ok"` or `"fetch_failed"`.
- **Durable outbox.** Each enqueued op is also written to the case's persisted outbox (the
  accumulator is just a collector), and the runner saves the returned outcome there. If the
  process dies between `trigger()` and `batch.run()`, `pool.pending_ops()` can rebuild the
  batch.
- **`@ASYNC_DONE` guard on exits from the awaiting state.** Passes only when the saved outcome
  matches that edge's trigger name. Exits can therefore be **auto** edges: the guard keeps the
  case parked until the result exists (same protection manual edges would give), and after
  `batch.run()` a plain `trigger()` — from any process, including a sync caller — picks the
  matching exit. Saving the result and advancing are separate, re-runnable steps.
- **Timeout safety net.** Pair each awaiting state with a `@DWELL` timeout edge (no
  `@ASYNC_DONE`). The parser can warn about awaiting-state exits lacking either
  `@ASYNC_DONE` or a timeout guard.
- **Validation.** The runner checks the returned outcome against the awaiting state's valid
  exits; an invalid name is journaled as an agent-recoverable error and the case stays parked
  until the timeout edge.
- **Manual exits still allowed** for those who prefer them (`trigger("fetch_ok")`).
- **Leases.** Release the lease when `trigger()` returns rather than holding it while ops are
  in flight; completion triggers re-acquire and do the usual version check.
- **Sync callers inheriting an awaiting case.** Either run the pending op inline
  (`batch.run_sync()` on CPython) or wait for the timeout edge.
- **Journal** records which path (async or sync) was taken. Cost: async-capable states have
  two paths, roughly doubling tests there.

Example:

```
idle -- fetch [@ASYNC] --> awaiting_fetch
idle -- fetch --> fetched                          %% sync sibling, same event
awaiting_fetch -- fetch_ok [@ASYNC_DONE] --> fetched
awaiting_fetch -- fetch_failed [@ASYNC_DONE] --> idle
awaiting_fetch -- give_up [@DWELL>10m] --> idle    %% timeout safety net
```

```python
batch = OpBatch()                       # the "accumulator"
for case in shard:
    case.trigger(accumulator=batch)     # @ASYNC edges open only when it's passed
await batch.run()                       # runs ops concurrently, saves each outcome
for case in shard:
    case.trigger()                      # @ASYNC_DONE exits fire
```

### The Pyodide wrinkle

Pyodide runs Python on the same single JS thread that delivers network responses (`pyfetch`
wraps JS `fetch` promises), has no threads, and its asyncio loop is the JS event loop. Sync
code therefore cannot block waiting on async work (`asyncio.run()` /
`run_until_complete()` fail or would freeze the thread). Options there: top-level `await`
(most harnesses use `runPythonAsync`) — broadly available; `run_sync` via JSPI — newer
Pyodide, runtime-dependent, can't be relied on; synchronous XHR in web workers — sequential
only. Hence: `batch.run()` is natively `async`; a thin `run_sync()` wrapper uses
`asyncio.run` on CPython, `run_sync` on Pyodide when JSPI is available, otherwise raises an
agent-recoverable error telling the caller to `await batch.run()`. Everything else stays
plain sync.

## Open questions / to revisit

- Exact grammar subset and its error messages (agent-recoverable).
- Guard registry API shape; how `ctx` is passed; action/`perform` hooks (sync) and naming.
- Result object shape for `trigger()`.
- On-disk layout of a case (YAML state, history/journal, lease file, attachments).
- Shard bundle format (single YAML? zip?) and version/consistency scheme.
- Whether `@VISITS` / `@AGE` are worth it; whether to keep FolderBackedCase's implicit
  `@FAIL<1` cap on auto edges.
- What "minor performance considerations" we might add later without an async API.
- Reclassify: counter reset semantics; whether to add an "entered by reclassify" marker.
- Op batch: final name (`OpBatch` vs `Outbox`), op descriptor schema, outbox on-disk format, retry/idempotency policy.
