# Workflows

`azathoth.workflows` defines the durable, executable, empirical, and production
lifecycle of an Azathoth workflow.

A workflow moves through distinct representations rather than allowing one
object to accumulate configuration, runtime state, experimental evidence, and
production authority.

```text
WorkflowSpecification
        │
        │ generation
        ▼
WorkflowCandidate
        │
        │ execution
        ▼
WorkflowRun
        │
        ├──────────────► evaluation / feedback / experiments
        │
        └──────────────► optimization
                                │
                                ▼
                         WorkflowCandidate
                                │
                                │ explicit promotion
                                ▼
                     WorkflowProductionState
                                │
                                │ production invocation
                                ▼
                           WorkflowRun
```

The separation between these representations is intentional.

## Workflow Specification

`WorkflowSpecification` is durable workflow intent.

It contains workflow metadata, an ordered collection of
`WorkflowStepSpecification` values, and an optional declared result.

A specification describes what the workflow is allowed and expected to do. It
is not itself an executable runtime instance and does not contain empirical
execution state.

Workflow specifications may be persisted through `WorkflowRepository`
implementations, including:

- `InMemoryWorkflowRepository`
- `SQLiteWorkflowRepository`

They can also be serialized and reconstructed through:

- `encode_workflow_document`
- `decode_workflow_document`

## Workflow Result

`WorkflowSpecification.result` declares which value is the workflow's answer.

It is a `WorkflowResultReference`, in one of two forms.

An explicit `WorkflowValueReference` names one producer step and one output:

```json
"result": {
  "producer_step_id": "22222222-2222-2222-2222-222222222222",
  "name": "answer"
}
```

The explicit reference is validated when the specification is constructed:

- the producer must be a step in the same workflow
- the name must be an output declared by that step

Violations fail with:

```text
Workflow result must reference a producer step in the same workflow.
Workflow result must reference an output declared by the producer step.
```

A name-only `WorkflowNamedValueReference` names the output alone, for workflows
whose answer can come from redundant producers:

```json
"result": {
  "name": "answer"
}
```

At least one step must declare an output with that name:

```text
Workflow result must name a value declared by at least one workflow step.
```

A name-only result resolves to the first step, in workflow step order, that
actually produced the value. Producers that were skipped, or that failed under
a tolerant failure policy, are passed over. Step order is chosen over
first-to-finish so the answer is reproducible.

The declared result is the single value that the rest of the lifecycle treats
as the workflow's outcome:

```text
declared result
      │
      ├── benchmark cases judge it
      ├── optimization experiments judge it
      └── promotion emits it as the production "result"
```

`workflow_result(run, reference, steps=...)` extracts the declared value from a
`WorkflowRun`. The steps are the workflow's steps in step order, which a
name-only result needs to choose among its producers.
`workflow_result_produced` reports whether any candidate producer produced it.

It fails with `WorkflowResultError` when the value was not produced, or when an
explicitly referenced step produced it more than once:

```text
Workflow result 'answer' from step <STEP_ID> was not produced.
Workflow result 'answer' from step <STEP_ID> was produced more than once.
Workflow result 'answer' was not produced by any workflow step.
```

`WorkflowCandidate.result` carries the declared result into each executable
candidate. Candidate generation copies it from the specification, and
candidates validate it against their own steps.

The domain field is optional so that workflows stored before results existed
still decode. Operations that need an answer reject a workflow without one
explicitly rather than guessing which output matters.

## Workflow Input and Output Schemas

A specification may declare the JSON Schemas of its contract (ADR 0118):

```json
"result": {"name": "summary"},
"input_schema": {"type": "object", "properties": {"ticket": {"type": "string"}}, "required": ["ticket"]},
"output_schema": {"type": "string", "maxLength": 600}
```

`input_schema` describes the value the workflow receives, the payload of its
`workflow.input.received` event after resolution, so a PDF or an image is its
content handle. `output_schema` describes the declared result, so a workflow
with one must declare a result. Each is any valid JSON Schema, in its own
`$schema` dialect or Draft 2020-12, checked when the specification is built:

```text
The workflow's input schema is not usable: <REASON>
The workflow's output schema is not usable: <REASON>
Workflow <WORKFLOW_ID> has an output schema, which describes its result, but declares no result.
```

A specification without schemas serializes without them, so its digest is
what it was. Materialization and promotion carry the schemas with the rest
of the specification, so a production state holds the ones its invocations
are checked against.

`invoke_production_workflow` checks the input against the promoted input
schema before any run starts, and `complete_production_invocation` checks
the emitted `result` against the output schema once the run has produced
it. `input_contract_failure` and `output_contract_failure` return the
`ProductionInvocationFailure` of a broken contract, `invalid_input` or
`invalid_output`, with every violation in its message and under
`VIOLATIONS_METADATA_KEY` (`violations`) in its metadata:

```text
The workflow's input does not match its input schema: <VIOLATIONS>.
The workflow's result does not match its output schema: <VIOLATIONS>.
```

A broken result's run is kept and associated with the invocation.

## Workflow Steps

A workflow is composed from `WorkflowStepSpecification` values.

Steps may be prompt-backed or tool-backed.

Prompt-backed steps carry prompting strategy configuration and model-selection
intent.

Tool-backed steps reference durable tool capability rather than embedding
process-local executable implementations.

Steps can additionally describe:

- dependencies
- input bindings
- output bindings
- conditions
- retry policy
- failure policy
- a message
- value emission
- the steps whose model it must never run on

These properties form durable workflow topology and policy.

They are distinct from execution evidence.

### Step Messages

A step may declare a `message`, what it tells whoever is watching the
workflow when it starts, and may set `emit_values` to also emit its declared
values once it succeeds:

```json
"message": "Counting words with the process tool",
"emit_values": true
```

A step without a message is silent. Only a step with a message may emit
values, and only if it declares outputs:

```text
Workflow step <STEP_ID> emits values but declares no message.
Workflow step <STEP_ID> emits values but declares no outputs.
```

Both fields are presentation only. They never change how the step executes,
is evaluated, or is optimized. A step that leaves them unset serializes
without them, so existing documents and their content digests are unchanged.
Setting a message is a content change, so it makes a new revision.

Candidate generation carries both fields onto `WorkflowCandidateStep`, for
configured and production candidates alike.

### Distinct Models

A step that asks a model may name, in `distinct_from`, the steps whose model
it must never run on
([ADR 0171](../../../docs/adrs/0171-let-a-step-run-on-a-model-other-than-the-ones-it-checks.md)),
so a check never runs on the model whose work it checks:

```json
"distinct_from": ["<DRAFT_STEP_ID>"]
```

Distinctness holds both ways: neither step runs on the other's model, and
`WorkflowSpecification.distinct_steps` names, for a step, every step it must
differ from, whichever named the other. `same_model` says whether two
identifiers name the same model: the same model asked for at another effort
is the same model (ADR 0152), while the same model served by another
provider is another, since the catalog knows no identity across providers.

A workflow is refused, saying why, when a step names itself or one step
twice, when a tool step names any, when a step names one the workflow does
not have or one that runs a tool, and when two steps that must differ name
the same fixed model:

```text
Workflow step <CHECK_STEP_ID> must run on a model other than step <DRAFT_STEP_ID>'s, but both name provider-a/writer.
```

A step naming none serializes without `distinct_from`, so existing documents
and their content digests are unchanged. Naming one is a content change.

## Candidate Generation

`WorkflowCandidate` is an executable realization of a workflow specification.

