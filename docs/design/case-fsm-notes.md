# Case FSM + case fleet — design notes (HALF-BAKED DRAFT)

> **Status: half-baked brainstorm, not a spec.** Captured 2026-12-26 (AZ) from a late-evening
> spitball between Dave Foster and the Totobots Pub assistant, then shelved for a few days.
> Many points below are leanings, not decisions. Items marked **Decided** were explicitly
> agreed; everything else is open. Re-read with fresh eyes before writing code.
> Updated 2026-12-31 with §7 (reclassify) and §8 (bulk remote operations / async op batch)
> and §9 (FSMCasePool / SQLite pool, assets, model versions) and §10 (agent at the core:
> asks, run/agenda loop, CLI) and §11 (control plane, advice, journaling, R06).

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

## 9. `FSMCasePool` — a single SQLite pool file (Leading design; details open)

Added 2026-12-31. **Decided — shift of perspective:** `FolderBackedCase` was built for a
server-resident pool with clients adding and removing cases at will, which drove a lot of
effort into making every case a purely atomic folder with its own status files (history,
model type, …). Our expected use is a **straightforward batch processor**: the pool changes
infrequently and in controlled ways we define, and cases mostly live their whole life in the
same pool. So the state-machine representation of every case lives primarily in **one
pool-level SQLite file** (`pool.db`), and code executors can run the whole fleet (mostly) by
loading that one file. Cases can still be (de)serialized into and out of the pool, potentially
as stand-alone files.

### Names (Decided, evolving)

- Central object: **`FSMCasePool`**. Objects that live in it derive from a base class
  **`FSMCase`**. `AssetSpec` keeps its FBC name.

### Why SQLite fits

- `sqlite3` is in the pinned Pyodide 0.29.5 set (shipped as a separately loaded package;
  most harnesses auto-load it from imports) and is stdlib on CPython — no new dependency.
- One file = the whole fleet: trivial copy-in/copy-out for sandboxes; a shard export is just
  "write these rows to a new `.db`".
- Leases become rows (atomic `UPDATE … WHERE lease_until < now OR lease_owner = ?`) instead
  of mtime lockfiles.
- Transactions replace FBC's crash-atomic folder tricks: a transition, its journal row and its
  outbox op commit together. Reclassify becomes a column update plus a journal row.
- Fleet queries come for free (cases awaiting async, stuck past `@DWELL`, counts by state).

### Rough schema (open)

- `models(name, def_hash, first_seen, definition_text)` — see model versions below.
- `cases(id, model_ref, state, version, created_at, entered_at, fail_count, visits,
  props_json, lease_owner, lease_until)` — each case has a **JSON property bag**; case
  creators are encouraged to keep object state data there (suggested soft limit ~64 KB per
  case; larger data goes to asset files).
- `journal(seq, case_id, ts, model_ref, from_state, event, to_state, kind)` — kind =
  transition | reclassify | error.
- `outbox(op_id, case_id, op, args_json, idem_key, status, outcome)` — see §8.
- **No file index table** (Decided): the case class's asset declarations already say where to
  look; a missing/invalid file surfaces soon enough as an exception from the loader, which can
  give better error messages than our pool code would.

### Gotchas to document

1. YAML readability is lost for the working store. Offer `totobots pool dump --yaml` / `load`
   for inspection and git snapshots, and YAML as the stand-alone case export format. YAML
   remains the human-facing format; SQLite is the working store. *(Superseded 2026-12-31 by §10: YAML dropped for this family.)*
2. Journal mode: default `journal_mode=DELETE`; WAL needs shared memory + real file locks
   (fails on Pyodide's in-memory FS and network filesystems), so only allow it on local
   CPython disks.
3. Several sub-agents can share one `pool.db` on a **local** disk with a `busy_timeout`;
   SQLite locking is unreliable on NFS/SMB. Copy-in/copy-out sandboxes still use shard files +
   version checks on merge-back.
4. `json_extract` and friends depend on the SQLite build — verify in CPython and Pyodide
   before relying on them; treating props as an opaque blob always works.
5. The pool is a single point of failure: offer `pool.backup()` (SQLite backup API) and an
   integrity check in `totobots doctor`.

### Files / assets (Decided: first-class, FBC-inspired)

Document processing (PDFs, data files, …) is a major use case, so files get really good
support — but **no pool-level "derived file" facility** (Decided: not useful enough, and the
concept is subtler than a generalized notation can capture).

Carry over FBC's **named assets** (`asset_aliases` / `AssetSpec` in
`totodev-pub/src/totodev_pub/folder_backed_case_support/asset_schema.py`):

