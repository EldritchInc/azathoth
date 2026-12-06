# ADR 0159: Run Child Workflows in Their Parent's Process

- Status: Accepted
- Date: 2026-12-06

## Context

The standard composition tools, `run_workflow`, `loop_workflow` and
`map_workflow`, run each child as a separate process (ADR 0084): a process
tool that starts `python -m azathoth.cli workflow invoke` for every child.
Every child process loads Python and Azathoth, opens the database, and asks
every provider that is on which models it serves, before the child's first
step runs.

At scale that cost is most of the work. A map of 100 short items started 100
processes, each holding an interpreter and a runtime of its own, and asked
each provider for its listing 100 times. Each child also reaches only the variables its tool
grants itself (ADR 0099), so every new provider meant new grants, and a
provider the grants missed was silently out of a child's reach until 1.7.1.

What ADR 0084 needed from a separate process was never the process. It was
that a child is invoked: it runs its promoted production state, records its
own invocation and run, and gives its parent only its result. Lineage
(ADR 0104), idempotency keys (ADR 0105), the iteration and item keys of
loops and maps (ADR 0090, ADR 0106) and the depth limit are all the
engine's now, not the tool's.

## Decision

- **A fourth tool runtime, `workflow`, invokes children in the parent's
  process.** A workflow implementation runs no source. Its entrypoint names
  one of the engine's operations: `run`, `loop` or `map`. It may declare a
  timeout, and nothing else: no command, no environment grants, no content
  inputs.
- **A child is invoked exactly as `azathoth workflow invoke` would invoke
  it.** It runs its promoted production state, records its own invocation
  and run, records the lineage of the step that started it one level
  deeper, and is refused beyond 8 levels before anything is recorded. It is
  invoked under the idempotency key of its step's attempt, with the
  iteration or the item's index appended for a loop or a map, so a resumed
  parent replays the children it already ran and resumes the one it was
  running. A child another process still runs is waited for.
- **A child reads its configuration from its parent's environment.** It
  uses the same database, content store, providers and telemetry, with
  nothing to grant. The children of one root run share the models the
  providers listed for the first of them; everything else, from the child's
  production state to its tools, is read from the database for each child,
  so a child always runs the state promoted when it was invoked.
- **The standard composition tools gain a workflow implementation each,
  beside their process one.** `run`, `loop` and `map` take the inputs, give
  the outputs and report the failures of the process implementations, word
  for word, except that a failure is not quoted as a process's exit. Each
  keeps its process implementation's timeout.
- **A step that names no runtime runs its children in process.** Among a
  tool's implementations, one on the `workflow` runtime is chosen first
  when the step's requirement names none. A step that names `process` keeps
  a process for each child, as before, and one that names `workflow` always
  runs them in process.
- **A child outlives nothing.** A child still running when its time passes
  is cancelled, and its invocation stays incomplete. A map in process whose
  budget runs out cancels the children still running rather than leaving
  them to finish on their own; their invocations are resumed with their
  parent.

This amends ADR 0084, whose children were always separate processes;
ADR 0099, whose grants a child needs only in a process of its own; and
ADR 0106, whose map left children running when its budget ran out.

## Consequences

- A map over 100 items starts no process, and asks each provider for its
  models once for the whole tree of runs. A child starts in the time its
  first step takes to begin.
- A child reaches every provider its parent reaches, including one added
  after its tool was written.
- Children share their parent's interpreter. A child that crashes it, or
  exhausts its memory, takes its siblings and its parent with it; a step
  that needs a child kept apart names the `process` runtime.
- A slow operation that does not yield, such as a synchronous Python tool,
  runs on a worker thread as it always has, so siblings keep running.
- Steps that name `process`, including every example that ships with
  Azathoth, run as they did. The editor leaves the runtime empty, so steps
  written with it, before 1.8 or since, run their children in process once
  the standard tools are installed again.
- Two refusals read differently, as workflow implementations may declare a
  timeout and no source: "Only process, MCP and workflow tool
  implementations may declare a timeout." and "Tool implementations other
  than MCP and workflow ones must declare a source." The list of supported
  runtimes ends with `workflow`.
- A child in process is traced under the step that started it, in the same
  trace, with no trace context to hand on.

## Alternatives Considered

### Keep separate processes and make them cheaper

A pool of warm child processes would cut the start-up cost, but not the
memory of holding 16 interpreters, nor the grants, nor a second way for a
child's configuration to drift from its parent's.

### A child-workflow step type

ADR 0084 rejected it because it merges two lifecycles into one run. The
`workflow` runtime does not: the child is still invoked, with its own
invocation, run and evidence, and the parent's step sees only its result.

### Separate tools for in-process children

Tools such as `run_workflow_isolated` would double the standard library and
make a step's choice a choice of tool. Naming the runtime is a setting of
the step that the editor can show, and the tool stays one tool.

### In process for every step, with no way back

A child that brings down its interpreter takes its parent with it. Keeping
the process implementation keeps isolation one setting away.