Candidate generation resolves durable workflow intent against the process-local
runtime environment.

```text
WorkflowSpecification
        +
ModelCatalog
ModelPortfolio
LanguageModelRegistry
ToolResolver
ToolImplementationResolver
        │
        ▼
WorkflowCandidate
```

`generate_workflow_candidate` performs this generation.

Candidate generation can fail explicitly with `WorkflowGenerationError` when
durable intent cannot be resolved into an executable candidate.

A candidate retains workflow identity while binding individual workflow steps
to executable strategies.

Each step runs on the first model it may use, in the order it would try
them, except that a step never runs on the model of a step it must differ
from (ADR 0171). Steps are chosen in the workflow's order, each taking the
first model no such step has taken; when that leaves a later step none, the
earlier step takes its next model instead. A workflow whose first models
already differ runs on them. When no choice gives each such step a model of
its own, generation fails, saying what each could use:

```text
No models could be chosen so that each workflow step runs on a model other than the steps it must differ from: step <DRAFT_STEP_ID> may use provider-a/writer; step <CHECK_STEP_ID> may use provider-a/writer.
```

Each `WorkflowCandidateStep` names in `passed_over` the models it preferred
to the one it runs on, and each `WorkflowStepRun` of a step that ran keeps
them, so a run says why a step ran where it did. `passed_over` lists them
for any choice; a step that took its first passed over none and records
none, so runs that passed over nothing are kept as before.

`choose_distinct` makes that choice for any options, strategies, fixed
models or identifiers, and `usable_models` says what each step could use;
production and the wiki's roles choose with it too.

This holds for every candidate generated: runs, benchmarks, experiments,
optimization's first candidate and child workflows run in process. A step
tried alone has no step to differ from.

`WorkflowCandidateSignature` provides deterministic executable candidate
identity for empirical comparison.

A candidate is not production state.

It represents one executable possibility.

## Workflow Execution

`WorkflowRunner` executes a `WorkflowCandidate`.

Execution produces a `WorkflowRun`.

```text
WorkflowCandidate
        │
        ▼
WorkflowRunner
        │
        ▼
WorkflowRun
```

`WorkflowRun` is immutable empirical evidence of what happened.

It contains `WorkflowStepRun` values describing the observed execution of each
step.

Step execution status is represented by `WorkflowStepStatus`.

Retries and terminal failures are represented through:

- `WorkflowStepAttempt`
- `WorkflowStepFailure`

Execution evidence is distinct from workflow configuration.

Running a workflow does not modify the workflow specification to reflect what
occurred.

### Concurrent Layers

The runner groups steps into dependency layers. A step's layer comes after
every step it depends on.

The eligible steps of one layer execute concurrently:

```text
layer 0:  A ──┐
          B ──┼── run together, each given what it reads
          C ──┘
                 │
                 ▼  commit A, B, C in declared order
layer 1:  D (depends on A, B, C)
```

A layer commits only after every one of its steps has finished. Commits always
follow declared step order, so the recorded `WorkflowRun` and its final
context are identical whatever order the steps finish in.

A `fail_workflow` failure does not cancel its siblings. They finish and are
recorded, then the run stops before the next layer. When several steps of one
layer fail under `fail_workflow`, the first in declared order is the failure
the run reports. Steps that are expected to fail, such as redundant producers,
use `continue`.

There is no concurrency limit inside a layer: the width of the specification
bounds it.

### What a Step Is Given

A step is given only what it reads (ADR 0161):

```text
the run's initial context          input, resolved content, sensitivity, lineage
the latest event of each type      what its strategy reads by name: context_reads
its bound inputs                   from named steps, constants, the run's context
```

A strategy declares the event types it reads from the run's context by name
as `context_reads`. A prompt or decision template reads the types its
event-field bindings name, and a tool reads only its bound inputs. A strategy
that declares nothing reads nothing by name, and one that reads an event it
did not declare does not find it. Inputs are still resolved from the run's
context as the layer began, so an input bound to an event of the run's
context needs no declaration.

The step's evidence records exactly what it was given. Its events are still
committed to the run's context, so the run's final context is its start and
every step's events, in declared order.

### Memory a Step Reads

A step whose template renders its prompt or decision may declare the memory
it reads as `reads` ([ADR 0172](../../../docs/adrs/0172-give-a-step-the-memory-it-reads.md)). Each read fills one variable of the
template that no binding fills, cut to at most `max_tokens`:

```json
"reads": [
  {"kind": "page", "variable": "about", "subject_input": "customer", "max_tokens": 800},
  {"kind": "context", "variable": "held", "key": "tone", "max_tokens": 200}
]
```

| Kind | Reads |
| --- | --- |
| `page` | A subject's page: the subject, then a line for each claim. |
| `links` | The pages up to `hops` links from a subject, 1 to 3, 1 unless named. |
| `topic` | The page of each subject in a topic, `depth` levels deep, 1 to 8, 1 unless named. |
| `recall` | What the wiki recalls of a question, at most `limit` subjects, 1 to 50, 10 unless named. |
| `context` | One `key`'s value of the instance's mutable context, or every value; with `"slice": "agent"`, of the agent's the run acts for; with `"slice": "agent:<AGENT_ID>"`, of another agent's its agent is granted (ADR 0175). |

A wiki read names its `subject`, or `subject_input`, the step input that
holds it; a recall names what it is `asked`, or `asked_input`. A tool step
reads nothing. Reads are part of the step's definition and digests, and a
step that declares none serializes as it always did. A read is refused at
import when its variable is not one its template uses, a binding fills it,
another read fills it, or it names an input the step does not declare.

The runner reads a step's memory once its inputs are bound, as the step's
run reads: its caller's compartment, the compartments granted that caller,
and `everyone`, under the run's label, the wiki and the context alike. A
step of a benchmark, an experiment or a run not invoked, a tree not
started for production, reads the instance's context with its tree's
slice, `run:` and its root run's ID, over it. A `context` read with
`"slice": "agent"` reads the slice of the agent the run acts for the same
way, with a tree's own slice of it, `run:<ROOT_RUN_ID>/agent:<AGENT_ID>`,
over it, and fails the step in a run that acts for none ([ADR 0174](../../../docs/adrs/0174-run-workflows-for-agents.md)); a read
of the instance's names no slice, and is kept as it always was. A claim is a line with its scope and value, then its claim ID, confidence and
lifetime; a context value is its key and its JSON. A read longer than its
budget, as `tokens_at_most` counts it, keeps the lines that fit and ends
saying how many were cut. Each lands in the step's own context as a
`memory.read` event, never in the run's log, and fills its variable when
the template renders. A read that cannot be read, such as an input holding
no subject, fails the step once with a `WorkflowMemoryReadError`.

The runner reads the `MemoryAccess` it is given as `memory`, else the one
`providing_memory` made current, else the one Azathoth's environment
configures. A step run keeps a `RecordedRead` for each read in `reads`:
the variable, kind and target, the memory's revision, the digest of what
the step was shown, and how many lines were cut. A journaled run records
them as a `memory.read` entry before the step's first attempt, so a run
resumed before the step's layer commits gives the step what it read then.
What the step's model is asked, memory and all, is what its answers are
replayed under (ADR 0153), so a step whose memory changed asks anew.

### Run Success

A run that completes has succeeded, even when steps whose failure policy
tolerates failure failed along the way. A run fails only when it halts: a
`fail_workflow` step failed and the run stopped.

