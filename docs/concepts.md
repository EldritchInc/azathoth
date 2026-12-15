# Concepts

This page explains how Azathoth is put together, and why. To use it, start
with [Getting Started](getting-started.md). Come here when you want to know
what is behind the commands.

## Composition, Not Code

Most LLM workflows today are programs. A prompt is a string in a source
file, the model is a constant, and the control flow between steps is code.
So every change goes through engineering: trying another model, rewording a
prompt, adding a review step, routing one kind of request differently.

Azathoth moves workflow construction out of programming and into
composition. A workflow is a JSON document that composes:

- **steps**, which are prompts, tools or child workflows;
- **dependencies** between steps, and the values they pass along;
- **model requirements**, such as modalities, context window or price,
  rather than hard-coded models;
- **conditions**, **retries** and **failure policies**;
- a declared **result**.

Code still has a place, a precise one: **tools**. A tool is a small,
versioned, testable unit of deterministic work, such as counting, merging,
validating or calling an API. Engineers write tools. The workflows that use
them are assembled, reviewed, benchmarked and promoted by the people who own
the outcome:

- **platform and DevOps teams**, who run the workflows as infrastructure, with
  revisions, promotion, production state and an audit trail;
- **domain experts**, who know what a good answer looks like and say so in
  benchmarks.

Azathoth then finds the models that pass those benchmarks, at the latency and
cost the team targets. Deploying them stays a deliberate step.

```text
engineers ──► tools (code, tests)
                 │
                 ▼
platform & domain teams ──► workflows (composed documents)
                                 │
                                 ▼
                       benchmarks ──► optimize ──► promote ──► production
```

Writing code should be for tools, not for LLM workflows.

## Why Measure?

AI applications routinely make decisions such as:

- which model should handle a request;
- which prompt should be used;
- how context should be constructed;
- whether tools are required;
- how a task should be decomposed;
- what should happen when a step fails;
- which model substitutions remain legal;
- how candidate workflows compare;
- what should be promoted; and
- which workflow performs best under quality, reliability, latency, and cost constraints.

Those decisions are usually encoded manually or buried inside one mutable agent loop.

Azathoth treats them as explicit empirical and operational problems.

The framework separates durable intent, runtime composition, execution, evaluation, experimentation, optimization, and production authority so each layer can evolve independently while remaining reproducible, inspectable, and testable.

The important distinctions are:

```text
durable intent
    ≠
runtime implementation

execution
    ≠
evaluation

evaluation
    ≠
scoring

scoring
    ≠
optimization

optimization
    ≠
promotion

promotion
    ≠
production invocation

historical deployment
    ≠
current production authority
```

## Design Principles

Azathoth is built around a few core principles.

### Evidence over intuition

Optimization decisions should be backed by recorded execution and evaluation evidence.

A candidate is not better because an optimizer proposed it.

It must return through execution, evaluation, scoring, and empirical comparison.

### Immutable domain models

Important configuration, execution, evaluation, experiment, and audit artifacts are immutable so evidence remains reproducible and inspectable.

### Provider independence

Durable workflows describe model intent and requirements without persisting live provider clients.

Provider-specific implementations are attached during runtime composition.

### Explicit boundaries

Context, strategy behavior, execution, evaluation, scoring, ranking, experimentation, optimization, runtime composition, persistence, and production authority remain separate responsibilities.

### Deterministic infrastructure

The surrounding optimization substrate should remain deterministic wherever possible even when the models being evaluated are not.

### Replaceable optimization

Optimization policy remains separate from deterministic execution, evaluation, scoring, ranking, and experimentation.

Applications may provide their own optimization implementations through Azathoth's public optimization interfaces.

### Explicit production authority

Production does not mean:

```text
latest optimizer winner

latest configured workflow

latest historical revision

currently cheapest model
```

Production means:

```text
current WorkflowProductionState
```

Changes to that state happen through explicit promotion.

## Architecture

At the highest level:

```text
                              GOALS
                                │
                                ▼
                      durable objective intent
                                │

                         WORKFLOW DEFINITION
                                │
                                ▼
                      WorkflowSpecification
                                │
                                ▼

                         RUNTIME COMPOSITION
                  ┌─────────────┼─────────────┐
                  ▼             ▼             ▼
               models         tools        context
                  │             │             │
                  └─────────────┼─────────────┘
                                ▼
                       WorkflowCandidate
                                │
                                ▼

                            EXECUTION
                                │
                                ▼
                          WorkflowRun
                                │
                                ▼

                           EVALUATION
                                │
                                ▼
                       evaluation evidence
                                │
                                ▼

                    SCORING / EXPERIMENTATION
                                │
                                ▼
                       empirical evidence
                                │
                                ▼

                          OPTIMIZATION
                                │
                                ▼
                     candidate generation
                                │
                                ▼

                     EXPLICIT PRODUCTION
                                │
                   ┌────────────┴────────────┐
                   ▼                         ▼
       WorkflowProductionState   WorkflowProductionRevision
           execution authority         audit history
                   │
                   ▼
          ProductionInvocation
                   │
                   ▼
              WorkflowRun
```

The system deliberately separates:

```text
WorkflowSpecification
    durable orchestration intent

WorkflowCandidate
    executable realization

WorkflowRun
    empirical execution evidence

EvaluationResult
    judgment

WorkflowOptimizationSession
    empirical search

WorkflowProductionState
    current production authority

WorkflowProductionRevision
    deployment audit history

ProductionInvocation
    external production call
```

Each artifact is allowed to mean one thing.

## The Core Lifecycle

### 1. Define

A `WorkflowSpecification` describes durable workflow intent.

```text
WorkflowSpecification
├── metadata
└── steps
    ├── prompt-backed behavior
    ├── tool-backed behavior
    ├── dependencies
    ├── inputs
    ├── outputs
    ├── conditions
    ├── retry policy
    └── failure policy
```

The specification does not persist live provider clients or runtime implementations.

### 2. Generate

Runtime composition turns durable intent into an executable `WorkflowCandidate`.

```text
WorkflowSpecification
        │
        +
current ModelCatalog
        │
        +
authorized ModelPortfolio
        │
        +
LanguageModelRegistry
        │
        +
tool catalogs
        │
        ▼
WorkflowCandidate
```

This is where durable requirements meet what the current process can actually execute.

### 3. Execute

`WorkflowRunner` executes the candidate and records a `WorkflowRun`.

```text
WorkflowCandidate
        │
        ▼
WorkflowRunner
        │
        ▼
WorkflowRun
```

Execution records what happened.

It does not decide whether the result was correct.

### 4. Evaluate

Expected outcomes and evaluators judge observed results.

```text
ExpectedOutcome
       +
actual output
       │
       ▼
Evaluator
       │
       ▼
EvaluationResult
```

Evaluation is independent from execution.

### 5. Experiment

Workflow experiments compose execution, evaluation, scoring, and ranking.

```text
Workflow Candidates
        │
        ▼
WorkflowExperimentRunner
        │
        ├── execute
        ├── evaluate
        ├── score
        └── rank
        │
        ▼
WorkflowExperimentResult
```

Experiments produce empirical evidence about a candidate population.

They do not generate new candidates.

### 6. Optimize

Optimization consumes experiment evidence and proposes a next population.

```text
WorkflowExperimentResult
          +
Current Candidates
          │
          ▼
   WorkflowOptimizer
          │
          ▼
WorkflowOptimizationResult
```

Azathoth includes:

```text
ReplayWorkflowOptimizer

ModelSubstitutionWorkflowOptimizer
```

Model substitution can explore strictly cheaper legal model bindings.

A cheaper candidate is not automatically trusted.

It must be executed and evaluated empirically.

The optimization report names the winner of each generation and of the final
evaluation, and the model each of its prompt steps ran on. The final
evaluation's winner, or the last generation's when no final evaluation was
needed, is the session's winner. To deploy the winner, promote it by its experiment
ID: promotion rebuilds it from the workflow's current revision and pins each
prompt step to the model it was measured on (ADR 0092). To make those models
part of the workflow itself, pin them as fixed selections in a new revision.
A fixed selection is never substituted, so a pinned step stays exactly as
measured.

Before promoting, `experiment compare <EXPERIMENT_ID>` sets the winner beside
what promoting would replace: what production runs now, or the configured
candidate when production runs nothing the experiment measured. It says what
a run cost and took on each side, measured from the case runs the experiment
kept, what the winner saves per run, and that saving projected over
production's invocations in the last 30 days, which is a projection and not a
measurement: the benchmark's cases may not be production's inputs.