```python
assets = {
    "invoice": AssetSpec("invoice.pdf", loader=Path, trust_states={"received", "parsed"}),
    "pages":   AssetSpec("pages/*.png", many=True, loader=Path, trust_states={"split"}),
}
```

- `relative_path`: an exact path, or a glob when `many=True` (load returns a list).
- `loader`: `Path` or any callable (no pydantic dependency).
- `trust_states`: the states in which the asset is **guaranteed accessible** — attempts to
  work with it there should not hit "file does not exist / file is invalid" errors.
- Files live under `pool_files/<case_id>/` next to `pool.db`.
- **Reads are gated:** `case.load_asset()` raises an agent-recoverable error when the current
  state is not in `trust_states` (FBC's guidance stands: do not widen `trust_states` just to
  read an asset inside the step that produces it).
- **Writes are never gated** (`case.asset_path()`); ungated reads
  (`case.load_asset_ungated()`) serve read-modify-write work.
- **Entry check is opt-in, not default** (Decided): FBC loads every asset trusted in a newly
  entered state to prove it loads. That would perform badly on every transition in our use
  case, so it is a **development / diagnostic mode** only.
- **Dropped (Decided): FBC's `keep` concept** and its end-of-life purge. Data cleanup is not
  something this library addresses.
- Shard bundles include each case's asset files (possible later "by reference" mode via the
  fetcher for very large document sets).

### Model versions (Decided)

- The pool's `models` table is the **functional source of truth** for each FSM model.
- Models are keyed so two cases can share a model **name** yet use different models: the key
  is `(name, def_hash)`, where `def_hash` is a short hash of the normalized chain definition
  (not module mtime/size, which change on copy/checkout and on unrelated edits). Module path
  and module hash may be stored as diagnostic metadata.
- Versions are labeled with the **datetime the new definition was first detected** (e.g.
  `InvoiceModel@2026-12-31T16:48Z`), not sequential numbers.
- When a new model name or changed definition is found at startup, its FSM model is written to
  `pool.db`; new instances use the newest definition for that name; existing cases stay pinned
  to the definition they were created under.
- Most changes will be simple upgrades of an existing model; the FSM changing underneath
  running cases should be extremely uncommon.
- **Migration** (`migrate()`, built on reclassify): moves cases on an older definition whose
  current state exists in the new one, journaling each move; reports the rest.
- Catch: the DB preserves an old FSM's shape, but guards/actions are code in the current
  module. When a case is loaded or triggered, verify that the guard/action names its pinned
  model uses still exist; otherwise raise an agent-recoverable error suggesting migration.

### Lazily loaded support modules (Decided)

- Migration logic and its diagnostics live in a **separate module** (e.g.
  `totobots_pub.case_migrate`), imported only when needed — many runs never migrate.
- **`pool_vacuum()`** cleans orphan models, dead case history, etc. at the database level, and
  also lives in a separate supporting module (e.g. `totobots_pub.case_maintenance`).

### Throwaway pools (Decided: a first-class, extremely common use)

Many agents will create a new `pool.db` for a run, run to completion, then abandon/delete it.
Keep that path cheap: `FSMCasePool.create(path)` with minimal setup and no maintenance logic
loaded; consider `":memory:"` for runs that never need a file.

## 10. The agent at the core — asks, the run/agenda loop, and the CLI (Leading design)

Added 2026-12-31 from thought experiment **R01** (below).

### The mindset inversion (Decided)

In `FolderBackedCase`, deterministic Python is the core of the system and LLM activity (if
any) is invoked underneath a function. In `FSMCasePool`, **the LLM / agentic harness is the
core**, and the FSM classes exist to help it **reliably enforce consistency** in its actions
and behaviors: remember where each item stands, say what is expected next, and refuse bad
input. A critical job of an `FSMCase` is therefore to **communicate expectations in a
human/LLM-friendly format** — much less detailed than an LLM prompt, but conceptually similar.