A run that acts for an agent checks it before each layer, through the
agents its `MemoryAccess` reaches (ADR 0174). A paused agent stops a run of
any depth there with `RunAgentPausedError`, journaled as `run.paused` and
unfinished. An attempt whose child stopped so, or that failed while the
agent is paused, records no failure and is not retried: its run stops too,
its layer uncommitted and the attempt left to execute again under its
number, so the pause climbs to the root ([ADR 0175](../../../docs/adrs/0175-keep-agents-working.md)); a stopped or ended agent, or one that
cannot be found, halts a run of any depth there, as a failed step halts it:
the layer's first step fails with `RunAgentStoppedError` or
`RunAgentEndedError`, and the layer's other steps are skipped.

```text
failure under continue or skip_dependents   run completes   succeeded
failure under fail_workflow                 run halts       failed
```

`WorkflowRun.halted` records whether the run halted, and
`WorkflowRun.halting_step_id` names the first `fail_workflow` failure in
declared order, the one the run reports. Tolerated failures still appear in
the run's statistics and reliability metrics.

Runs recorded before halting was recorded leave both fields unset and are
judged as before: failed when any step failed.

`run_recording_failures` returns the completed run, halted or not, and is what
configured runs, production invocations, and benchmarks use, so every
executed run is persisted as evidence. `run` additionally raises the halting
step's failure.

### Observing Progress

`WorkflowRunner(observer=...)` reports step progress live to a
`WorkflowRunObserver`:

```text
WorkflowStepStarted    a step began its first attempt (once, never on retries)
WorkflowStepFinished   a step reached its final status, with its values or failure
```

Events arrive in the order steps actually start and finish, so concurrent
steps of one layer interleave. Skipped steps and steps whose inputs did not
resolve finish without starting. Each event carries the candidate step,
including its message and value emission.

A finished executed or failed step also carries every attempt it made, and
an executed step its final execution, with the model, tokens and cost it
reported, so an observer can report what a step cost and how often it was
retried.

Observation never changes recorded evidence. The runner discards anything an
observer raises, so a failing progress printer can never become a step
failure or cost a run its evidence.

`combine_observers(*observers)` lets several observers watch one run, such
as a progress printer and a tracer (ADR 0100). It drops absent ones, and
returns `None` when none is left, or the observer itself when one is. A
`CombinedRunObserver` delivers each event to every observer in order, and
one that raises never keeps an event from the rest.

### Run Identity and Lineage

A run's ID is assigned when the run starts, and the recorded `WorkflowRun`
keeps it, so a step can name the run it belongs to before the run is
recorded.

While each attempt of a step executes, its lineage is current (ADR 0104):
the workflow, the run, the step and the attempt number, with the run's depth
and root, read from the lineage its initial context records. A run whose
context records none is a root at depth 0. Anything the step starts as a
child, such as a process tool that runs `azathoth`, learns from it where it
was started. The context README describes the lineage model.

Lineage in the initial context that is not valid lineage stops the run
before any step executes, with the `LineageError`.

### The Run Journal

A runner given a `RunJournalRepository` journals each run while it executes
(ADR 0105), so a run that is interrupted leaves a record of how far it got.
The recorded `WorkflowRun` is unchanged; the journal is written beside it.

A run's journal is append-only and numbered from 1. Its entries are
`RunJournalEntry`s, each naming the run, its workflow and the production
invocation it executes, if any:

| Entry | Recorded |
| --- | --- |
| `run.started` | Once the run's lineage is read: the workflow, its revision and the initial context. |
| `memory.read` | Once a step that declares reads has read its memory, before its first attempt: the step and its `memory.read` events (ADR 0172). |
| `attempt.started` | Before each attempt of a step executes. |
| `attempt.finished` | After each attempt, with the whole `WorkflowStepAttempt`. |
| `layer.committed` | Once a layer commits: its step runs, the events it added to the run's context, and every step blocked so far. |
| `run.paused` | The run stopped before a layer, because the agent its tree acts for was paused (ADR 0174). |
| `run.resumed` | Each time a process resumes the run. |
| `run.finished` | When the run ends: when, and whether and where it halted. |

So the journal of a finished run holds the whole run: its steps are the
layers' steps, and its final context is its initial context followed by the
layers' events.

A run is journaled only when it is given a repository. `workflow run`,
`workflow invoke` and `job run` give one; benchmarks and optimization do not.
`run_recording_failures` and `run` take the invocation's ID as
`invocation_id`, and `invocation_run_id` finds the run that journaled it.

Each entry is recorded outside the attempt it describes, so an entry that
cannot be recorded never fails or retries a step: it stops the run at once,
with its error, cancelling the layer's other steps, and nothing more is
journaled. A `RunJournalWriter` numbers the entries; two writers of the same
run collide at the first position they share:

```text
Run <RUN_ID> already records journal position <POSITION>.
```

### How a Run Is Stored

A run's final context is its log, and every other context it records is
stored as a prefix of it (ADR 0160): the run's initial context, and each
step's and each attempt's initial and final context, is stored as
`{"log_prefix": k, "events": [...]}`, the number of the log's leading
events it begins with and the events after them. `run_storage` writes and
reads them: `store_run` and `read_run` for a run, `store_journal_entry` and
`read_journal_entry` for a journal entry, whose log is the run's initial
context followed by each committed layer's events. A context with no
`log_prefix`, as every run and journal recorded before 1.8 holds, is read
as written.

`run_compaction` stores those once: `stored_whole` counts them, and
`compact_runs` and `compact_journals` rewrite a batch at a time, each
returning where the next batch begins. `run_pruning` removes the runs
nothing still needs: `plan_pruning` reads what would be removed and kept,
and `prune` removes it, whole trees a batch at a time.

### Run Leases

A runner given a `RunLeaseRepository` as well holds each run's lease while it
executes (ADR 0105), so that only one process executes a run at a time. A
runner that leases its runs must journal them.

A `RunLeaseKeeper` acquires the lease before the run's first entry, renews it
from a daemon thread of its own, and releases it when the run ends, whether
it finished, halted, failed to journal or was cancelled. A `RunLeasePolicy`
sets how long a lease lasts, 60 seconds by default, and how often it is
renewed, every 15. Each process holds a lease under a name of its own: its
host, its process ID and a unique suffix.

A lease that lapses, because its process was killed or lost its database,
may be taken by another process. One that is live refuses:

```text
Run <RUN_ID> is still running (its lease expires at <TIME>).
```

The keeper's `check` is the journal's fence. Once the lease is lost, the run
stops before its next entry, with a `RunLeaseLostError`, and journals
nothing more:

```text
Run <RUN_ID> was taken over by another process.
Run <RUN_ID>'s lease expired at <TIME> before it could be renewed.
```

A renewal that fails for another reason, such as a database that is briefly
unreachable, is tried again at the next interval; only a lease that lapses
meanwhile is lost. A lease that cannot be released when the run ends costs
the run nothing: it lapses on its own.

### Resuming a Run

`WorkflowRunner.resume(workflow, run_id=...)` resumes a run that stopped
before it finished (ADR 0105), with the workflow it started from. The run
keeps its ID, its initial context, its start and the invocation it executes,
and its journal records `run.resumed`, then continues where it stopped:

- every layer it committed is kept as it was: its steps are reused and the
  events it added are replayed into the run's context;
- in the layer it was executing, a step whose last finished attempt
  succeeded is reused, with the context that attempt executed in; one whose
  attempts failed is retried from its next attempt number, after that
  attempt's delay, and one with no attempts left fails as they recorded, with
  a `RecordedStepFailure`;