### 7. Promote

Production changes are explicit.

```text
WorkflowCandidate
        │
        ▼
explicit promotion
        │
        ├── WorkflowProductionState
        └── WorkflowProductionRevision
```

`WorkflowProductionState` is the current durable production execution authority.

`WorkflowProductionRevision` is immutable deployment history.

A revision is not an active pointer.

### 8. Invoke

External production calls execute active production state.

```text
ProductionInvocation
        │
        ▼
WorkflowProductionState
        │
        ▼
production execution
        │
        ▼
WorkflowRun
        │
        ▼
ProductionInvocationResult
```

The invocation is durably associated with the run it produced.

## Core Concepts

### Context

`Context` is an immutable ordered history of `ContextEvent` objects.

```python
from azathoth.context import Context, ContextEvent

context = Context()

context = context.append(
    ContextEvent(
        event_type="request.received",
        payload={
            "text": "What is the answer?",
        },
        producer="example",
    )
)
```

Appending information returns a new context rather than mutating shared state.

See [`azathoth.context`](../src/azathoth/context/README.md).

### Goals

`Goal` defines stable objective intent.

```text
Goal
├── name
├── description
├── success criteria
└── constraints
```

Goals describe what should be achieved.

They do not contain executable strategy, evaluator, workflow, model, or optimizer policy.

A goal is not revised. Importing one already kept, unchanged, keeps
nothing, and another goal with its ID is refused, so a goal never changes
under what was measured against it.

See [`azathoth.goals`](../src/azathoth/goals/README.md).

### Strategies

A strategy is an executable operation with stable metadata.

```text
Context
   │
   ▼
Strategy
   │
   ▼
StrategyOutcome
```

Strategies own behavior.

They do not own workflow orchestration, retries, evaluation, ranking, or production deployment.

See [`azathoth.strategies`](../src/azathoth/strategies/README.md).

### Execution

`StrategyExecutor` records successful strategy execution.

```text
Strategy
   │
   ▼
StrategyExecutor
   │
   ▼
ExecutionResult
```

Execution results record strategy identity, output, metrics, context transition, and timing.

Execution says what happened.

See [`azathoth.execution`](../src/azathoth/execution/README.md).

### Evaluation

Evaluation compares an actual result with an expected outcome.

```text
ExpectedOutcome
       +
Actual Result
       │
       ▼
Evaluator
       │
       ▼
EvaluationResult
```

Evaluation says how well an observed output satisfied an expectation.

It remains separate from workflow scoring.

See [`azathoth.evaluation`](../src/azathoth/evaluation/README.md).

## Prompting and Models

Prompt-backed steps separate durable intent from executable provider behavior.

```text
PromptStrategySpec
        │
        ▼
model selection
        │
        ▼
candidate generation
        │
        ▼
PromptStrategy
```

Configured prompt steps may use:

```text
PortfolioModelSelection

FixedModelSelection
```

Portfolio selection allows Azathoth to choose among authorized, current, executable models satisfying the declared requirements.

Fixed selection means exactly the requested provider/model identity.

Fixed intent does not silently fall back to the portfolio.

See [`azathoth.prompting`](../src/azathoth/prompting/README.md).

## Providers

The provider architecture distinguishes current provider truth, historical observation, organizational authorization, metadata, and executable implementations.

```text
ProviderModel
    current provider truth

ProviderModelObservation
    historical provider evidence

ModelCatalog
    current normalized metadata

ModelPortfolio
    organizational authorization

LanguageModelRegistry
    executable implementations
```

Therefore:

```text
history
    ≠
current state

availability
    ≠
authorization

metadata
    ≠
executability
```

Azathoth includes two providers behind provider-neutral interfaces: OpenRouter,
and Amazon Bedrock (ADR 0103), each with model discovery and execution.

See [`azathoth.providers`](../src/azathoth/providers/README.md).

## Heterogeneous Model Execution

Model-backed workflow steps do not share one required global model.

```text
Workflow
│
├── Step A
│   └── model selection A
│
├── Step B
│   └── model selection B
│
└── Step C
    └── model selection C
```

Candidate generation resolves each prompt-backed step independently.

This allows one workflow to use different models for different responsibilities.