### YAML dropped for this family (Decided)

The pool is SQLite + JSON property bags. Humans will rarely consume it, and forcing it into
YAML costs more than the poor readability it would buy. (YAML remains the preference
elsewhere in the library.) `inspect` / `agenda` output is the human-friendly view. This
supersedes the YAML dump/export suggestions in §9.

### Asks — declared expectations of the agent

- Each waiting state declares one or more named **asks**: a short statement of what is
  needed, an answer type, and optional context assets, e.g.
  `Ask("Overall sentiment of the email body", Choice([...]), context=["body"])`.
- **Simple answer types** (Decided: often plenty): `Choice` (explicit multiple-choice when the
  list is finite and reasonably sized), `Text`, `Number`, `Bool`, `Date`.
- **Rich answers via pydantic — accepted, not required** (leaning): any class exposing
  `model_json_schema()` / `model_validate()` works; pydantic's native examples
  (`Field(examples=…)`, `json_schema_extra`) render straight to the agent. Optional extra
  `totobots-pub[pydantic]`; pools that don't need it never import it. (Pydantic is prebuilt in
  Pyodide but `pydantic-core` is a compiled, multi-MB, slow-to-import wheel, so it must stay
  optional to honor the dependency strategy.)
- Asks live in Python next to the states they belong to (like assets), so chain notation stays
  purely about flow and Mermaid-convertible.

### Answers and `@ANSWERED` / `@ANSWER` (Decided direction)

- **Answering is not a transition.** `pool.submit_answers({case_id: {...}})` validates each
  answer against its ask and writes it into the property bag under the ask's name; it never
  moves state (keeps `trigger()` the single way to transition).
- Exits from waiting states are **auto** edges guarded by answers:
  `awaiting_triage -- triaged [@ANSWERED(sentiment, category)] --> triaged`, and choice answers
  can route: `-- route_invoice [@ANSWER(category=invoice)] --> invoice_flow`.
- Rationale: one state often has several independent asks answered in separate batched passes;
  separating answering from advancing makes batching natural and resumable.
- `trigger(event, ctx=…)` still works for one-offs; a missing/invalid required answer moves
  nothing and the result spells out what is expected (rendered ask, choices, example).
- Symmetry with §8: agent asks and async ops are the same idea — a case waiting on someone
  outside the FSM to fulfill a declared need, satisfied by persisted data, exit guarded until
  it arrives. Possibly one shared pending-needs mechanism, guard family and status view.

### The overarching loop: run → agenda (Decided)

- `agenda = pool.run()` pursues auto steps, then answers **"What are you asking of me, the
  agent?"**: asks grouped by ask and state, pending async ops, failed/stuck cases, counts by
  state.
- `agenda.render()` is a compact LLM-readable view; `agenda.batch("sentiment", limit=5)` gives
  a ready-to-answer bundle (ask and choices stated once, case ids, context asset pointers, exact
  JSON reply shape). Submissions accept partial results with per-case errors.
- The agent repeats run → answer until the agenda is empty.
- **Fairness / starvation (open, deliberately not designed yet):** do not let one case with a
  long, slow life of auto transitions monopolize a run. "Run all auto steps to exhaustion" is
  too simple, and pure round-robin punishes models with fine-grained, fast steps. Idea to
  explore later: budget each case's turn by elapsed time rather than step count.

### Deep-dive on one case (Decided)

`pool.inspect(case_id)` / `case.explain()` shows: current state, dwell, fail/visit counts;
model name + version stamp and its chain (Mermaid); journal history (with the model in force at
each step); every exit from the current state with each guard's current pass/fail and reason
("blocked: `@ANSWERED(category)` missing"); outstanding asks with schemas/examples; props; assets
and whether each is trusted in this state. `case.can_trigger(event)` is a dry run that explains
what would happen. This gives the agent latitude to deal with very strange cases the model's
author did not anticipate.

### No `force_state()` — recovery stays inside the model (Decided)

We do **not** provide a state override. Instead, recommend a small standard set of recovery
exits in every model, including abandonment, e.g.
`* == escalate ==> needs_human` and `* == abandon ==> abandoned --> [*]`. The parser or
`doctor` can warn when a model lacks them.

### Annotations (Decided)