- an attempt that started but never finished is executed again, under the
  same number. Work in flight when the run stopped runs at least once, and may
  run twice;
- a run that halted on a layer it committed finishes halted, running nothing.

A run whose journal records its finish is rebuilt by `finished_run` and
returned as it finished; nothing executes and nothing is journaled. So a
process that died after the run finished, but before the run was recorded,
loses nothing.

With leases, the resume acquires the run's lease first, and reads the journal
again once it holds it: a run another process still holds is refused, and
one whose process died is taken over once its lease lapses.
`resume_point` reads where a run resumes, and `journal_resumes` counts how
often it was resumed. A run that cannot be resumed with the workflow is
refused with a `RunResumeError`, and nothing runs:

```text
Run <RUN_ID> has no journal to resume.
Run <RUN_ID> has already finished.
Run <RUN_ID>'s journal is missing position <POSITION>.
Run <RUN_ID> executes workflow <WORKFLOW_ID>, not workflow <OTHER_WORKFLOW_ID>.
Run <RUN_ID> started from revision <REVISION> of workflow <WORKFLOW_ID>, not revision <OTHER_REVISION>.
Run <RUN_ID>'s journal does not match workflow <WORKFLOW_ID>: <DETAIL>.
Run <RUN_ID> executes no invocation, not invocation <INVOCATION_ID>.
```

`execute_production_invocation` and `complete_production_invocation` take
`resume_run_id` to resume an invocation's run instead of starting one. The
state must be the one the run started from. A run already recorded, or
already associated with the invocation, is not recorded again.

A production run that stops unfinished, because its journal could not be
recorded, its lease was lost, or it cannot be resumed, records no result:
the error is raised, and the invocation stays incomplete, so it can be
resumed. `workflow run`, `workflow invoke` and `job run` report it on
stderr in one line and exit with status 1.

## Values and Data Flow

Workflow data flow is explicit.

The workflow value model includes:

- `WorkflowInputBinding`
- `WorkflowValueBinding`
- `WorkflowValueReference`
- `WorkflowNamedValueReference`
- `WorkflowContextReference`
- `WorkflowConstantValue`
- `WorkflowValue`

Bindings describe declared data flow between workflow inputs, workflow steps,
and step outputs.

A step input's source takes one of four forms:

```json
{"producer_step_id": "<STEP_ID>", "name": "address"}
{"name": "address"}
{"event_type": "workflow.input.received", "field_name": "input"}
{"value": <JSON>}
```

The explicit form names exactly one upstream producer.

The name-only form resolves among the steps the consumer directly depends on
that declare an output with that name. The first of them, in workflow step
order, that actually produced the value supplies it. This lets redundant
producers in one layer race, with the consumer taking whichever survived:

```text
Primary  (continue) ──┐ address
Fallback (continue) ──┘ address
          │
          ▼
Consumer  input {"name": "address"}
```

At least one direct dependency must declare the name:

```text
Workflow input bindings must name a value declared by a step the consumer depends on.
```

The `workflow.input.bound` event recorded for every value input names the
producer that actually supplied it, so evidence always shows which redundant
producer was used.

### Constant Inputs

The fourth form binds a constant written in the workflow document (ADR 0094):

```json
{"name": "chapter_workflow_id", "source": {"value": "e1000000-0000-4000-8000-000000000040"}}
```

Any JSON value may be the constant, including objects, lists and `null`. A
constant has no producer, so it needs no dependency. The step receives it as
an ordinary bound input, recorded as:

```json
{"name": "chapter_workflow_id", "value": "e1000000-0000-4000-8000-000000000040", "constant": true}
```

Tools receive it as an input, and prompt variables bound to the input render
it. The source holds only `value`; a reference that also carries `value` is
rejected:

```text
A constant input source holds only 'value'.
```

Changing a constant changes the workflow document, so it is a new revision
and is promoted like any other change.

An output binding whose path does not resolve against a step's output fails
that attempt with `WorkflowValueResolutionError`:

```text
Cannot resolve workflow value 'count': missing object key 'count'.
```

It is retried under the step's retry policy, because a model may produce the
declared shape on a later attempt, and the step then fails under its own
failure policy instead of crashing the run.

### Prompt Steps Read Inputs by Name

A context-prompt step renders its declared inputs through
`PromptInputBinding`, which names the input to read:

```json
"inputs": [
  {"name": "plan", "source": {"producer_step_id": "<STEP_ID>", "name": "plan"}},
  {"name": "notes", "source": {"name": "notes"}}
],
"specification": {
  "template": {
    "text": "Plan: {plan}\nNotes: {notes}",
    "bindings": [
      {"variable_name": "plan", "input_name": "plan"},
      {"variable_name": "notes", "input_name": "notes"}
    ]
  }
}
```

A template that binds an input the step does not declare is rejected when the
step is constructed. Non-string values reach the prompt as JSON.

A prompt step that declares `"output_format": "json"` outputs its parsed
reply, so its output bindings may read fields of it by path.

### Prompt Steps Show Content

A context-prompt step shows a model a document or an image its run received
by binding a template variable to the content handle (ADR 0115):

```json
"specification": {
  "template": {
    "text": "Here is the claim form:\n{form}\nWhat date was the claim received?",
    "bindings": [
      {"variable_name": "form", "event_type": "workflow.input.received", "field_name": "input"}
    ]
  }
}
```

The model is shown the PDF where `{form}` stands, between the text around
it. The engine reads its bytes from the content store as the prompt is sent,
and only for content the run, or a run above it, received; no event or run
holds them.

A step that shows content declares what its model must read, so portfolio
selection chooses only models that read it: `image` for an image, `file` for
a PDF.

```json
"model_selection": {"requirements": {"required_input_modalities": ["text", "file"]}}
```

Whichever model a step is bound to, its rendered prompt is checked against
the model's catalog entry before it is called, and a model that does not
read what it is shown fails the attempt:

```text
Prompt strategy '<NAME>' shows content <DIGEST> as <MEDIA_TYPE>, but model <MODEL> does not take <MODALITY> input.
```

`azathoth model show <MODEL>` prints a model's input modalities.

### Prompt Steps Read Extractions

A context-prompt step bound to an extraction handle, such as the output of
`segment_pdf`, is shown the extraction's segments by their IDs, so a model
can cite them (ADR 0116):

```text
<source name="claim">
[p1.s1] Claim 0412.

[p1.s2] Received on December 14.
</source>
```

The variable's name is the source's. Only an extraction a step of the run,
or of a run above it, kept is shown; a handle a step wrote itself is
refused.

### Cited Prompt Steps

A context-prompt step that replies in JSON becomes a cited step by naming a
`citations` policy (ADR 0116):

```json
"specification": {
  "template": {
    "text": "{claim}\n\nWhen was the claim received? Reply in JSON as {{\"received\": \"...\", \"citations\": [{{\"source\": \"claim\", \"segment\": \"<SEGMENT ID>\", \"quote\": \"<EXACT WORDS>\"}}]}}, quoting the segment word for word.",
    "bindings": [{"variable_name": "claim", "input_name": "claim"}]
  },
  "model_selection": {"provider": "openrouter", "model": "openai/gpt-4.1-mini"},
  "output_format": "json",
  "citations": {"on_unverified": "fail"}
}
```