## Tools

The tools package separates capability contracts from executable implementations.

```text
ToolRequirement
       │
       ▼
ToolDefinition
       │
       ▼
ToolImplementation
       │
       ▼
ToolExecutor
       │
       ▼
ToolStrategy
```

Capability resolution determines what capability satisfies a requirement.

Implementation resolution determines how that capability can execute.

The subsystem also supports durable tool test cases and deterministic verification.

See [`azathoth.tools`](../src/azathoth/tools/README.md).

Azathoth ships a standard tool library in the package: `run_workflow` and
`loop_workflow`, which compose workflows from other workflows, and
`json_select`, `json_object`, `json_merge` and `validate_json`, which reshape
and check the JSON that passes between steps, and `chunk_text`, `join_text`
and `render_template`, which split, join and fill in text. Standard tools
reach a database the same way as every other tool, by a recorded import, which
`azathoth init` and `azathoth tool install-standard` perform. See
[`azathoth.standard`](../src/azathoth/standard/README.md).

## Tool-Backed Workflows

Durable tools can execute as ordinary workflow steps.

```text
ToolRequirement
      │
      ▼
ToolDefinition
      │
      ▼
resolved ToolImplementation
      │
      ▼
ToolStrategy
      │
      ▼
WorkflowValue
```

Tool-backed steps participate in the same dependency, value-binding, retry, failure, and conditional-execution infrastructure as prompt-backed steps.

## Workflows

A workflow specification describes a dependency graph without embedding executable runtime instances.

```text
WorkflowSpecification
        │
        ▼
candidate generation
        │
        ▼
WorkflowCandidate
        │
        ▼
WorkflowRunner
        │
        ▼
WorkflowRun
```

Workflow steps can declare:

- dependencies;
- input bindings;
- exported values;
- conditions;
- retry policies; and
- failure policies.

Execution proceeds in dependency-safe layers while preserving deterministic evidence ordering.

See [`azathoth.workflows`](../src/azathoth/workflows/README.md).

## Values, Prompts and Replies

Steps pass values by name. A step declares the outputs it produces, and later
steps bind them as inputs. An input can also be a constant written in the
workflow document, such as a child workflow's ID (ADR 0094):

```json
{"name": "chapter_workflow_id", "source": {"value": "<CHILD_WORKFLOW_ID>"}}
```

Prompt templates can use inputs directly:

```json
{"variable_name": "plan", "input_name": "plan"}
```

Structured values reach the model as JSON (ADR 0087).

A prompt step can declare that its reply is JSON:

```json
"output_format": "json"
```

The reply is then parsed before later steps read it, so a step can use one
field of it, such as a plan's chapters or a ticket's category (ADR 0088).

A value can also be referenced by name alone. The first step, in declared
order, that actually produced it supplies it. That is how a primary and a
fallback, or one of several conditional branches, feed the same consumer
(ADR 0080).

## Workflow Inputs

A workflow's external input is either a value or a reference to content,
and always has a media type (ADR 0096):

```json
{"value": {"text": "the old ones wait"}, "media_type": "application/json"}
{"uri": "file:///Users/you/chapter.md", "media_type": "text/markdown"}
```

A PDF or an image (`application/pdf`, `image/png`, `image/jpeg`,
`image/webp`) is binary content: it is checked against its media type's
signature, kept, and given to the workflow as a content handle naming its
digest, media type and size, never as its bytes (ADR 0112):

```json
{"content": {"digest": "<SHA-256>", "media_type": "application/pdf", "size_bytes": 482113}}
```

References are resolved at the edge, by the command that received them,
before the run starts, so steps only ever see values. JSON content is parsed
and text content becomes a string. Each entry point decides which URI
schemes it accepts: the CLI accepts `file://`, and the queue worker `s3://`
from the buckets and prefixes it is allowed (ADR 0108). Resolved content is
capped, at 10 MiB unless a worker sets its own cap of up to 100 MiB.

The resolved content is kept in a content-addressed store, by the SHA-256
digest of its bytes, and the run records a `workflow.input.resolved` event
with the reference's URI, media type, size and digest, and, for `s3://`,
the `VersionId` and `ETag` of the object read. A job's inline input may hold
a document as base64, and any inline input may name its `origin`, where its
content durably lives; an inline input that is binary or names an origin is
recorded too, marked `inline`. Any other inline input records exactly the
`workflow.input.received` event it always has. The
store is a table in the database, or, with `AZATHOTH_CONTENT_STORE`, a
bucket in S3. The CLI accepts local files:

```bash
azathoth workflow run <WORKFLOW_ID> --input-file chapter.md
```

The cap is for content the engine resolves into a run, not for the data a
workflow processes. Larger data goes by pointer: the input names an object
in S3, `split_s3_object` streams it into chunks, `map_workflow` runs a child
over them, and each child reads its own with `read_s3_object`.

See [`azathoth.inputs`](../src/azathoth/inputs/README.md).

## Citations

Azathoth locates; models only cite (ADR 0113). A tool divides content into
segments, spans of its text with IDs such as `s2` or, on a PDF, `p3.s12`. A
citation names a segment and quotes it, and Azathoth checks the quote
against that segment alone, never trusting a page number or a location a
model writes. A quote found is `verified`, or `verified_normalized` when it
matches only once whitespace, quotes and dashes are normalized; otherwise
the check records `quote_not_found` or `unknown_segment`.

A verified citation is anchored by W3C Web Annotation selectors, under the
model's own names, so a reviewer's tools read them as they stand: the
source's exact text with the text around it, its position in Unicode code
points, and for a PDF its page and box. The anchor names the content's
digest, its origin, and the extraction it was found in, which is kept in
the content store, so any anchor can be checked again later.

See [`azathoth.citations`](../src/azathoth/citations/README.md).

## Child Workflows and Loops

A workflow is a directed acyclic graph: each step runs at most once per run.
Larger behavior is built by composing workflows, not by adding control flow:

- **child workflows**: the `run_workflow` tool invokes another workflow's
  production state and returns its result (ADR 0084);
- **loops**: the `loop_workflow` tool invokes a child once per iteration and
  carries plain JSON state between iterations, until the child says it is
  done or a limit is reached (ADR 0090);
- **maps**: the `map_workflow` tool invokes a child once per item of a list,
  several at a time, and returns the results in the list's order (ADR 0106).

Each tool runs its children in the parent's process, unless the step names
the `process` runtime, which gives each child a process of its own
(ADR 0159). Every child invocation is a production invocation with its own
run, so each piece can be inspected, benchmarked, optimized and promoted on
its own. Each
child also records its lineage in its initial context: its depth, the step
and run that started it, and the root of its tree (ADR 0104). Loops are
bounded by an iteration limit and a time budget, maps by an item limit, a
concurrency limit and a time budget, and every child by the engine's 8-level
depth limit.
The budget is a loop or map setting, bounded by the tool's own timeout
(ADR 0093).

There is no loop construct in the engine. Keeping the graph acyclic keeps
run records, conditions, benchmarks and optimization simple, and repetition
lives in a tool.

## Resuming Interrupted Runs

A run is journaled while it executes: each attempt as it starts and
finishes, each layer as it commits. One process holds a run at a time, under
a lease it keeps renewing. A run whose process stopped, from Ctrl-C, SIGTERM,
a crash or a lost machine, resumes where it stopped, under the same run ID
(ADR 0105):

```bash
azathoth run resume <RUN_ID>
azathoth invocation resume <INVOCATION_ID>
```

Committed layers and finished attempts are reused, and only the attempt in
flight runs again. The composition tools invoke every child under a key of
the step attempt, and every loop iteration under its own, so a resumed
parent reuses the children it already ran: a loop or a map resumed halfway
carries on from where it was. `job run` resumes an interrupted invocation under its key
by itself. `run children <RUN_ID>` lists what a run's steps started.

## Running Jobs From a Queue

`azathoth worker run` takes job requests from an Amazon SQS queue and runs
them one at a time, as `job run` would (ADR 0107):

```bash
azathoth worker run --queue-url <QUEUE_URL>
```

A message is deleted once its job's result is final, and left to come back
while another process still holds its run. A worker stopped with SIGTERM
hands its job back to the queue at once, and a worker that dies leaves it to
come back on its own; either way the next worker resumes the run from its
journal. A deployment scales by running more workers over one queue and one
PostgreSQL database.