- `case.annotate(note, attention_states=[…])` journals the agent's observations without
  changing state.
- `attention_states`: if provided, the annotation is automatically surfaced to the agent
  whenever it is asked for something in those states; `'*'` = surfaced with every ask; empty
  = retrievable only on request (e.g. via `inspect`).
- Suggestion (open): a `resolved` flag so a handled note stops surfacing.

### CLI as a primary agent interface (Decided direction)

- The CLI may be a better way for agents to work the pool than a dynamic coding session:
  `totobots pool run`, `agenda`, `batch <ask> --limit N --json`, `answer <file.json>`,
  `inspect <id>`, `annotate <id> …`.
- **Default pool file** has a clear, distinct name — leaning `fsm_case_pool.sqlite` (assets in
  `fsm_case_pool_files/`). The CLI looks for (or creates) it in the **current directory** by
  default.
- **Light validation on open:** e.g. SQLite `PRAGMA application_id` set to a totobots constant
  and `PRAGMA user_version` = our schema version (microseconds to read). More elaborate
  validation belongs in the separately loaded support modules (doctor / maintenance).
- Friction found: `run` must import the `FSMCase` code to evaluate guards/actions. Leaning:
  store each model's module import path in the models table so the CLI can import it from the
  current directory; read-only commands (`agenda`, `inspect`) work from the DB alone.

### Thought experiment R01 — vendor support inbox (routine usage)

Scenario: an agent batch-processes new emails in a vendor support inbox (vendor invoices and
purchase-order inquiries). A scanner detects new emails; each goes through inspection,
classification, actioning, and marking complete; attachments may need parsing. A
`NewEmailCase` encodes the workflow, which mixes systematic Python steps and agentic steps
(e.g. sentiment, primary subject).

Mapping: intake via `pool.add_if_absent(NewEmailCase, key=message_id, …)`; body and
`attachments/*` as assets; code steps as auto edges; agentic steps as asks; reclassify into
`InvoiceEmailCase` / `POInquiryCase` after classification (classifier front-door); side effects
(move/label email, post to ERP, draft reply) via the outbox with idempotency keys.

Friction points found:

1. Agent input needed a first-class home → **asks** (above).
2. The agent wants to work in batches → `agenda.batch()` / `submit_answers()`.
3. The usage rhythm needs a driver → **run → agenda** loop.
4. Dedupe vs throwaway pools: if the pool is deleted after the run, "already processed" memory
   goes with it — the mailbox (label/folder) must be the source of truth, or the scenario
   needs a persistent pool. Document the choice.
5. Variable attachments (one email, three invoices): loop over the glob, or child cases. No
   parent/child concept yet — open question, first surfaced here.
6. Context size: point to asset paths rather than inlining large bodies/attachment text.
7. Poison inputs: retry via `@FAIL<3`, then divert to `needs_human`; the loop must keep going
   around them.
8. Resumability across agent turns/context limits favors persistent pools for long jobs.

Other scenarios queued: R02 crash mid-run; R03 model upgrade mid-campaign; R04 fan-out across
sub-agents; R05 Pyodide copy-in/copy-out; R07 reprocessing
after a classification bug.

## 11. Control plane, advice, journaling, and human answers (Decided unless noted)

Added 2026-12-31.

### Framing

**"The agent is the control plane"** (`FSMCasePool`) versus **"Python is the control plane"**
(`FolderBackedCase`). Suggested companion line so readers don't infer the FSM no longer
matters: *the agent is the control plane; the FSM is the guardrail.*

### `advise_agent` — advice in the trigger result

- `trigger()`'s result object carries `advice: [Advice(level, message, suggested_actions)]`,
  same style as agent-recoverable errors but nothing failed. Levels roughly `info`,
  `agent_attention`, `user_attention`.
- Raised from guards/actions, e.g.
  `self.advise("Invoice total differs from PO by more than 5%", level="user_attention",
  suggest=["Ask Dave before paying"])`.
- Advice is also **collected into the agenda** (grouped and de-duplicated: one line, many case
  ids), because during `pool.run()` the agent never sees individual trigger results.
- `self.advise(..., attention_states=[...])` writes an annotation directly so it reliably
  resurfaces later (the case does the thing the agent might forget); advice without it is a
  one-run nudge.