Every object of the reply whose keys are exactly `source`, `segment` and
`quote` is a citation, wherever it stands. Each is checked against the
extraction it names, with no model involved, and replaced by its check: the
citation, its `status`, and, when its quote was found, its `anchor`. The
engine adds no instructions of its own, so the template says how to cite;
the one above is a start.

Under `fail`, the default, a citation whose quote is not in its segment, or
of a segment the source does not have, fails the attempt, and the step's
retry policy asks again. Under `keep`, every check is kept and the step goes
on. A citation of a source the prompt did not show always fails. Every
check is kept in the content store and named by the step's `citations`
resource.

A step shown a PDF can instead have its model cite it natively, when the
model does: on Bedrock, a model that reads documents with citations returns
its answer as text, with the passages and pages that support it. The step
replies in text, shows the PDF and its extraction both, and names a native
policy (ADR 0116):

```json
"specification": {
  "template": {
    "text": "{document}\n\n{claim}\n\nWhen was the claim received?",
    "bindings": [
      {"variable_name": "document", "event_type": "workflow.input.received", "field_name": "input"},
      {"variable_name": "claim", "input_name": "claim"}
    ]
  },
  "model_selection": {"provider": "bedrock", "model": "us.anthropic.claude-sonnet-4-20250514-v1:0"},
  "citations": {"native": true}
}
```

Each citation the model returns is checked against the extraction's
segments on the pages it names, and the step outputs
`{"text": ..., "citations": [...]}`. A step that shows a PDF without its
extraction is refused, since there would be nothing to check against.
OpenRouter returns no native citations.

`azathoth invocation show` prints every check a cited step of the
invocation's run kept, and `journaled_citations` names each step's record
in a run's journal. `stored_citation_checks` reads a record back from the
content store, and each check's anchor names the extraction it can be
verified against again.

### Unresolved Inputs

An input can legitimately have no value when its step becomes eligible, for
example when every redundant producer failed under `continue`.

The step is then recorded as failed under its own failure policy rather than
aborting the run. It records one failed attempt carrying
`WorkflowInputResolutionError`, it is not retried because resolution is
deterministic, and its strategy is never executed:

```text
Workflow input 'x' could not resolve value 'y' from step <STEP_ID>.
Workflow input 'x' could not resolve value 'y' from any step it depends on.
Workflow context input 'x' could not resolve event type 'e'.
Workflow context input 'x' could not resolve field 'f' from event type 'e'.
```

Benchmarks therefore judge such a run as a `workflow-run-failure` case instead
of aborting.

## Conditions, Retries, and Failure Policy

Workflow control flow remains part of durable workflow intent.

Conditional execution is represented by:

- `WorkflowCondition`
- `WorkflowConditionOperator`

Condition evaluation failures are represented by
`WorkflowConditionEvaluationError`.

Retry behavior is represented by `WorkflowRetryPolicy`.

Before each retry, the runner waits the delay the policy assigns to that
attempt, applying the backoff multiplier and the maximum delay. A zero delay
retries immediately. Because layer steps run concurrently, one step's backoff
never delays its siblings.

Failure handling is represented by `WorkflowFailurePolicy`.

These policies affect execution but remain separate from the resulting
`WorkflowRun` evidence.

## Step Confidence

A step may name one of its declared outputs as its confidence (ADR 0098):

```json
"outputs": [{"name": "category", "path": ["category"]}, {"name": "confidence", "path": ["confidence"]}],
"confidence": "confidence"
```

A name the step does not declare makes the specification invalid. A step
without `confidence` serializes without it, so digests are unchanged.

On every attempt, after the outputs resolve, `step_confidence` checks the
value: a JSON number from 0 to 1, integers included, booleans refused.
Anything else fails the attempt with `WorkflowStepConfidenceError`, retried
under the step's retry policy like an output that does not resolve:

```text
Workflow step <STEP_ID> confidence 'confidence' must be a number from 0 to 1; got 1.5.
```

A step that succeeds records its confidence on its `WorkflowStepRun`, on its
`WorkflowStepFinished` event, and on every event it adds to the workflow's
context. Skipped and failed steps, and steps without a declared confidence,
record none.

Escalation is composed, not built in. A step that backs another up:

- is conditioned on the first step's confidence, for example `less_than` 0.8;
- produces the same output names;
- is declared before the first step in the workflow's step order.

A value read by name comes from the first step in declared order that
produced it (ADR 0080), so consumers get the escalation step's value when it
ran and the first step's when it was skipped. The escalation step is an
ordinary step, so optimization, production model resolution, usage guards and
cost evidence all apply to it unchanged.

A confidence is only as good as whatever reports it, and Azathoth does not
calibrate it. Benchmarks show whether an escalation threshold helps.

## Evaluation and Evidence

Workflow execution evidence can be evaluated independently of execution.

The workflow package includes:

- `WorkflowEvaluation`
- `WorkflowRunEvaluation`
- `WorkflowScorecard`
- `WorkflowReliabilityMetrics`
- `WorkflowRunStatistics`

Run evaluations can be persisted through
`WorkflowRunEvaluationRepository` implementations.

This allows execution and judgment to remain separate concerns.

```text
WorkflowRun
     │
     ▼
evaluation
     │
     ▼
WorkflowRunEvaluation
```

## Feedback

Observed workflow runs may receive explicit feedback through
`WorkflowRunFeedback`.

Feedback disposition is represented by `WorkflowRunFeedbackDisposition`.

Feedback persistence is provided by `WorkflowRunFeedbackRepository`
implementations.

Feedback is evidence associated with execution.

It does not silently mutate durable workflow configuration.

### Benchmark Cases From Runs

A recorded run becomes a benchmark case only deliberately, through
`workflows/benchmark_case_source.py`:

- `workflow_run_input(run)` returns the payload of the run's single
  `workflow.input.received` event, and raises `BenchmarkCaseSourceError` when
  the run received none or more than one. A run given a PDF or an image
  returns its content handle (ADR 0117).
- `workflow_run_input_provenance(run)` returns the provenance of the run's
  `workflow.input.resolved` event, or `None` for an inline JSON or text
  input.
- `latest_corrected_output(feedback)` returns the latest bad feedback that
  carries a corrected output, latest by `created_at` with ties going to the
  later record. Good feedback never supplies a value.
- `benchmark_case_from_run(run, *, comparison, expected, description=None,
  feedback=None, citations=None, sensitivity=None)` builds a new case
  replaying the run's input. Its metadata names the source run under
  `SOURCE_RUN_METADATA_KEY` (`source_run_id`) and, when given, the feedback
  under `SOURCE_FEEDBACK_METADATA_KEY` (`source_feedback_id`). The case holds
  the run's input provenance. A schema comparison requires a valid JSON
  Schema. The case takes the run's label, `context_sensitivity` of its
  initial context, unless `sensitivity` labels it; a label lower than the
  run's raises `BenchmarkCaseSourceError` (ADR 0123).
- `benchmark_case_from_input(resolved, *, comparison, expected,
  description=None, citations=None)` builds a case of one resolved input,
  such as a file's, naming its URI under `SOURCE_URI_METADATA_KEY`
  (`source_uri`). The case takes the input's label.

Either keeps an internal case unlabelled, `stored_sensitivity`, so it
serializes as a case did before labels.

A case whose expected outcome names `citations` is judged on what its run
cited too (ADR 0117), by `workflows/citation_evaluation.py`:

- `recorded_citation_checks(run, store)` returns every check the run's
  cited steps kept, in step order, read from their `citations` records, and
  raises `CitationEvidenceError` when there is no store, a record is gone,
  or what it holds is not a record of checks.
- `judge_citations(outcome, expectation, checks)` returns the case's
  evaluation: passed only if the outcome passed, every required segment was
  met by a verified check, and, under `fail`, every check verified. Its
  score is the outcome's times the fraction of required segments met and,
  under `fail`, of checks verified, held below its threshold when its
  citations fail, and it adds evidence labelled `CITATIONS_EVIDENCE_LABEL`
  (`citations`).
- `unreadable_citations(outcome, message)` fails a case whose run's checks
  cannot be read, naming why.

`WorkflowBenchmarkRunner` reads the checks from the content store its
runner gives its steps, `WorkflowRunner.content`.

`benchmark_case_context(case)` is the initial context a case's run is
given: its input, then, when the case names provenance, the
`workflow.input.resolved` event recording it, both from
`BENCHMARK_INPUT_PRODUCER` (`azathoth.benchmark`), and, when the case is
labelled, a `workflow.input.sensitivity` event holding its label (ADR 0123),
so the case's run, and every run it starts, is as sensitive as the case. A
case's content is read from the content store by digest, so a runner given
the content and a journal runs a document case as the run it came from ran.

## Experiments

Experiments compare executable workflow candidates using empirical execution
against a benchmark.

`WorkflowExperimentRunner.run(workflows=..., dataset=...)` runs every
candidate against every case of a `BenchmarkDataset`, judges each declared
result with the case's own comparison, combines each candidate's per-case
scorecards with `aggregate_workflow_scorecards`, and ranks the combined
scorecards.

The experiment model includes:

- `WorkflowExperimentEvidence`
- `WorkflowExperimentResult`
- `WorkflowExperimentCaseObservation`
- `WorkflowExperimentObservation`
- `WorkflowExperimentRecord`

Experiment records can be persisted through `WorkflowExperimentRepository`
implementations.

Before any candidate executes, the runner rejects an empty dataset, any
unsupported comparison, and any candidate without a declared result. Failed
runs are recorded and scored as failed cases; see "Failed Runs" below.

A durable record names its benchmark and holds one observation per candidate:

```text
WorkflowExperimentRecord
├── id                      shared with the in-memory WorkflowExperimentResult
├── benchmark_id            None for records written before benchmarks
├── sensitivity             label of the benchmark revision, absent when internal
├── observations
│   └── WorkflowExperimentObservation
│       ├── id
│       ├── workflow / candidate_signature
│       ├── scorecard       combined across cases
│       └── cases
│           └── WorkflowExperimentCaseObservation
│               ├── case_id         None when no benchmark case applied
│               ├── run_id
│               ├── evaluation_id
│               ├── passed          None for records written before cases
│               └── judge_calls / judge_cost_usd    0 for records written before them
├── ranking                 observation IDs, best first
└── recorded_at
```

`WorkflowExperimentEvidence` and each observation carry `judge_calls` and
`judge_cost_usd` beside the scorecard, and `WorkflowExperimentResult` totals
them over every candidate. They never enter a scorecard, so judging never
changes how candidates score or rank.

Run and evaluation IDs are unique across every case of every observation, and
the ranking covers every observation exactly once. `winner`,
`ranked_observations`, `observation(id)`, and `observation_for_run(run_id)`
navigate a record.

Records written before multi-case experiments decode unchanged: a `mode="before"`
validator turns each old single-run observation into one case without a case
ID, reusing the old run ID as the observation ID so the old run-ID ranking
still resolves.

Experiment results identify empirical winners without automatically changing
production state.

Selection and deployment remain separate operations.

## Scoring and Ranking

Workflow evidence can be converted into scorecards through:

- `WorkflowScorer`
- `WorkflowScoringPolicy`

Candidates can be ordered through:

- `WorkflowRanker`
- `WorkflowRanking`
- `RankedWorkflow`

A run whose cited steps kept their checks is also scored on them (ADR 0117):
`run_citation_score(run)` is the fraction of the citations its `citations`
resources count that verified, 0 when they counted none, and `None` for a
run with no cited step. `WorkflowScorecard.citation_score` holds it, and the
overall score is then the mean of five dimensions instead of four, with
`CITED_RATIONALE` as its rationale. `aggregate_workflow_scorecards` takes the
mean citation score of the scorecards that have one. A scorecard without a
citation score serializes without it.

A step's cost includes the child runs it started (ADR 0117): a runner given
a journal and the index of children adds to a successful attempt's
estimated cost what every child run that attempt started cost, by
`journaled_run_cost(journal, run_id)`, the sum of the costs its committed
steps record. A child whose cost is unknown makes the step's unknown, and
so the run unscoreable, as any unknown cost does.

Scoring and ranking describe empirical preference.

They do not confer production authority.

## Benchmarking

The workflow package also provides deterministic benchmark infrastructure for
comparing workflow candidates across benchmark cases.

The benchmark surface includes:

- `WorkflowBenchmarkRunner`
- `WorkflowBenchmarkScorer`
- `WorkflowBenchmarkRanker`
- `WorkflowBenchmarkComparator`
- `WorkflowBenchmarkResult`
- `WorkflowBenchmarkRanking`
- `WorkflowBenchmarkComparison`
- `WorkflowBenchmarkExecutionRecord`
- `WorkflowBenchmarkEvidenceRecorder`

Each case judges the workflow's declared result. Benchmarking a workflow
without a declared result fails before any case executes, and a successful run
that does not produce the result fails with `WorkflowResultError` naming the
case.

Each case's input enters the run's context as the canonical
`workflow.input.received` event, created by `create_workflow_input_event`.

## Failed Runs

`WorkflowBenchmarkRunner` executes cases with `run_recording_failures`, so a
`fail_workflow` failure never aborts a benchmark, a comparison, or an
experiment. Each run is then judged result first:

```text
declared result produced?
    yes ──► judged with the case's comparison, even if some steps failed
    no, and a step failed ──► evaluate_failed_run
    no, and no step failed ──► WorkflowResultError
```

A run that tolerated a failure but never produced its result is still judged
a run failure, even though the run itself succeeded.

Steps may fail by design under the `continue` and `skip_dependents` policies,
so a run that still produced its result is judged on it.

`evaluate_failed_run(run, expected)` returns a failing `EvaluationResult` from
the evaluator `workflow-run-failure` 1.0.0 with score `0.0`, naming the first
failed step and its final attempt's failure. It is persisted and rendered like
any other evaluation, and `WorkflowBenchmarkResult.run_failures` counts the
cases it judged.

`WorkflowScorer` gives a run judged this way no latency or cost credit, so a
crashing candidate never outranks a correct one on speed or price alone.

## Semantic Cases

Semantic cases are judged by whatever semantic evaluator the benchmark
runner's `OutcomeEvaluator` holds. A failed run on a semantic case never
reaches a judge; it is judged by `evaluate_failed_run` like any other.

`WorkflowBenchmarkResult` reports judging separately from the workflow:

- `judged_semantically`: whether any case used the semantic comparison
- `judge_calls`: every judge call recorded in the evaluations
- `judge_cost_usd`: their cost, never part of `total_cost_usd`

Each `WorkflowBenchmarkCaseResult` exposes the same facts per case:
`run_failure`, `judge_calls`, and `judge_cost_usd`.