One CloudFormation template deploys them on AWS Fargate, with the queues, a
dead-letter queue, a content bucket, scaling on the backlog and IAM that
grants exactly the calls the workers make (ADR 0109). See
[Running on AWS](aws.md).

## Benchmarks and Judges

A benchmark case pairs an input with an expected outcome and a comparison:

- **exact**: the result must equal the expected value;
- **normalized**: equal after ignoring letter case and surrounding
  whitespace;
- **schema**: the result must validate against a JSON Schema;
- **semantic**: a language-model judge decides whether the result meets a
  described expectation.

Judges form a durable rotation of authorized models. Each semantic case is
always assigned the same first judge, so candidates are compared like with
like. Judge cost is recorded as Azathoth's own, never as the workflow's.

Benchmarks grow from use. A run marked bad, with its corrected output, becomes
a new case through `benchmark add-case --from-run`.

A benchmark starts empty with `benchmark create --name <NAME> --description
<TEXT>`. `benchmark edit-case` changes what a case expects and how it is
judged, and `benchmark remove-case` removes one; each saves the benchmark's
next revision, so earlier revisions, and every execution that ran them, keep
the case as it was. A case keeps its input and where it came from, and its
label may be raised but never lowered.

## Comparing Revisions

Every import of a workflow, a tool version or a benchmark is a numbered
revision, and `workflow diff`, `tool diff` and `benchmark diff` say what
differs between any two: each value changed, added or removed, by where it
is in the document. Nothing is guessed: a step inserted first reads as each
step changing, so what is printed is exactly what differs where. A caller
who may not read restricted data is shown where a restricted case changed,
never what it holds.

## Durable Execution Evidence

Completed workflow runs are durable evidence.

```text
WorkflowRun
    │
    ├── step execution results
    ├── attempts
    ├── failures
    ├── values
    ├── contexts
    └── timing
```

Later judgments remain separate artifacts.

```text
                    WorkflowRun
                    /         \
                   ▼           ▼
          Run Evaluation    Run Feedback
          machine judgment  human/app judgment
```

Recording later feedback or evaluation does not mutate the original execution evidence.

## Workflow Benchmarks

Azathoth can execute reusable benchmark datasets against workflow candidates.

```text
BenchmarkDataset
        │
        ▼
Workflow Candidates
        │
        ▼
Execution
        │
        ▼
Evaluation
        │
        ▼
Workflow Scorecards
        │
        ▼
Ranking
```

Benchmark datasets preserve versioned reusable workloads consisting of inputs, expected outcomes, case identity, and metadata.

See [`azathoth.evaluation`](../src/azathoth/evaluation/README.md).

## Workflow Experiments

Workflow experiments record empirical comparisons between candidate workflows.

```text
candidate executions
        +
evaluations
        │
        ▼
scorecards
        │
        ▼
ranking
        │
        ▼
WorkflowExperimentResult
```

Experiments produce evidence.

They do not mutate candidate definitions or choose what production executes.

## Empirical Workflow Optimization

Azathoth includes a model-substitution optimizer capable of exploring strictly cheaper legal model bindings.

```text
empirical winner
      │
      ▼
cheaper legal substitutions
      │
      ▼
execute
      │
      ▼
evaluate
      │
      ▼
score
      │
      ▼
rank
```

The optimizer does not declare its proposals better.

Existing experiment infrastructure must prove that empirically.

Optimization policy remains replaceable through the `WorkflowOptimizer` protocol.

See [`azathoth.optimization`](../src/azathoth/optimization/README.md).

## Runtime Composition

Durable configuration and process-local implementations are composed through `AzathothRuntime`.

```text
reconstructed catalogs
        +
current provider state
        +
runtime implementations
        │
        ▼
AzathothRuntime
        │
        ▼
workflow ID
        │
        ▼
WorkflowCandidate
```

The runtime does not own persistence.

It does not execute workflows.

It provides one immutable process-local composition snapshot for turning configured workflow identities into executable candidates.

See [`azathoth.runtime`](../src/azathoth/runtime/README.md).

## Production

Azathoth's production model is deliberately explicit.

### Production State

`WorkflowProductionState` records current intended production behavior.

For prompt-backed production steps:

```text
fixed primary model
        │
        ├── available ──► execute
        │
        ▼
ordered explicit substitutes
        │
        ├── available ──► execute
        │
        ▼
explicit failure
```