- **Use sparingly** (Decided): advice is primarily for activities and concerns that **cannot be
  handled inside the FSM framework**. Anything modelable belongs in the FSM — e.g. getting human
  approval is a state with an ask, not ad-hoc advice. Possible `doctor` warning for models that
  advise on most transitions.

### Case-written journal entries

- `self.note("…")` lets an `FSMCase` add short journal entries (`kind=note`, hard-capped,
  e.g. ~500 chars, truncated beyond). Replaces FBC's per-case log files for teasing out one
  object's lifecycle without digging through the application log.
- **Exceptions in `trigger()`:** caught, journaled as `kind=error` with exception type, message,
  and only the innermost frame (`file:line in function`) — **no full stack dump** — then
  re-raised. Because the transition's transaction rolls back, the error entry is written in its
  own small transaction afterwards.
- **WARNING/ERROR log mirroring into the journal: left out of this design** (Decided).

### Journaling answers

- The journal records **that** an ask was answered: which ask, who answered (agent / human /
  relayed), when. The current value lives in the property bag (source of truth).
- Human and relayed answers additionally keep the full value plus the source quote, for
  traceability.
- **No answer hash** and no base-level answer history (Decided): with the original discarded, a
  hash only says "it changed", which is rarely useful. A case that needs retention of its own
  answers makes its own provisions (e.g. in its property bag).

### Thought experiment R06 — human approval spanning days

Scenario: in the vendor inbox, an `InvoiceEmailCase` finds the invoice total doesn't match the
PO. The agent drafts a vendor reply that Dave must approve before it is sent, possibly days
later.

Mapping: state `awaiting_approval` with ask "Approve this vendor reply?",
`Choice(["approve","edit","reject"])`, context `draft_reply.txt` + `po_diff`; exits
`send [@ANSWER(decision=approve)]`, `revise [@ANSWER(decision=edit)]`,
`close [@ANSWER(decision=reject)]`, plus `remind [@DWELL>2d]`.

Friction points (open unless noted):

1. **The answerer isn't the agent.** Asks need an `answerer` field (`agent` | `human` |
   `either`). The agenda lists human asks separately ("waiting on Dave"), and
   `submit_answers` refuses an agent answer to a human ask unless marked relayed.
2. **How the human answer gets in:** typically relayed by the agent from chat —
   `submit_answers` with `relayed_by` and the human's quote, journaled in full (see above).
3. **Throwaway pools break:** a run can't finish while cases wait days. Either the pool
   persists, or waiting cases are exported and picked up later. "End a run with cases still
   waiting" should be a clean, first-class outcome.
4. **Stale answers:** if a corrected invoice arrives before approval, approving the old draft is
   wrong. Option: asks fingerprint their context assets so an answer is rejected if the context
   changed since it was asked; and/or the agent annotates with
   `attention_states=["awaiting_approval"]`.
5. **Reminders/escalation** are `@DWELL` edges, but "remind" means notifying a human — a side
   effect that goes through the outbox / the agent's notification channel.
6. **Edit loop:** `edit` returns the case to `drafting` with feedback in the property bag
   (`approval_feedback`) — a natural tie-in to the roadmap's user-feedback capability.
7. **Batching for humans:** `agenda.batch()` should also produce a human-friendly digest that
   can be answered in one message (e.g. "approve all except #4").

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
- Pool: exact schema, JSON function availability in Pyodide's SQLite, shard export format (`.db` + files bundle?).
- Assets: loader conventions for common document types; how the opt-in entry-check diagnostic mode is switched on.
- Model versions: normalization rules for `def_hash`; whether module hash is optional strict identity.
- Fairness/starvation policy for `pool.run()` (time-budgeted turns?).
- Parent/child cases (e.g. one email with several invoices).
- Whether agent asks and async ops share one pending-needs mechanism.
- Final default pool filename and CLI command set.
- Ask `answerer` field and relayed-answer provenance format.
- Context fingerprinting on asks to reject stale answers.
- Clean "end run with cases still waiting" outcome for throwaway pools.

## 12. Crash recovery, checkpoints, and model upgrades (2026-12-31)

> **Status: half-baked brainstorm, not a spec.** Same caveats as the rest of this note.

### Principle