`WorkflowBenchmarkResult.dataset_digest` and
`WorkflowBenchmarkComparison.dataset_digest` hold the content digest of the
exact benchmark revision executed. Saved execution and experiment records
carry it as `benchmark_digest`. Their `dataset_sensitivity` is that
revision's label, `BenchmarkDataset.sensitivity`, or None when it is
internal; saved execution and experiment records carry it as `sensitivity`,
left out of their JSON when None (ADR 0123).

Benchmark results remain evidence.

They do not mutate configured or production workflow state.

## Benchmark Execution Records

A completed benchmark run or comparison can be saved as one
`WorkflowBenchmarkExecutionRecord`:

```text
WorkflowBenchmarkExecutionRecord
├── id                      shared with the WorkflowBenchmarkResult or Ranking
├── benchmark_id
├── benchmark_digest        content digest of the benchmark revision run
├── sensitivity             label of that revision, absent when internal
├── kind                    run | compare
├── candidates
│   └── WorkflowBenchmarkExecutionCandidate
│       ├── id
│       ├── workflow / candidate_signature
│       ├── scorecard       compare only
│       └── cases           one per benchmark case, in dataset order
│           └── WorkflowBenchmarkExecutionCase
│               ├── case_id / comparison
│               ├── run_id / evaluation_id
│               ├── passed / run_failure
│               └── judge_calls / judge_cost_usd
├── ranking                 candidate IDs, best first; compare only
├── scoring_policy          compare only
└── recorded_at
```

Run and evaluation IDs are unique across the record. A `run` record holds
exactly one candidate with no scorecard, ranking, or policy. A `compare`
record holds at least two scored candidates judged on the same case IDs in the
same order, its scoring policy, and a ranking covering every candidate
exactly once.

Candidates derive `cases_passed`, `accuracy`, `run_failures`,
`judged_semantically`, `judge_calls`, `judge_cost_usd`, and
`comparison_tallies`. Records derive `case_ids`, `ranked_candidates`,
`winner` (`None` for a run), total judge calls and cost, `candidate(id)`, and
`candidate_for_run(run_id)`.

Records persist through `WorkflowBenchmarkExecutionRepository`:

- `InMemoryWorkflowBenchmarkExecutionRepository`
- `SQLiteWorkflowBenchmarkExecutionRepository`

which save without replacing, and find executions by ID, by benchmark, by
workflow, and by run.

`WorkflowBenchmarkEvidenceRecorder(runs, evaluations, executions)` saves one
execution:

```text
record_run(result, *, candidate)
record_comparison(comparison, ranking, *, candidates, scoring_policy)
```

Each builds and validates the record before saving anything, then saves every
case run, every evaluation, and the record. Evidence that cannot form a valid
record leaves every repository unchanged.

## Spend

`spend_ledger` turns kept runs, the index of their children, production's
invocation runs and run evaluations into one `SpendEntry` for each model
call, in the order the calls ended (ADR 0132). A tool's step calls no model,
so only the child runs it started are entered, each for itself; a model
step that started children is entered at its own cost, theirs taken back
out. A child no longer kept, or unpriced, leaves its parent's own cost
unknown. Each judge call that replied is `judging`, on the workflow of the
run it judged.

`spend_report` groups the entries from `since` up to `until` into periods,
`day`, ISO `week` or `month`, as the clock reads in an IANA time zone, and
each period by workflow, model, provider or source. Every period is listed,
the first and last cut to the range; billed and estimated dollars are summed
apart and exactly, and unpriced calls counted. A range, period, grouping or
time zone it cannot use is a `SpendReportError`.

## Replaying Model Calls

A step that asks a model may replay its model's recorded answers (ADR
0153). Its specification's `replay` is a `ReplaySettings`: `slots`, from 0
to 999, and `scope`, `model` or `step`. Generation carries it onto the
`WorkflowCandidateStep` with the step's `definition_digest`, the digest of
everything it is but how it replays.

A `WorkflowRunner` given a `RunReplay` asks a `ReplayableStrategy` for the
key of what its step would ask, before asking. On the step's first attempt
it looks the key up in the `ReplayAnswerRepository` and draws: with n
answers found, at most the slots, it gives the step one of them with
probability n/(slots+1), read from the `WorkflowRunRepository`, as a
`ReplayedStrategy`; otherwise the step asks. A retry always asks. A
replayed answer's metrics name its `ReplayOrigin` as `replayed_from` and
cost nothing.

`RunReplay.production` is given production's answers alone, and
`RunReplay.configured` production's and configured. Only answers labelled
no higher than the run are found; in scope `step`, only those recorded
with the step's definition. A `ReplayMode` of `latest` gives every step
that asks a model the latest answer found, whatever its slots, and `off`
none; a production replay is never told `latest`.

A run that succeeds records its answers through `recorded_answers`, by
key, where they are: run, step, step definition, source and label, never
the answer. One it was given again is not recorded again, and a failed run
records none. `evict_run` keeps a run's answers from ever being given
again, as a bad judgment does. The repositories are in memory, in SQLite,
and in either database through `SqlReplayAnswerRepository`, whose tables,
`replay_answers` and `replay_evicted_runs`, schema version 10 adds.

A tool step may replay too, when its tool's implementation is replayable
([ADR 0177](../../../docs/adrs/0177-replay-tool-steps.md)). It names `replay` as a step asking a model does, and its
`ToolStrategy` names its key before running; on its first attempt it is
given one of the outputs found as a model step is given an answer, and
otherwise runs the tool. Production, labels, scopes, retries, eviction and
`latest` and `off` work as they do for models, and `latest` gives a
replayable tool step the latest output whether or not it names `replay`. A
step naming `replay` whose tool resolves to an implementation that is not
replayable is refused when its candidate is made:

```text
Workflow step <STEP_ID> replays its tool's outputs, but implementation <IMPLEMENTATION_ID> of tool <TOOL> is not replayable.
```

## Production Promotion

Production promotion is explicit.

`promote_workflow_candidate` converts one explicitly selected executable
candidate into durable production intent.

```text
WorkflowSpecification
        +
WorkflowCandidate
        │
        ▼
materialize_workflow_candidate
        │
        ▼
WorkflowProductionState
```

Prompt-backed candidate model bindings are materialized as exact
`FixedModelSelection` values.

This prevents production behavior from silently depending on a future
portfolio-selection decision.

Promotion may additionally record explicit ordered model substitutions through
`WorkflowProductionModelSubstitution`.

Promotion requires a declared result. A workflow without one fails with
`WorkflowResultError` before anything is written:

```text
Workflow <WORKFLOW_ID> does not declare a result.
```

`materialize_workflow_candidate` also rejects a candidate whose result differs
from the specification's declared result.

Promotion persists two different forms of production information:

```text
WorkflowProductionState
    current production intent
    execution authority

WorkflowProductionRevision
    immutable deployment history
    audit evidence
```

These concepts must not be conflated.

## Production State

`WorkflowProductionState` is the durable description of what a workflow should
execute in production now.

It contains:

- the materialized production workflow specification
- explicit production model substitutions
- explicit production emissions

Production prompt steps must resolve to fixed model selections.

The state may permit ordered substitutes for a prompt step, but those
substitutes are explicitly authorized in production state.

There is no implicit portfolio failover during production execution.

## Specification Revisions

Workflow specifications are revisioned. The workflow ID is a lineage, and
`WorkflowRepository.save` appends a `WorkflowSpecificationRevision`:

```text
WorkflowSpecificationRevision
├── workflow_id
├── number            1, 2, 3 … per workflow
├── specification
├── content_digest    sha256 of the specification's canonical JSON
└── imported_at       None for specifications saved before revisions existed
```