Production does not silently return to portfolio selection.

### Production Revisions

Promotion also records immutable deployment history:

```text
WorkflowProductionRevision
```

But:

```text
WorkflowProductionRevision
    ≠
execution authority
```

Revisions are the audit log of deployments.

`WorkflowProductionState` is what production executes.

### Production Invocations

Production calls are represented by durable `ProductionInvocation` objects.

```text
ProductionInvocation
        │
        ▼
WorkflowProductionState
        │
        ▼
WorkflowRun
```

Azathoth records the durable relationship between the external invocation and the run it produced.

## Spend

Every model call records what it cost and how that is known: `billed`, when
its provider reported the charge, as OpenRouter does, or `estimated`, when
Azathoth priced it from a price its operator configured, as Bedrock's are.
A call with no price is unpriced, which is unknown, never free.

`azathoth spend` adds the calls up, by day, week or month in a time zone, and
by workflow, model, provider or source: a run, a production invocation, or a
judge. Each call is counted once, so a child run's cost belongs to the child,
on its own model, not to the step that started it. Billed and estimated
dollars are always shown apart, and `--output csv` takes them to a
spreadsheet.

## Package Guide

Detailed architecture lives with each major package.

| Package | Responsibility |
| --- | --- |
| [`azathoth.cli`](../src/azathoth/cli/README.md) | Installed operator surface and runtime bootstrap |
| [`azathoth.context`](../src/azathoth/context/README.md) | Immutable event-backed working context |
| [`azathoth.inputs`](../src/azathoth/inputs/README.md) | External inputs as values or references, media types, resolution and the content store |
| [`azathoth.citations`](../src/azathoth/citations/README.md) | Source anchors as W3C Web Annotation selectors, and checking citations against them |
| [`azathoth.jobs`](../src/azathoth/jobs/README.md) | The versioned job envelope: one request and one result per invocation |
| [`azathoth.worker`](../src/azathoth/worker/README.md) | The queue worker: job requests from SQS, settled by their results |
| [`azathoth.goals`](../src/azathoth/goals/README.md) | Durable objective intent |
| [`azathoth.strategies`](../src/azathoth/strategies/README.md) | Executable strategy contracts and outcomes |
| [`azathoth.execution`](../src/azathoth/execution/README.md) | Strategy execution evidence |
| [`azathoth.costs`](../src/azathoth/costs/README.md) | How a model call's cost is known: billed or estimated |
| [`azathoth.budgets`](../src/azathoth/budgets/README.md) | The spend ledger of every model call, the meter every call is asked through, and the budgets that cap it |
| [`azathoth.wiki`](../src/azathoth/wiki/README.md) | The wiki's mechanics: submissions, verdicts, what stands, compartments, pages worked out from claims, the seams judging workflows reach it through, and running the judge and weigher it names, judging again what a changed claim breaks |
| [`azathoth.evaluation`](../src/azathoth/evaluation/README.md) | Expected outcomes, evaluators, evidence, and benchmarks |
| [`azathoth.prompting`](../src/azathoth/prompting/README.md) | Prompt specifications, bindings, model selection, and executable prompt strategies |
| [`azathoth.providers`](../src/azathoth/providers/README.md) | Provider truth, model metadata, authorization, discovery, and executable registries |
| [`azathoth.tools`](../src/azathoth/tools/README.md) | Durable tool capabilities, implementations, execution, and verification |
| [`azathoth.standard`](../src/azathoth/standard/README.md) | The standard tool library that ships in the package |
| [`azathoth.workflows`](../src/azathoth/workflows/README.md) | Workflow definition, execution, evidence, experiments, and production |
| [`azathoth.optimization`](../src/azathoth/optimization/README.md) | Empirical candidate generation and optimization |
| [`azathoth.runtime`](../src/azathoth/runtime/README.md) | Process-local executable composition |
| [`azathoth.persistence`](../src/azathoth/persistence/README.md) | Durable state in SQLite or PostgreSQL: locations, the schema, transactions and the repositories |
| [`azathoth.telemetry`](../src/azathoth/telemetry/README.md) | Opt-in OpenTelemetry tracing of jobs, invocations, runs and steps |

Architectural decisions are recorded under [`docs/adrs`](adrs/README.md).