The library provides a few primitives; recovering from a failed transition is the case
implementer's job. The agent is called in only when something peculiar happens.

### Transition markers

- Each transition request commits a `transition_started` journal row before any work; the
  commit that applies the transition writes `transition_ended`.
- `cases` carries an in-flight marker (run id, event, timestamp) set by the start commit and
  cleared by the end commit, so finding unbalanced cases is one indexed query.
- An in-flight case whose lease is stale is **interrupted**: journaled as such, and its fail
  counter is incremented (decided: same counter as `@FAIL`, no separate guard), so
  `@FAIL > 0` edges route it to recovery. If no `@FAIL` edge matches, it is parked as an
  `interrupted_transition` agenda item.
- Docs encourage implementers to write new files rather than edit in place, combined with the
  library's temp-file-then-rename `write_asset`, so a torn write leaves an orphan file, not a
  half-overwritten one. Steps that might leave corrupted files should provide `@FAIL > 0`
  handlers.

### Transaction shape

`trigger()` must not hold a SQLite transaction open while user code runs: (1) short commit for
the start marker; (2) user code with no transaction open, property-bag changes buffered;
(3) short commit applying the transition, buffered bag, end marker, and clearing checkpoints.

### Checkpoints (ephemeral)

- `self.checkpoint(pdf_gen_started=True)` writes immediately in its own tiny commit and
  survives rollback. Purpose: let steps be idempotent across crashes.
- Checkpoints are ephemeral: stored beside the in-flight marker keyed by run id, deleted in the
  commit of a successful transition. Anything meant to persist goes in the property bag (or the
  outbox for external side effects, e.g. "invoice already emailed").
- After an interruption they survive; the recovery step reads `self.recovery` (interrupted run
  id(s), their checkpoints, last journaled exception). They are cleared when the next transition
  succeeds. If recovery is itself interrupted, checkpoints accumulate per run id.
- Writing a checkpoint adds no journal row. When an interruption is detected, the interrupted
  journal row snapshots that run's checkpoints, so they become permanent only when something
  went wrong.
- If a checkpoint write fails (lock past `busy_timeout`, disk full): raise
  `CheckpointWriteError`; `trigger()` stops rather than continuing without breadcrumbs, journals
  it if possible, and raises a `user_attention` agenda item with `pool.inspect()` details.

### R02 — crash mid-run (thought experiment)

Friction points and leanings:

- Stale leases: leases carry a run id; stale-lease release on next run.
- Outbox side-effect uncertainty: distinguish `sent` from `done`; reconcile via a `check` op or
  `needs_human`; never blindly retry `sent`.
- Torn asset writes: library `write_asset` (temp + rename).
- Asset/state skew: writes must be safe to repeat (checkpoints help).
- Non-idempotent external writes go through the outbox.
- A new agent lacks memory: the agenda gets a "since last run" header.
- Pool corruption: header check (`application_id`/`user_version`) on open, `integrity_check` in
  `totobots doctor`.
- Left out of the design: mirroring Python WARNING/ERROR logs into the journal.

### R03 — model changes mid-campaign (thought experiment, open)

Setup: 400-invoice pool, 212 open; agent adds `needs_po_match` after `extracted`, renames
`rejected` to `declined`, adds required `po.json` asset.

- Detection: new definition hash creates a new version labeled with its datetime; the agenda
  header announces it with the count of open cases on old versions.
- Old-version cases: lean toward running them on their stored graph, resolving guards/actions by
  name on the current class, parking any case whose name is missing with a `model_drift` ask.
- Renames: plain reclassify refuses cases with no same-named state; migration module could accept
  a declared rename map, e.g. `migrate(pool, "InvoiceCase", renames={"rejected": "declined"})`,
  journaled per move.
- Awaiting async: resting, so reclassifiable, but saved outcome names must match an
  `@ASYNC_DONE` edge in the new model or the case is blocked.
- Skipped new steps: the migration report lists cases already past the new state; the agent
  re-routes via a manual edge or accepts (ties to R07).
- New required assets: dry run flags cases missing them before trust-state gated reads fail.
- Stale answers: R06 context fingerprint rejects answers to changed asks.
- `totobots case migrate --dry-run` prints counts: clean, needs rename, blocked, awaiting.
- Throwaway pools: finish or delete rather than migrate.
- Open questions: (a) run old-version cases on their stored graph, or refuse until migrated?
  (b) is a migration-time rename map an acceptable exception to "no `force_state()`"?