`get` and `specifications` return the latest revisions; `latest_revision`,
`revision(id, number)`, and `revisions(id)` read history, and `lineage(id)`
reads where each revision sits in its lineage (ADR 0122). Re-saving earlier
content appends a revision whose digest matches the earlier one, which
`earliest_identical_revision` names.

A save builds on the latest revision, or, with `based_on`, on the revision
whose revision digest it names; one built on an earlier revision forks. It
records who authored it with `author`. Content identical to the revision it
builds on appends nothing: `save_revision` returns that revision with
`created` false, and `save` returns it.

`SQLiteWorkflowRepository` stores revisions in
`workflow_specification_revisions` and, on opening a database written before
revisions, copies each `workflow_specifications` row in as revision 1.

The revision travels with everything executed from it:

```text
WorkflowCatalogLoader      WorkflowCatalog.revisions: latest number per workflow
generate_workflow_candidate(..., revision=)
WorkflowCandidate.revision
WorkflowCandidateSignature.workflow_revision
WorkflowRun.workflow_revision
WorkflowProductionState.specification_revision
```

Experiment and benchmark execution records hold signatures, so they name the
revision they judged. Every new field is optional, so records written before
revisions decode with `None`.

## Production Revisions

`WorkflowProductionRevision` records an immutable historical production
deployment.

Revisions can be persisted through
`WorkflowProductionRevisionRepository` implementations, including:

- `InMemoryWorkflowProductionRevisionRepository`
- `SQLiteWorkflowProductionRevisionRepository`

A revision is audit history.

It is not execution authority.

Production execution does not determine behavior by asking for the newest
revision or by following an active revision pointer.

Current execution behavior comes from `WorkflowProductionState`.

## Production Model Resolution

Production model resolution is deterministic and explicit.

For a prompt-backed production step:

```text
fixed primary model
        │
        ├── executable ──────► use primary
        │
        ▼
ordered explicit substitutes
        │
        ├── executable ──────► use first executable substitute
        │
        ▼
explicit failure
```

Resolution of one step is provided by `resolve_production_model_selection`.

`resolve_production_choices` resolves every step, with the approved models
each passed over, and `resolve_production_models` only its models. A step
never runs on the model of a step it must differ from (ADR 0171): steps are
chosen in the workflow's order, each taking its first executable approved model no such
step has taken, and an earlier step takes its next approved model when its
first leaves a later step none. A workflow whose preferred models already
differ runs on them. An invocation whose steps cannot each have an approved
model of their own fails with `no_distinct_model`. Two steps that must
differ are never promoted on the same model, since the promoted workflow
would be refused.

Relevant failures include:

- `ProductionPrimaryModelUnavailableError`
- `ProductionModelSubstitutesUnavailableError`
- `ProductionDistinctModelUnavailableError`

Production never silently expands its model authority beyond the models
recorded in production state.

## Production Invocation

`ProductionInvocation` records one external call against a workflow identity.

Its initial context records the caller's input twice, at the invocation's
creation time: as `production.invocation.received`, which invocation history
reads, and as the canonical `workflow.input.received` event that benchmark
cases also emit. A prompt bound to the workflow input therefore renders
identically when its workflow is optimized and when it is invoked.

An invocation started by a step of another run, which passes `lineage` to
`create_production_invocation` and `invoke_production_workflow`, records it
last, as a `workflow.lineage.received` event at the same time (ADR 0104). A
root invocation records none.

It is created independently of any production revision identity.

The invocation service receives the workflow's active production state and
executes against that state.

```text
ProductionInvocation
        +
WorkflowProductionState
        │
        ▼
generate_production_workflow_candidate
        │
        ▼
WorkflowRunner
        │
        ▼
WorkflowRun
```

`invoke_production_workflow` coordinates this lifecycle.

The durable invocation result is represented by:

- `ProductionInvocationSuccess`
- `ProductionInvocationFailure`

Failure classification is provided by `ProductionInvocationErrorCode`.

## Invocation Idempotency

An invocation started through a job envelope (ADR 0097) records
`InvocationIdempotency`: the caller's idempotency key and the request digest
it was started with. An invocation started otherwise records none.

`invoke_production_workflow` takes `idempotency` and saves it with the
invocation before anything runs. A key is unique across recorded
invocations, whichever workflow they target: saving an invocation under a key
another one holds raises `IdempotencyKeyInUseError` and saves nothing, so of
two requests racing with one key, exactly one runs.

`ProductionInvocationRepository.invocation_for_idempotency_key(key)` finds
the invocation a key names. `validate_idempotency_key` holds the key rule: 1
to 255 characters, with no control characters.

`SQLiteProductionInvocationRepository` writes the key and digest to their
own `idempotency_key` and `request_digest` columns, with a unique index on
the key. A table from before ADR 0097 gains the columns in place, keeping
every invocation and its sequence.

Replay, conflict and resolution belong to the job envelope, in
`azathoth.jobs`, not to the invocation service.

## Invocation and Run Identity

Production invocation and workflow execution remain separately identifiable.

`ProductionInvocationRun` associates one production invocation with the
`WorkflowRun` that provides its empirical execution evidence.

This allows the system to retain both:

```text
external caller identity
        │
ProductionInvocation
        │
ProductionInvocationRun
        │
WorkflowRun
        │
empirical execution evidence
```

without collapsing the two concepts into one record.

## Production Emissions

A production workflow may explicitly declare caller-visible outputs using
`WorkflowProductionEmission`.

Production emissions reference declared workflow step outputs, explicitly or
by name alone. A name-only emission resolves exactly like a name-only result,
in the promoted specification's step order.

Promotion records exactly one emission, named by
`PRODUCTION_RESULT_EMISSION`:

```text
result <- declared workflow result
```

A production invocation therefore returns:

```json
{
  "result": <declared result value>
}
```

Keeping the answer under one named key leaves room for additional emissions
later without changing where callers find the result.

Production states promoted before declared results existed have no emissions
and return `{}`. Promoting the workflow again records the `result` emission.

`emit_production_result` projects completed workflow execution into the
declared production response.

An invalid declared emission fails explicitly with `ProductionEmissionError`.

Internal workflow execution evidence therefore remains richer than the
caller-visible production result.

## Persistence

The workflow package defines persistence contracts separately from domain
behavior.

Durable repositories include contracts for:

- workflow specifications
- workflow runs
- run evaluations
- feedback
- experiments
- current production state
- immutable production revisions
- production invocations
- invocation/run associations
- run journals
- run leases

Both deterministic in-memory implementations and SQLite implementations are
provided for the relevant repository contracts.

Repositories store domain state.

They do not own workflow orchestration, provider access, optimization policy,
or runtime composition.

## Architectural Boundaries

The V1 workflow architecture deliberately maintains the following separations:

```text
WorkflowSpecification
    durable configured intent

WorkflowCandidate
    executable realization

WorkflowRun
    immutable execution evidence

WorkflowEvaluation / WorkflowRunEvaluation
    judgment of evidence

WorkflowExperimentResult
    empirical comparison

WorkflowProductionState
    current durable production intent
    execution authority

WorkflowProductionRevision
    immutable deployment history

ProductionInvocation
    durable external production call
```

These boundaries allow configuration, execution, experimentation,
optimization, deployment, and production operation to evolve independently
without allowing historical evidence or process-local runtime state to become
implicit production authority.