## 13. Case keys, file working sets, and Pyodide sessions (2026-12-31)

> **Status: half-baked brainstorm, not a spec.** Same caveats as the rest of this note.

### Case keys (FBC `external_id`, generalized)

- Decided: lookup only in the base classes; no uniqueness enforcement. Deliberately not
  overengineered — the classes are already complex.
- Multiple keys per case, each a non-unique `(kind, value)` string pair, e.g.
  `kind="email_msg_id"`, `kind="thread_id"`.
- Storage: `case_keys(case_id, kind, value)` with an index on `(kind, value)`.
- API: `case.add_key(kind, value)`; `pool.find(kind, value) -> list[case]` (possibly empty);
  CLI `find`.
- No `get_or_create`: pools are mostly a single controlled batch, so races are rare; docs say
  check `find()` before creating (e.g. "has a case already been created for this email?").
- Keys are written in the transition commit by default; `checkpoint`-style immediate writes are
  allowed so a case is findable even after a crash right after creation.

### `@requires_assets` — file preconditions on transitions

- Decorator on a transition method naming assets (not paths):
  `@requires_assets("invoice_pdf", "po_json")`. Inherits each asset's declared path/glob
  (`many`) and `trust_states`.
- Not a guard. Order: evaluate guards, select the edge, then check its required assets. If any
  are missing locally, the transition is **deferred**: not attempted, no fail count, no
  `transition_started` marker, no journal noise.
- Decided: guards are forbidden from accessing assets. Any asset read during guard evaluation
  raises `AssetAccessInGuardError`, an agent-recoverable error suggesting moving the needed
  value into the property bag or the check into a `@requires_assets` transition.
- Agenda gains one cross-case fetch list ("Files needed: 12 across 9 cases") plus structured
  `agenda.fetch_list()` -> (case id, asset name, relative path). The agent copies the batch in
  and runs again.
- Files the agent cannot find stay listed; after a few runs they escalate to a
  `user_attention` agenda item rather than the library inventing a failure.
- Goal: avoid dumping every object's files into the session. The session working set = files
  fetched + files produced; `export_bundle()` defaults to just that set.

### R05 — Pyodide session with copy in/out (thought experiment)

Setup: browser Pyodide sandbox receives yesterday's `fsm_case_pool.sqlite` and 40 new PDFs,
runs the pool, copies results back to the host.

- `sqlite3` is a separately loaded Pyodide package. Core `totobots_pub` must not import it; the
  case module imports lazily and fails with a recoverable error naming the fix
  (`await pyodide.loadPackage("sqlite3")` or `micropip`).
- Biggest gap: copying the db but forgetting the files. Proposed fixed layout
  `fsm_case_pool.sqlite` + sibling `fsm_case_pool.files/<case_id>/`, plus
  `pool.export_bundle()` / `FSMCasePool.import_bundle()` on stdlib `zipfile` (open question:
  make this the official format).
- No-filesystem mode: Python 3.11+ `sqlite3.Connection.serialize()`/`deserialize()` moves the
  db as bytes. Export uses this or the backup API and refuses while a transition is in flight
  (avoids a stray `-journal`).
- Leaking leases: export requires a closed pool with nothing in flight, which releases leases;
  otherwise the host would see every case as interrupted and fire false `@FAIL`s.
- Lost sessions: in copy mode the agenda shows "not exported since copy-in: N transitions".
- Copy-back clobbering: optional generation counter in the db header; import-back refuses if
  the base generation does not match; no merge (open question: include, or leave out for
  simplicity).
- No shell in Pyodide: the CLI cannot be the primary interface there; provide Python-level
  parity, e.g. `totobots_pub.cli.run(["case", "run"]) -> str`.
- No network: outbox ops accumulate; `@DWELL` timeout routes to the sync sibling edge. The
  agenda says "N pending ops, no executor configured" so it doesn't look hung.
- `@DWELL` is wall-clock: a pool resumed after sitting on disk fires its timeouts at once.
  Correct, but document it.
- Memory limits in browser MEMFS: largely addressed by the `@requires_assets` working set;
  mount mode remains a later option.
