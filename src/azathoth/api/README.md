# Service API

`azathoth.api` is Azathoth's public service layer (ADR 0120): the one
surface the command line, azathoth-mcp and the local editor call. It is
stable from 1.4.0, under Azathoth's 1.x compatibility promise: within 1.x it
grows only by additions, and anything removed waits for 2.0, after a minor
release that warns of it.

```python
from azathoth import api

with api.open("azathoth.db") as instance:
    description = instance.describe()

print(description.model_dump_json())
```

`api.initialize(database)` does what `azathoth init` does: it creates an
SQLite file, or creates or upgrades a PostgreSQL schema, and installs the
standard tool library, returning an `Initialization` that says which, and
which tools it installed. Running it again is always safe.

`api.open(database)` opens the instance one database holds, named as
`AZATHOTH_DATABASE` names it: an SQLite file's path, or a `postgresql://`
URL. Opening never creates or changes a database; `azathoth init` does.
Calls run synchronously on the caller's thread.

## Values

Every value the API returns is an `ApiModel`: frozen, closed to unknown
fields, and its own JSON, so `model_dump(mode="json")` can be sent as it is.
None of them is one of Azathoth's internal models.

`describe()` returns an `InstanceDescription`: the database as messages name
it (a PostgreSQL URL without its password), whether it is SQLite or
PostgreSQL, the Azathoth version, the schema version it uses, and the API's
stability, `provisional` or `stable`.

## Browsing

`instance.workflows`, `instance.tools` and `instance.benchmarks` read
durable state only, so no provider is reached and no credential is needed.

```python
from uuid import UUID

from azathoth import api

workflow_id = UUID("11111111-1111-1111-1111-111111111111")

with api.open("azathoth.db") as instance:
    summaries = instance.workflows.list()
    latest = instance.workflows.get(workflow_id)
    second = instance.workflows.get(workflow_id, revision=2)
    history = instance.workflows.history(workflow_id, limit=5)
```

| Call | Returns |
| --- | --- |
| `workflows.list()` | Every workflow at its latest revision, in first-import order. |
| `workflows.get(id, revision=None)` | One revision with its importable document, the latest by default. |
| `workflows.history(id, limit=None)` | Its revisions, newest first. |
| `workflows.export(id, revision=None)` | A `DocumentExport` of one revision, as `workflow export` prints it (ADR 0133). |
| `workflows.compare_revisions(id, before, after)` | A `RevisionComparison` of two revisions, as `workflow diff` prints it. |
| `tools.list()` | Every exact tool version at its latest revision. |
| `tools.versions(id)` | Each version of one tool at its latest revision, as `tool versions` lists them. |
| `tools.get(id, version, revision=None)` | One revision of one exact version, with its document. |
| `tools.definition(id, version)` | The `ToolDefinitionDetail` the version has now, with its input and output schemas, as `tool show` shows it (ADR 0140). |
| `tools.implementations(id, version)` | Each `ToolImplementationSummary` of one exact version, as `tool implementations` lists them. |
| `tools.implementation(implementation_id)` | One `ToolImplementationDetail`, adding what it runs: its entrypoint, command, timeout, environment, MCP binding and source; what it may do; and the labels of the data it may be given, and what says so (ADR 0163). |
| `tools.refused_side_effects()` | Each `ToolSideEffectRefusal`: a side effect this instance runs no tool to do, who refused it and when, as `azathoth tool refuse` lists them (ADR 0163). |
| `tools.refuse_side_effects(side_effects)` | Refuses to run any tool that may do these, as `azathoth tool refuse --side-effects` does; a tool that declares nothing may do anything. Returns every refusal. |
| `tools.allow_side_effects(side_effects)` | Allows tools that may do these to run again, as `azathoth tool allow` does. Returns every refusal that stands. |
| `tools.declare_data_labels(implementation_id, data_labels)` | Declares the labels of the data one implementation may be given here, as `azathoth tool policy` does, outranking its own; `None` clears them. Returns its `ToolImplementationDetail`. |
| `tools.test_cases(id)` | Each `ToolTestCaseSummary` of one tool, of every version, as `tool test-cases` lists them. |
| `tools.test_case(test_case_id)` | One `ToolTestCaseDetail`, adding its description, inputs and expected output. |
| `tools.history(id, version=None, limit=None)` | Its revisions newest first, of one version when it is named. |
| `tools.export(id, version, revision=None)` | A `DocumentExport` of one revision of one exact version. |
| `tools.compare_revisions(id, version, before, after)` | A `RevisionComparison` of two revisions of one exact version. |
| `tools.from_mcp(tool, url=None, command=(), authorization=None, grants=(), timeout_seconds=None)` | A `DocumentExport` of the tool an MCP server serves, pinned as it serves it now, as `tool from-mcp` prints it; nothing is imported. |
| `tools.install_standard()` | Each `StandardTool` of the standard library, installed as `tool install-standard` installs it; installing again changes nothing. |
| `benchmarks.list()` | Every benchmark dataset at its latest revision. |
| `benchmarks.get(id, revision=None)` | One revision with its document, the latest by default. |
| `benchmarks.history(id, limit=None)` | Its revisions, newest first. |
| `benchmarks.export(id, revision=None)` | A `DocumentExport` of one revision, with its `sensitivity`. |
| `benchmarks.compare_revisions(id, before, after, include_restricted=True)` | A `RevisionComparison` of two revisions; without `include_restricted`, a restricted case's values are withheld. |
| `benchmarks.cases(id, revision=None)` | Each `BenchmarkCaseSummary` of a revision, in order: its comparison, label, description, and where it came from, `run`, `file` or `json` (ADR 0130). |
| `benchmarks.case(id, case_id, revision=None)` | One `BenchmarkCaseDetail`, adding its input, expected value, citations, input provenance and metadata. |

`import_document(document)` on each of the three appends the next revision,
as the matching `import` command does, and returns it as `get` would. The
document is its JSON text, or its JSON values. A document that is not one,
a workflow that declares no result, a tool implementation in a runtime
Azathoth cannot run, or a tool artifact that belongs to another tool or
version is refused with `InvalidDocumentError`, and nothing is saved.

`workflows.check(document)` says whether importing a workflow document would
accept it, saving nothing. Its `problems` are every reason it would not,
each with its `message`, its `location` in the document, and the `step_id`
of the step it is in. A step is checked as the kind of step it most nearly
is, so a prompt step missing its model selection is not also told it lacks
a tool; a rule of the whole workflow is checked once every part is valid on
its own (ADR 0121).

Each value carries its `revision`: the number, the content digest, when it
was imported (`None` for revisions from before 1.1), and `identical_to`, the
earliest earlier revision with the same content when the import reverted to
one. A `get` also carries `latest_number` and the `document`, exactly what
the matching `import` command accepts. A benchmark also carries its
`sensitivity`, the most sensitive of its cases' labels (ADR 0123).

A `DocumentExport`'s `text` is exactly what the matching `export` command
prints, so importing the latest revision's export again appends nothing,
and its `file_name` suggests a file for it, such as
`word-count-1.0.0.r3.tool.json`; one made from an MCP server has no
revision yet, as `search-1.0.0.tool.json`. A benchmark's export carries its
label, so a caller can say it holds restricted data.

A `RevisionComparison` names both revisions, says whether they are
`identical`, by content digest, and lists each `RevisionChange` in document
order: its `kind`, `added`, `removed` or `changed`, its RFC 6901 JSON
`pointer`, and its `before` and `after` values. Objects are compared key by
key and lists item by item, so a case inserted first reads as each case
changing; nothing is guessed. Without `include_restricted`, which is the
`read_restricted` action, a restricted case's input, provenance, expected
value and citations are `None` and the change is `withheld`.

`tools.from_mcp` names the server by its `url` or by the `command` that
starts it, never both (`InvalidArgumentError`); a tool the server does not
serve is a `NotFoundError`, and a server that cannot be reached or listed,
or needs an authorization variable that is not set, is an
`McpUnavailableError`. Import the document with `import_document` once it
has been read.

Each value's `command` is the `azathoth` command that shows the same thing:
`workflow show` and `benchmark show`, with `--revision` for a revision named
by number, and `tool show --version` for a tool version, or
`tool export --version --revision` for one of its revisions, since
`tool show` cannot select a revision.

## Models and the Portfolio

An instance asks no model provider anything unless it is opened with
`ProviderSettings`. `ProviderSettings.from_environment()` reads
`OPENROUTER_API_KEY` and the Bedrock variables as the command line does;
nothing is reached, and boto3 is not imported, until a call needs a
provider's models.

```python
from azathoth import api

with api.open("azathoth.db", providers=api.ProviderSettings.from_environment()) as instance:
    models = instance.models.list()
    entry = instance.portfolio.add("openrouter/openai/gpt-4o-mini")
    removal = instance.portfolio.remove("openrouter/openai/gpt-4o-mini")
```

| Call | Does | Asks providers |
| --- | --- | --- |
| `models.list()` | Every model the providers serve now, provider by provider. | Yes |
| `models.get(identifier)` | One of them. | Yes |
| `models.usage(identifier)` | A `ModelUsage`: each workflow that configures the model, where its production uses it, and the runs that called it, as `model usage` prints it (ADR 0133). | No |
| `tools.usage(id)` | A `ToolUsage` of one tool identity, the same of a tool, with the names its versions are required by. | No |
| `models.embed(identifier, texts, dimensions=None)` | `Embeddings`: an embedding model's vector for each text, in their order, of one dimension, with the tokens read and the cost (ADR 0151). The model need not be authorized. | Yes |
| `models.matching(requirements, sensitivity=None, scope="portfolio")` | The portfolio's models that meet a step's requirements, in the order a run tries them; with `sensitivity`, only those that may receive input so labelled; with `scope="catalog"`, every served model that meets them, each marked `authorized` or not. | Yes |
| `providers.list()` | A `ProviderStatus` for every provider Azathoth knows, in order: its name, whether this instance's settings turn it on, the names of the variables it reads and its guide, never what they hold (ADR 0154). | No |
| `portfolio.list()` | Every authorized model, in the order authorized. | No |
| `portfolio.add(identifier, data_policy=...)` | Authorizes a model a provider serves now. | Yes |
| `portfolio.set_data_policy(identifier, data_policy)` | Declares what its provider does with data, as `azathoth model policy` does. | No |
| `portfolio.remove(identifier, force=False)` | Removes a model, as `azathoth model deauthorize` does. | No |

Listing models records what each provider reports, as `azathoth model list`
does. A model's `authorized` says whether it is in the portfolio. Whatever a
provider does not publish, such as a context window or a price, is `None`.

A `PortfolioEntry` holds its `data_policy`, a `DataPolicy` of two
`PolicyAnswer`s, `retains_data` and `trains_on_data`, each `yes`, `no` or
`unknown` (ADR 0123). Both are unknown until declared, by `add` or by
`set_data_policy`, which replaces the policy and raises `NotFoundError` for a
model not authorized. `receives_restricted` says whether the model may be
sent restricted input: only when both answers are `no`.
`policy_declared_by` and `policy_declared_at` say who last declared the
policy, as the author the instance records, and when; both are None for a
policy never declared.

```python
instance.portfolio.set_data_policy(
    "openrouter/openai/gpt-4o-mini",
    api.DataPolicy(retains_data=api.PolicyAnswer.NO, trains_on_data=api.PolicyAnswer.NO),
)
```

`portfolio.remove` keeps a model that active production uses, raising
`ModelInUseError`, whose `dependents` names each workflow and step; with
`force=True` the model is removed and its `dependents` are returned. A
semantic judge is always kept until it leaves the judge rotation.

A usage is the `read_catalog` and `read_runs` actions. A model nothing uses
has no workflows, and is not an error; a tool nothing defines and no run
executed is a `NotFoundError`.

## Goals

`instance.goals` keeps the reusable goals strategies are measured against
(ADR 0133). A goal is not revised.

| Call | Returns |
| --- | --- |
| `goals.list()` | Each `GoalSummary`, in import order. |
| `goals.get(goal_id)` | One `GoalDetail`, adding its success criteria, constraints and document. |
| `goals.import_document(document)` | A `GoalImport`, as `goal import` does. |

Importing is the `import_goal` action. A document that is not a goal is an
`InvalidDocumentError`, refused before the database is touched; one
identical to the goal kept under its ID keeps nothing, and its `GoalImport`
is not `created`; another goal with a kept ID is a `ConflictError`, and the
kept one is never replaced.

## Judges

`instance.judges` keeps the rotation of models that judge semantic
benchmark cases, in the order they are tried (ADR 0129).

| Call | Returns |
| --- | --- |
| `judges.list()` | Every `JudgeSummary`, in rotation order: the model's identifier, provider and model, its `position` from 1, and whether the portfolio still `authorized` it. |
| `judges.add(identifier)` | The `JudgeSummary` appended, as `azathoth judge add` does. |
| `judges.remove(identifier)` | The `JudgeSummary` removed, as it was in the rotation. |

Judges see benchmark data, so a judge must be a model the providers serve
now (`NotFoundError` otherwise) and the portfolio authorizes
(`ModelNotAuthorizedError`); one already in the rotation is a
`ConflictError`. Listing and removing reach no provider.

## Benchmarks

`instance.benchmarks` also creates a benchmark, changes its cases, and
runs workflows against it (ADR 0130). Every change saves the benchmark's
next revision, so every execution still names the revision it ran.

| Call | Returns |
| --- | --- |
| `benchmarks.create(name, description, version="1.0.0")` | A `BenchmarkImport` of revision 1 of a new benchmark, with no cases. |
| `benchmarks.add_case(id, run_id= \| input= \| file=, file_uri=None, comparison, expected=KEEP, description=None, citations=None, sensitivity=None)` | A `BenchmarkCaseChange`: the case appended, and the revision saved, as `azathoth benchmark add-case` does. |
| `benchmarks.update_case(id, case_id, comparison=None, expected=KEEP, description=None, citations=KEEP, sensitivity=None)` | A `BenchmarkCaseChange` with only what is given changed; its ID, input and source stay. |
| `benchmarks.remove_case(id, case_id)` | A `BenchmarkCaseChange`: the case as it was, and the revision saved without it. |
| `benchmarks.executions(id, limit=None)` | Each `BenchmarkExecutionSummary`, newest first: `run` or `compare`, the revision it ran, its workflows best first, how many cases each passed, and its label. |
| `benchmarks.execution(execution_id)` | One `BenchmarkExecutionDetail`, adding each workflow's strategies, pass counts by comparison, judge totals and scorecard, and each case with its evaluation's score and reason. |
| `benchmarks.run(id, workflow_id, on_event=None, cancel=None)` | The `BenchmarkExecutionDetail` saved, as `azathoth benchmark run` does. |
| `benchmarks.compare(id, workflow_ids, target_latency_seconds, target_cost_usd, on_event=None, cancel=None)` | The `BenchmarkExecutionDetail` saved, ranked, as `azathoth benchmark compare` does. |

A case is made from exactly one of a recorded run, JSON given as a
`RunInput`, or a `RunFile`, with the `file_uri` it was read from when one is
known. A run's case expects the value given, or else the corrected output of
the run's latest bad judgment; any other case needs an expected value.
`expected=KEEP` gives none, since JSON null is a value; `citations=None`
clears what a case's run must cite in an edit, and `KEEP` leaves it. A case
is labelled as given, or as its run was, and its label may rise but never
fall. A case another case already is raises `ConflictError`.

`run` and `compare` check everything before any case runs, as the command
line does. `on_event` receives a `CaseStarted` and a `CaseFinished` for each
case of each workflow, on the caller's thread; a callback that raises is not
called again. `cancel` is checked between cases: a cancelled benchmark
raises `RunCancelledError`, keeps the runs of the cases it finished, and
records no execution.

## Runs

`instance.runs.run(workflow_id, input=None, sensitivity=None, replay="slots",
budget_usd=None, agent_id=None, on_event=None, cancel=None)`
runs a workflow's latest revision as configured, as `azathoth workflow run`
does, and keeps the finished run whether it succeeded or failed. It returns
when the run has finished. `replay`, a `ReplayMode`, says how it replays its
models' recorded answers: as each step says, `slots`; the latest answer for
every step that asks a model, `latest`; or never, `off` (ADR 0153).
`budget_usd` holds the run and every child it starts to a budget below the
operator's budget per run, or with none set, to that alone; one above it is
an `InvalidArgumentError` (ADR 0164). `agent_id` makes the run, and every
child it starts, act for an agent; no agent with the ID is a
`NotFoundError`, and one not active a `ConflictError`, and either starts
nothing ([ADR 0174](../../../docs/adrs/0174-run-workflows-for-agents.md)). A kept run's `RunDetail` names it in `agent_id`.

```python
from uuid import UUID

from azathoth import api

workflow_id = UUID("11111111-1111-1111-1111-111111111111")
token = api.CancellationToken()

with api.open("azathoth.db", providers=api.ProviderSettings.from_environment()) as instance:
    result = instance.runs.run(
        workflow_id,
        input=api.RunInput(payload="that is not dead which can eternal lie"),
        on_event=print,
        cancel=token,
    )
```

`RunInput` wraps the payload, so a JSON null is input and `None` is no
input: a run given none starts with an empty context. A run or an invocation
may be given a file instead, `RunFile(content=..., media_type=...)`, checked
and kept as `--input-file` is: JSON and text are decoded into the value, and
a PDF, PNG, JPEG or WebP of at most `MAX_INPUT_FILE_BYTES` is kept in the
content store and given to the workflow as a content handle; a file that is
not its media type is refused before anything runs (ADR 0121).

`run`, `invoke` and `try_step` each take `sensitivity`, a `Sensitivity`
labelling the input `PUBLIC`, `INTERNAL` or `RESTRICTED` (ADR 0123); without
one it is internal. The label is recorded with the run and inherited by
every child run it starts. It labels input, so `run` given one without
`input` raises `InvalidArgumentError` with
`SENSITIVITY_WITHOUT_INPUT_MESSAGE`:

```text
A sensitivity labels a run's input; give input too.
```

For `invoke` the label is part of the request a key is recorded with, and
for `try_step` it labels whatever `inputs` and `input` the step is given.

The `RunResult` says whether it `succeeded`, holds the declared `result`
when `has_result`, and
otherwise its `error`: the step that halted the run and its final failure
(`workflow_execution_failed`), or that it did not produce its declared
result (`result_not_produced`).

`on_event` is called on the run's thread with each event, in the order the
run makes them:

| Event | `type` | Carries |
| --- | --- | --- |
| `RunStarted` | `run_started` | The workflow, and the run it starts or resumes; None for an invocation's, named through its invocation. |
| `StepStarted` | `step_started` | The step, its dependency layer, and its message. |
| `StepFinished` | `step_finished` | Its status, its final failure's message, its confidence, and whether its values follow it as `context_changed`. |
| `ContextChanged` | `context_changed` | The values the step declared, by name. |
| `RunFinished` | `run_finished` | The kept run's ID, and whether it succeeded. |
| `InvocationFinished` | `invocation_finished` | The invocation, if one was made, and its status. |

Steps of one layer run together, so their events interleave. A callback
must return quickly. One that raises is detached for the rest of the run,
and the result's `warnings` name what it raised; the run carries on. Every
event is its own JSON, and `parse_run_event` reads one back.

`instance.runs.readiness(document)` says whether each step of a workflow
document, imported or not, could run here now, resolving it as a run would:
a prompt step to the `models` it could run on, in the order a run tries
them, and a tool step to the tool and implementation it would run. A step
that could not run says why in its `problem`, such as a model no provider
serves now or a tool not imported. It asks the providers, and saves nothing
(ADR 0121). With `sensitivity=`, each step is resolved as for a run whose
input is so labelled: a context prompt step of a restricted run could run
only on models declared to neither retain nor train on data, and one with
none says so, as the run's refusal would (ADR 0123). A tool step whose tool
may do something this instance refuses, or may not be given data so
labelled, says so too, in the words the run would fail with (ADR 0163).
Its `spent_budgets` say each budget per day, week or month already spent,
under which a step that asks a priced model is refused until its period
ends (ADR 0164).

`instance.runs.invoke(workflow_id, input=..., sensitivity=None,
idempotency_key=None, caller_metadata=None, agent_id=None, on_event=None, cancel=None)` invokes the workflow's
active production state, as `azathoth job run` does, and returns an
`InvocationOutcome`: `succeeded` or `failed` with the invocation,
`rejected` when no invocation was made (such as an `idempotency_conflict`),
or `incomplete` while another process still runs it. The same request under
the same key replays its outcome, marked `replayed`, or resumes an
invocation whose run was stopped. Without a key, one beginning `api-` is
made. A workflow not in production fails as `workflow_not_deployed`; that
is an outcome, not an error. Every invocation ends with an
`InvocationFinished` event, a replay included. `agent_id` makes it act for
an agent, as a run does; the agent is bound to the invocation, not to its
request, so the same request under the same key replays its outcome
whatever agent is named (ADR 0174).

`cancel.cancel()`, from any thread, stops the run where it is, as Ctrl-C
does: a running tool process is killed, nothing is kept as a finished run,
and `RunCancelledError` is raised; a cancelled invocation resumes when the
same request is made under its key. A token cancelled beforehand starts
nothing.

`instance.runs.list(workflow_id, limit=None)` returns a workflow's kept
runs newest first, as `azathoth workflow runs` lists them, and
`instance.runs.get(run_id)` one of them, as `azathoth run show` shows it.
Each run is judged by the revision that ran, and names the production
invocation it executed, if it executed one. A `RunDetail` holds the run's
input and result, how often it was resumed, and each step: its status and
layer, when its first attempt started and its last finished, its strategy
and what it measured, its output, the values it added to the context by
name, and every attempt that failed. A run that has not finished is not
kept yet, so `get` raises `NotFoundError` saying how to resume it
(ADR 0121). Every `RunSummary` holds the run's `sensitivity`: the most
sensitive of its input's label and its parent run's, `INTERNAL` when
neither is labelled (ADR 0123).

`instance.runs.record_feedback(run_id, disposition, reason=None,
corrected_output=None)` records one immutable `"good"` or `"bad"` judgment of
a kept run, as `azathoth run feedback` does, and returns it as a
`RunFeedback`; `instance.runs.feedback(run_id)` returns every judgment of a
run, newest first. A bad judgment needs a reason, a blank reason is none,
and a corrected output, what the run should have produced, is accepted only
with bad; each refusal is an `InvalidArgumentError`, and nothing is saved.
Every `RunSummary` and `RunDetail` holds the run's latest judgment as
`feedback`, `None` when it was never judged (ADR 0129).

`instance.runs.annotations(run_id)` and
`instance.invocations.annotations(invocation_id)` return an `Annotations`:
the W3C Web Annotation `collection` of every citation a run's steps
verified, exactly as `azathoth run annotations` prints it, its `items`, and
the run they are of. A run still under way exports what its committed
steps checked; an invocation exports its run's, and one with no run yet is
not found. A record the content store no longer holds raises
`ContentUnavailableError` (ADR 0129).

`instance.runs.children(run_id)` returns the runs a run's steps started,
oldest first, as `azathoth run children` lists them: each a
`RunChildSummary` with the child run and its workflow, the invocation it
executed when it was invoked, the parent's step and attempt that started
it, and its `status`, `"succeeded"` or `"failed"` as `runs.get` judges it,
or `"unfinished"` while no finished run is kept for it, when it has no
`command` yet. It works for a parent that never finished, since a child is
indexed as it starts; a run neither kept nor journaled raises
`NotFoundError` (ADR 0129).

`instance.runs.interrupted(workflow_id, limit=None)` lists a workflow's
runs that started and never finished, newest first, as `azathoth run
interrupted` does: each an `InterruptedRun` with the revision it started
from, when it started and last recorded anything, how often it was
resumed, the invocation it executes if it executes one, and the `command`
that resumes it. `instance.runs.resume(run_id, on_event=None, cancel=None)`
continues an interrupted configured run from its journal under its own ID,
as `azathoth run resume` does, reporting events as `runs.run` does, and
returns its `RunResult`. A run that executes an invocation resumes as its
invocation, with `invocations.resume`. A run that finished, executes an
invocation, is still held by another process, or whose journal cannot be
resumed raises `RunNotResumableError`; one never journaled raises
`NotFoundError` (ADR 0129).

`instance.runs.replays(workflow_id)` says how a workflow's steps that ask
a model were answered, as `azathoth workflow replays` does: a
`ReplayReport` of its configured and production runs, with a
`ReplayedStep` for each step. Each says how many answers were asked of the
model and how many replayed, what the asked ones cost and the replayed
ones saved, with those of unknown cost counted apart, and its stability:
of the asked answers to a question asked more than once, how many agree
with that question's most common answer. It holds no answer. A workflow
neither configured nor run raises `NotFoundError` (ADR 0153).

A step running a replayable tool is counted the same way, its
`ReplayedStep` of `kind` `tool` ([ADR 0177](../../../docs/adrs/0177-replay-tool-steps.md)): how often the tool ran and its
output was replayed, and how often it gave the same output to the same
inputs. A tool costs nothing, so each step's `saved_seconds`, and the
report's, is the time the replayed outputs' sources took.
`WorkflowReplaySummary` counts those steps as `tool_steps`, apart from the
`steps` that asked a model.

`instance.runs.replay_summary()` says what replay did in each workflow
that has a configured or production run, as `azathoth workflow replays`
does without a workflow: a `ReplaySummary` holding a
`WorkflowReplaySummary` for each, with its runs, the steps that asked a
model, the answers asked and replayed, and what they spent and saved,
those of unknown cost counted apart, then the instance's totals. Every
kept run is read once. Workflows follow the order their configuration was
first imported, then those no longer configured (ADR 0155).

`instance.runs.try_step(document, step_id, inputs=None, input=None,
sensitivity=None, on_event=None, cancel=None)` tries one step of a workflow document alone,
imported or not, and keeps no run. Each value `inputs` names, JSON or a
`RunFile`, takes the place of that input's source; an input not given keeps
its source, a constant its value and a field of the run's input the field of
`input`, while one another step produces must be given. The step's
conditions are not asked, it is retried as its policy says, its events
reach `on_event` as a run's do, and the `StepTrial` holds the step as
`runs.get` would show it (ADR 0121).

## Production

`instance.production` reads and changes what a workflow's production runs
(ADR 0128). Reading needs no provider; promoting asks the providers which
models they serve now, as a run does.

| Call | Returns |
| --- | --- |
| `production.get(workflow_id)` | The `ProductionState`: the workflow revision in production, the production revision that made it active (`None` when it was set without one), each prompt step's pinned model and approved substitutes, its input and output schemas, and the command that shows it; `None` when the workflow is not in production. |
| `production.revisions(workflow_id, limit=None)` | Its `ProductionRevisionSummary` items, newest first, with `active` marking the one production runs, each with its `author` and what it `restores`. |
| `production.promote(workflow_id, experiment_id=None)` | The `ProductionRevisionSummary` saved, as `azathoth workflow promote` does; with `experiment_id`, the experiment's winner, rebuilt from the latest revision (ADR 0092). |
| `production.roll_back(workflow_id, to=None)` | The `ProductionRevisionSummary` saved, as `azathoth workflow rollback` does: an earlier revision's state, the one before the active revision by default, restored as a new revision. |

A promotion or a rollback records who made it, told as an import's author
is. A workflow that is neither configured nor has production history raises
`NotFoundError`. A rollback is refused, and nothing changes, when there is
nothing earlier to restore (`NothingToRollBackToError`) or when a step of
the state it would restore has neither its fixed model nor any approved
substitute in the portfolio (`ModelNotAuthorizedError`).

## Experiments and Optimization

`instance.optimization` optimizes a workflow against a benchmark, and
`instance.experiments` reads, compares and checks what it recorded (ADR
0131). Reading and comparing need no provider; optimizing and `promotable`
ask the providers which models they serve now, as a run does.

| Call | Returns |
| --- | --- |
| `optimization.optimize(workflow_id, benchmark_id, target_latency_seconds, target_cost_usd, generations=1, on_event=None, cancel=None)` | An `OptimizationSummary`, as `azathoth workflow optimize` measures it: each generation's experiment, winner and proposals, the final evaluation or why it did not run, the winning experiment and the judge totals. |
| `experiments.list(workflow_id, limit=None)` | Each `ExperimentSummary`, newest first, as `azathoth workflow experiments` lists them: the benchmark and the revision it ran, its label, how many candidates and cases, and the winner's score. |
| `experiments.get(experiment_id)` | One `ExperimentDetail`, as `azathoth experiment show` prints it: every candidate ranked, with its scorecard, its cases, and the model each step ran on while its first case's run is kept. |
| `experiments.compare(experiment_id)` | An `ExperimentComparison`, as `azathoth experiment compare` prints it: the winner beside its baseline, what each run cost and took, the `savings` per run, the 30-day `projection`, and the promote `command`. |
| `experiments.promotable(experiment_id)` | A `Promotability`: whether `production.promote(workflow_id, experiment_id=...)` would rebuild the winner now, and its `code` and `reason` when it would refuse. Nothing is saved. |

`optimize` checks everything before any candidate runs: a benchmark with
no cases, a comparison no evaluator supports, a target not above zero or
fewer than one generation is an `InvalidArgumentError`, and a workflow
that declares no result a `WorkflowResultMissingError`. `on_event` receives
a `GenerationStarted`, a `CandidateFinished` for each candidate and a
`GenerationFinished` for each generation, the final evaluation told as one
more, on the caller's thread; a callback that raises is not called again.
`cancel` is checked between candidates: a cancelled session raises
`RunCancelledError` and keeps every experiment it finished.

A comparison's baseline is what production runs now, when the experiment
holds it, since promoting replaces it, and otherwise the configured
candidate, which every experiment of a session runs first; `baseline` is
`None`, with a `reason`, when the winner is its baseline or there is none.
Each side's cost and time are the means over its kept case runs, and a
cost is `None` when a model's pricing is unknown. The projection multiplies
the saving per run by production's invocations in the last 30 days; it is a
projection, never a measurement.

## Spend

`instance.spend` reports what an instance spent (ADR 0132). It reads the
database alone, and asks no provider.

| Call | Returns |
| --- | --- |
| `spend.report(since, until, period="day", group="workflow", time_zone="UTC", workflow_id=None, agent_id=None)` | A `SpendReport`, as `azathoth spend` prints it, of one workflow's calls when `workflow_id` names one, and of the calls of runs acting for one agent when `agent_id` names one (ADR 0175): every period from `since` up to `until`, each with its `totals` and its `groups`, each group's totals over the whole range, the report's `totals`, and its `command`. |

Spend is a ledger of model calls, each counted once: each kept run's steps
that called a model, a production invocation's run as `production`, and
each judge call that replied as `judging`, on the workflow of the run it
judged. A step that started child runs is counted at its own cost, the
children's taken back out. `period` is `day`, `week`, an ISO week starting
Monday, or `month`, read in `time_zone`, an IANA name; `group` is
`workflow`, `model`, `provider` or `source`. Every time is told in the time
zone, with its offset, and every period of the range is listed, the first
and last cut to it.

A `SpendTotals` keeps `billed_usd` and `estimated_usd` apart, and counts the
`calls` and the `unpriced_calls`, whose cost is unknown. A time with no
offset, a `since` after its `until`, a period or grouping not listed, or a
time zone that is not one is an `InvalidArgumentError`; a `workflow_id`
neither configured nor spent on is a `NotFoundError`.

`spend_csv(report)` writes a report as CSV, its columns
`SPEND_CSV_COLUMNS`: a row for each group in each period, and one with no
group for a period nothing was spent in. It is RFC 4180, its times ISO 8601
with their offsets and its amounts unrounded.

## Budgets

`instance.budgets` reads and sets the caps on what an instance spends (ADR
0164). Each call returns `Budgets`: every `Budget`, per run, then per day,
week and month, and the output allowance, each with who set it and when.

| Call | Returns |
| --- | --- |
| `budgets.list()` | Every budget and the output allowance, as `azathoth budget show` prints them. |
| `budgets.set(scope, limit_usd, *, workflow_id=None, agent_id=None)` | Sets one budget, replacing any of its scope, workflow and agent, as `azathoth budget set` does; a budget per day, week or month naming `agent_id` caps the runs acting for that agent (ADR 0175). |
| `budgets.clear(scope, *, workflow_id=None, agent_id=None)` | Clears one budget, as `azathoth budget clear` does. |
| `budgets.set_output_allowance(tokens)` | Sets the output allowance; `None` returns it to the default, 4,096 tokens. |

`scope` is `run`, which caps everything a run's tree spends, or `day`,
`week` or `month`, which cap everything the instance spends in that UTC
calendar period. A budget per run that names `workflow_id` caps that
workflow's runs in place of the budget per run that names none. A scope not
listed, an amount below 0 or not finite, a budget per day, week or month
that names a workflow, or an output allowance below 1 token is an
`InvalidArgumentError`. Setting a budget for a `workflow_id` not configured,
or clearing a budget not set, is a `NotFoundError`.

Before a call, what it may cost is its prompt at the input price and the
output allowance at the output price, since a reply's length cannot yet be
capped. A call held to a budget is asked only when what it may cost is known
and fits beside what was spent and what is reserved for calls being asked;
otherwise it is refused before its model is asked. A step refused so fails,
and is not retried, and a production caller is told why; an embedding
refused so raises `BudgetExceededError`.

## The Wiki

`instance.wiki` reads, submits to and grants compartments of an instance's
wiki (ADR 0165). Read here, the wiki is read in every compartment, of any
label, as the `read_wiki_evidence` action reads it; a step reads it as its
run, through the standard wiki tools.

| Call | Returns |
| --- | --- |
| `wiki.subjects()` | Every `Subject` the wiki keeps, by name. |
| `wiki.read(subject_id, *, scope="", at=None)` | A `WikiPage`: what stands at `at`, now when not given, the claims' history and the submissions. |
| `wiki.receipt(submission_id, *, reasons=True)` | A `WikiReceipt`: where one submission stands. |
| `wiki.page(subject_id, *, at=None)` | A `WikiSubjectPage`: the subject's page at `at` and its summary. |
| `wiki.topic(topic_id, *, depth=1, at=None)` | A `WikiTopic`: the topics it is in and its members, `depth` levels. |
| `wiki.recall(asked, *, limit=10, at=None)` | A `WikiRecall`: the subjects named, aliased or described as asked, each with its page and each claim's veracity. |
| `wiki.embedding()` | A `WikiEmbeddingModel`: the embedding model recall uses, and every naming. |
| `wiki.set_embedding(model)` | Names the embedding model recall uses. |
| `wiki.clear_embedding()` | Names no embedding model; every naming and vector is kept. |
| `wiki.submit(submission, *, sensitivity=None)` | A `WikiReceipt` for a `Submission`, or its JSON text, made outside any run. |
| `wiki.grants(principal=None)` | The `CompartmentGrant`s of one principal, or of all. |
| `wiki.grant(principal, compartment)` | Grants a compartment; returns the principal's grants. |
| `wiki.revoke(principal, compartment)` | Revokes a compartment; returns the principal's grants. |
| `wiki.workflow(role)` | A `WikiWorkflowRole`: what is named to judge or weigh, and every naming. |
| `wiki.set_workflow(role, workflow_id, *, judge_models, decision_models)` | Names a workflow and its models to a role. |
| `wiki.clear_workflow(role)` | Names no workflow to a role; every naming is kept. |
| `wiki.judge(*, limit=None, retry=False)` | A `WikiJudgingPass`: runs the judge on what waits. |
| `wiki.weigh(*, limit=None, retry=False)` | A `WikiWeighingPass`: runs the weigher on the claims due a weight. |
| `wiki.waiting(*, role=WikiRole.JUDGE, limit=None, retry=False)` | A `WikiWaiting`: what a pass of the role would run next, running nothing. |

`wiki.recall` asks the wiki what it knows by a name or a description: each
subject whose name or alias is what was asked, case and spacing aside,
those named so first, with its page and each claim's veracity, read in
every compartment. When nothing is named so, what was asked is matched as
a description: by the embedding model `wiki.set_embedding` names, served
and authorized, its vectors kept once per text, or by shared words when
none is named. When the model cannot be asked, by budget or provider, the
recall falls back to shared words and its `searched` says why. Embeddings
spend, so a remote asks `run_workflow` too for a recall that would embed:
a model is named, nothing is named as asked, and a text it would compare
has no vector kept, telling so before the recall runs, embedding nothing.
The `WikiRecall` holds the `RecallAnswer`, which says what was searched,
the revision read and whether it is complete or was cut at `limit`, and
the most sensitive label of the evidence of the claims shown. Asking by
nothing, or by more than 1,000 characters, or a `limit` outside 1 to 50,
is an `InvalidArgumentError`. On a remote it is `read_wiki_evidence`, with
`read_restricted` too for a recall of restricted evidence
([ADR 0170](../../../docs/adrs/0170-recall-what-the-wiki-knows-and-how-far-to-trust-it.md)).

A `WikiPage` gives each claim in its history a `Veracity`, and a
`WikiSubjectPage` each claim it shows: how it stands (`accepted`,
`under_review` or `ended`), the weight of it by the weigher in production,
the kinds of evidence it rests on and how often each was seen, naming no
one, when that evidence was last given, and whether its lifetime ran out
(ADR 0170).

A `WikiPage`, a `WikiSubjectPage` and a `WikiTopic` say in `revision` the
wiki's revision they were read at: the revision is read before and after,
and the reading made again when the wiki changed between them, up to five
times, after which it is a `ConflictError` (ADR 0170).

A `WikiPage` and a `WikiReceipt` name the most sensitive label of the
evidence they show in `sensitivity`, or `None` when it is internal; a
remote asks `read_restricted` too when it is `restricted`. The same
submission made again is kept once (ADR 0166): each submission's
`times_submitted` and `resubmitted` say how often and when it was last
made, each item of evidence's `seen` how often it was given, and a
`WikiReceipt`'s `times_submitted` how often its submission was made. A subject the
wiki keeps nothing of, or a submission it does not keep, is a
`NotFoundError`, as is revoking a grant not held. A submission is made as
the instance's caller, its author, so evidence that says its source is the
caller names that author; one that names another, a claim of a subject
neither kept nor introduced, or text that is not a submission, is an
`InvalidArgumentError`. A submission waits for the instance's judge. A
grant is recorded with the author who made it, and a run its principal
starts reads what is filed in the compartment.

A page is never written; it is worked out from the claims the wiki
accepted (ADR 0167). A `WikiSubjectPage` holds what stands for the
subject in each scope, the subjects it links to and those linking to it,
the topics it is in and, for a topic, its members, with a `summary`
written from those claims alone. A `WikiTopic` walks topics up and
members down, each subject once, one to eight levels; a depth outside
that is an `InvalidArgumentError`. Both name in `sensitivity` the most
sensitive label of the evidence of the claims they show.

The wiki names a workflow to judge it and one to weigh it, each a
`WikiRole`, with the models their runs may use
([ADR 0169](../../../docs/adrs/0169-run-the-judge-and-the-weigher-the-wiki-names.md)).
`wiki.set_workflow` names at least one judge model, a language model, and at
least one decision model, each served now and authorized by the portfolio,
and records who named them and when. The workflow's latest revision must fit
the role: declare the input and output schemas published in `docs/schemas`,
or ones taking what the role is given and allowing every answer it may give;
one that does not is an `InvalidArgumentError` saying why. So is one whose
steps that must differ
([ADR 0171](../../../docs/adrs/0171-let-a-step-run-on-a-model-other-than-the-ones-it-checks.md))
cannot each run on a model of its own from the role's models.
`wiki.workflow` says what is named now, which revision of the workflow is in
production, the one a run of it would be, and every naming and clearing
before.

`wiki.judge` runs the judge's production revision on what waits, oldest
first: one production run a submission, given its `JudgeInput`, labelled
as the most sensitive of its evidence, and allowed only the models the
judge's role names, as are the runs it starts. Each run is invoked under a
key naming the submission, the judge revision and the attempt, so a pass
stopped part way through resumes it. An answer that is a verdict is kept
with its run. A run that fails or answers with no verdict is kept as a
`JudgingAttempt`, and that judge revision does not try the submission
again unless `retry=True`; a budget's refusal is kept too and ends the
pass. The `WikiJudgingPass` says what was judged, what failed, what was
skipped, why it stopped, and how much still waits. A judge not in
production, whose production revision does not fit, or that asks a model
its role does not name, is a `ConflictError`, and nothing runs. A
`WikiReceipt` lists in `attempts` the judge's runs on its submission that
came to no verdict.

Once through, a pass makes again each submission whose verdict is broken:
a claim the verdict rests on stopped standing, other than by running out
its lifetime, and not by that verdict's own decision. Each is a new
submission, waiting for the next pass, and the `WikiJudgingPass` lists it in
`rejudging` as a `Rejudging` naming the submission judged again, its
verdict, and the end of the claim that broke it; its judge is given that
as `JudgeInput.rejudges`. Deciding it ends the claims still standing of
the submission it judges again, as `rejudged` by it, unless the judge finds
the evidence insufficient, which leaves them standing. A verdict resting on
a claim whose own submission waits to be judged again waits for it, so
re-judging runs down what rests on what, one pass at a time.

A decided submission is under review while its verdict is broken and it
waits to be made again, while the submission made again waits to be judged
again, and once that one is found short of evidence, which leaves its
claims standing. Readers see those claims' last accepted values, flagged
with an `UnderReview`: its `state` (`broken`, `rejudging` or
`insufficient`), its claims still standing, the `ClaimEnd` that broke its
verdict, the submission made again, and what was missing. A `WikiPage`
lists in `under_review` the submissions it shows that are under review, a
`WikiSubjectPage` those of the claims it shows, and a `WikiReceipt` its own
in `under_review`, and in `rejudges` the submission it was made again to
judge again. Why rests on the submissions that made and ended the claim
that broke the verdict, so their evidence labels what shows it; a receipt
given `reasons=False` shows only the state, its claims and the submission
made again.

A verdict's reasons are worked out from everything its judge was given, in
every compartment: the submission, the submissions that made what stood
where it claims, and the earlier refusals of its subjects, as
`judged_records` works them out again from the times the wiki keeps. A
judge run is labelled as the most sensitive of all of that; so are a
`WikiReceipt` and a `WikiPage`. Given `reasons=False`, `wiki.receipt`
withholds the verdict: its `Receipt` has `withheld` set and no `verdict`,
and shows the decision in its `state` and when in `decided_at`, labelled
as the submission's own evidence. `wiki.submit` always withholds it. A
step reading a receipt through the standard wiki tools is shown it the same
way unless it may see every item the judge was given.

`wiki.weigh` runs the weigher's production revision on each claim that
stands and is due a weight, oldest first. A claim is due when that
revision kept no weight of its evidence as it is, or when its evidence has
been seen twice as often as when it was weighed, every item's sightings
added. Each run is given the claim's `WeighInput`, labelled as the most
sensitive of the evidence of the claim and of what stands in its scope,
allowed only the models the weigher's role names, and invoked under a key
naming the claim, the weigher revision, how often the evidence was seen
and the attempt. Its weight is kept with its run, for every reader, beside
any earlier one; the latest answers. A run that fails or answers with no
weight is kept as a `WeighingAttempt`, and that weigher revision does not
try the claim again unless `retry=True`; a budget's refusal is kept too and
ends the pass. The `WikiWeighingPass` says what was weighed, what failed,
what was skipped, why it stopped, and how many claims are still due. The
weigher's refusals are the judge's, worded for the weigher; a wiki naming
no weigher is a `NotFoundError`.

`wiki.waiting` says what a pass of the judge, or given
`role=WikiRole.WEIGHER` of the weigher, would run next with the same
`limit` and `retry`, those it would skip, how many wait or are due, and in
`sensitivity` the most sensitive label of the evidence it would give its
workflow, running nothing. With no revision in production, everything
waiting or due is next. A remote asks `read_restricted` as well as
`judge_wiki` for a pass that would give its workflow restricted evidence,
telling so from `wiki.waiting` before anything runs. A pass answers while
the request waits, so `limit` keeps a pass on a remote short.

## The Mutable Context

`instance.context` reads and writes an instance's mutable context: slices of
keyed values that runs and operators read and write
([ADR 0172](../../../docs/adrs/0172-give-a-step-the-memory-it-reads.md)). A call reads
or writes the instance's own slice, `instance`, unless `slice` names an
agent's, `agent:` and its ID, or a tree's, `run:` and its root run's ID,
which the tree's steps write when it was not started for production. Read
here, a slice is read whole, every compartment, of any label. A tree's
slice is read here and never written.

| Call | Returns |
| --- | --- |
| `context.list(slice="instance")` | `ContextValues`: every `ContextValue` of the slice, by key, and its revision. |
| `context.get(key, slice="instance")` | The key's `ContextValue`. |
| `context.set(key, value, *, slice="instance", compartments=("everyone",), sensitivity=None)` | Sets the key's value, and returns the `ContextValue` kept. |
| `context.unset(key, *, slice="instance")` | Removes the key's value, and returns the `ContextWrite` kept. |
| `context.history(*, slice="instance", key=None)` | `ContextHistory`: every `ContextWrite` to the slice, or to one key, oldest first. |
| `context.compactor()` | `ContextCompactor`: the workflow named to compact the context, its revision in production, and every naming before (ADR 0176). |
| `context.set_compactor(workflow_id)` | Names the workflow that compacts the context, which must fit a compactor's schemas, and returns the `ContextCompactor`. |
| `context.clear_compactor()` | Names no compactor, keeping every naming before, and returns the `ContextCompactor`. |
| `context.compact(*, slice="instance")` | `ContextCompactionPass`: compacts the slice with the compactor named, one run for each compartment group written since its last compaction, and says what each did. |

The last writer wins: a key's value is what its latest set wrote. A value is
any JSON value, null included, filed in compartments and labelled as wiki
evidence is: `everyone` and internal unless the call names others. Every set
and unset is kept with the author the instance records and when, under the
slice's revision it raised, and none is ever changed or removed. An unset is
filed, and labelled, as the value it removed was. `ContextValues` and
`ContextHistory` name in `sensitivity` the most sensitive label of what they
show. A slice, key, value or compartment refused is an
`InvalidArgumentError`; a key with no value, read or unset, is a
`NotFoundError`. On a remote, reading is `read_context`, with
`read_restricted` too for restricted values, and writing is `write_context`.
An agent's slice is written only while the agent exists and was not ended:
one no agent is, is a `NotFoundError`, and an ended agent's a
`ConflictError` (ADR 0174).

The compactor is a workflow given one compartment group of a slice at a
time, its values now and its writes since the slice was last compacted,
that returns the keys to set and unset to keep what matters
([ADR 0176](../../../docs/adrs/0176-compact-the-mutable-context.md)). It
fits when its input schema takes a `CompactInput` and its output schema
allows every `CompactOutput`, published in `docs/schemas` as
`context-compactor-input.json` and `context-compactor-output.json`; a workflow that does not fit is an
`InvalidArgumentError`, and one the instance does not hold a
`NotFoundError`. On a remote, reading what is named is `read_context`, and
naming or clearing it `compact_context`, one of the actions of high
privilege.

`context.compact` starts a `ContextCompaction` of the slice as it stands,
or carries on one left unfinished, and gives each compartment group written
since the slice was last compacted to one production run of the
compactor's production revision, labelled as the group is. Its answer is
applied as writes by that run, each key set filed and labelled as the
group is; a key written since the compaction started keeps that later
write, named in `kept`. A run that fails, or answers what no compaction
could make, such as a key of another group, is a
`ContextCompactionAttempt`, and the compaction waits to be carried on; a
budget's refusal ends the pass, named in `stopped`. Each run is invoked
under a key naming the compaction, the group and the attempt, so a pass
stopped part way through resumes. It is `compact_context`, with
`read_restricted` too for a slice holding restricted values, audited as
`context_compacted`; a tree's slice is an `InvalidArgumentError`, an ended
agent's a `ConflictError`, and a compactor not in production, or whose
production revision does not fit, a `ConflictError`.

## Agents

`instance.agents` creates, reads and changes an instance's agents
([ADR 0174](../../../docs/adrs/0174-run-workflows-for-agents.md)). An agent is created active, and can be paused and resumed, stopped and resumed, and
ended for ever.

| Call | Returns |
| --- | --- |
| `agents.list(*, ended=False)` | `AgentList`: every `Agent`, oldest first, the ended ones only when asked for. |
| `agents.get(agent_id)` | The `Agent` as it stands, ended or not. |
| `agents.history(agent_id)` | `AgentHistory`: the `Agent` and every `AgentChange` made to it, oldest first. |
| `agents.paused_runs(agent_id)` | `PausedRuns`: each `PausedRun` the agent's pause stopped and nothing has resumed, oldest first, with the command that resumes it. |
| `agents.create(name, *, agent_id=None, loop_workflow_id=None)` | Creates an active agent, under a new ID unless one is named, looping on `loop_workflow_id` when given, and returns it. |
| `agents.launch(name, *, workflow_id, input=None, loop_workflow_id=None, agent_id=None)` | `AgentLaunch`: creates an agent and invokes `workflow_id`'s production state for it with `input`, as `runs.invoke` does; the `agent`, stopped when the invocation did not succeed, and the invocation's `outcome` (ADR 0175). |
| `agents.grants(agent_id)` | `AgentGrants`: each `AgentGrant` that stands of the agent, whose slices its runs `reads` and whose runs it is `read_by` (ADR 0175). |
| `agents.grant(reader_id, agent_id, *, reason=None)` | Lets the reader's runs read the agent's slice, never write it, and returns the `AgentGrant`; neither may have been ended. |
| `agents.revoke(reader_id, agent_id, *, reason=None)` | Revokes a grant that stands, and returns the `AgentGrant` that revoked it. |
| `agents.set_loop(agent_id, workflow_id, *, reason=None)` | Names the workflow an agent loops on, or clears it given None, a `looped` change that leaves its status as it was, and returns it (ADR 0175). |
| `agents.pause(agent_id, *, reason=None)` | Pauses an active agent, and returns it. |
| `agents.resume(agent_id, *, reason=None)` | Resumes a paused or stopped agent, and returns it. |
| `agents.stop(agent_id, *, reason=None)` | Stops an active or paused agent, and returns it. |
| `agents.end(agent_id, *, reason=None)` | Ends an agent for ever, and returns its tombstone. |

Every change, its creation included, is kept with the author the instance
records, when, and the reason given, and none is ever changed or removed.
Ending an agent unsets every value of its slice first, each unset kept as a
write by whoever ended it, so the slice's history stays; an ended agent is
never changed, nor its slice written, again. No agent with the ID is a
`NotFoundError`; a change its status does not allow, an ID already given, or
an ended agent, a `ConflictError`; a name or reason refused, an
`InvalidArgumentError`. On a remote, reading is `read_agents`, and creating
and changing is `manage_agents`, one of the actions of high privilege.

A run that acts for an agent checks it before each step (ADR 0174). While
the agent is active, the run carries on. Once it is paused, a root run
stops there, unfinished, as a `ConflictError` from the call that ran it:

```text
Agent <AGENT_ID> is paused, so run <RUN_ID> stopped before its next step; resuming the agent resumes it.
```

A child stops as its root does ([ADR 0175](../../../docs/adrs/0175-keep-agents-working.md)). The step that started it records
no failure and is not retried: its run stops too, and so on up to the root,
and so does a step whose attempt failed while the agent was paused.
`paused_runs` names the roots stopped so, each with `paused_children`, how
many of its tree stopped with it; resume each root with `runs.resume`, or
`invocations.resume` for one that executes an invocation, once the agent is
no longer paused, as `azathoth agent resume`, `stop` and `end` do, and its
tree resumes with it, each child from its journal under its step attempt's
key. A run
whose agent is stopped or ended, root or child, halts before its next step:
that step fails with `RunAgentStoppedError` or `RunAgentEndedError`, the
rest of its layer is skipped, and its `RunError` is `agent_stopped` or
`agent_ended`.

## Invocations

`instance.invocations.get(invocation_id)` reads one invocation back, as
`azathoth invocation show` reports it: its workflow, when it was made, its
`status` (`succeeded`, `failed` or `incomplete`), its result or error, its
idempotency key, the input it was given, its `sensitivity`, its caller
metadata, and its run.
A finished run lists each step's status, attempts and confidence; a run
that has not finished names only its ID and how often it was resumed. Who
may read which invocation is the caller's to decide: azathoth-mcp, for
one, shows a caller only invocations it made.

| Call | Returns |
| --- | --- |
| `invocations.get(invocation_id)` | The `InvocationDetail`, as above. |
| `invocations.list(workflow_id, limit=None)` | Its `InvocationSummary` items, newest first, as `azathoth workflow invocations` lists them: when each was made, its `status`, its caller metadata, its `sensitivity`, and its run's ID once it has one (ADR 0128). |
| `invocations.resume(invocation_id, on_event=None, cancel=None)` | The `InvocationOutcome`, as `azathoth invocation resume` does: an incomplete invocation continues from the production state it started from, and its run from its journal, reporting events as `runs.invoke` does (ADR 0128). |

A workflow neither configured nor invoked is a `NotFoundError` to `list`.
`resume` refuses an invocation that has already completed, or that cannot
be resumed, as a `ConflictError`:

```text
Invocation <INVOCATION_ID> has already completed.
```

## What the Command Line Prints

Given `--remote`, every command prints from the service API's views what
it prints here from the database (ADR 0140), so the views hold all of it:

| View | Adds |
| --- | --- |
| `RunSummary` | `source`: what made the run, `configured`, `benchmark`, `experiment` or `production`. |
| `RunDetail` | `lineage`: where a child run sits below its parent and its root; `evaluations`: each judgment kept, with its evidence. |
| `RunStepDetail` | `resources`: what an executed step's strategy used, such as a model it called or a tool it ran; `passed_over`: the models it preferred to its own, which steps it must differ from took first (ADR 0171). |
| `InvocationSummary` | `error_code`: a failed invocation's code, such as `timeout`. |
| `ProductionState` | `emissions`: each value production returns, as a `ProductionEmission` naming where in its run it is read. |
| `InvocationDetail` | `request_digest`, `lineage`, `input_provenance`, and `citations`: each `CitationRecord` its run's steps kept, with its checks. |
| `BenchmarkDetail` | `cited_cases`, and `comparisons`: how many cases each comparison judges. |
| `ExecutionCandidate` | `total_tokens`, `total_latency_ms` and `total_cost_usd` its case runs measured, or `None` once any of them is not kept. |
| `OptimizationSummary` | `workflow_name`, `initial_candidates`, `final_experiment`, and each generation's `experiment`: an `OptimizationExperiment` with what it judged, what judging cost, and its winner's `OptimizedStep`s and scorecard. |

The tool commands read a tool's current artifacts through `tools.definition`,
`tools.implementations`, `tools.implementation`, `tools.test_cases` and
`tools.test_case`, which return a `ToolDefinitionDetail`, `ToolImplementationSummary`
items, a `ToolImplementationDetail` with its `ToolMcpBinding`, `ToolTestCaseSummary`
items and a `ToolTestCaseDetail`.

## Remotes

`instance.remote(url)` names a remote, served with `azathoth remote serve`,
to push to and pull from (ADR 0124). It is reached with `token=`, or the
token `AZATHOTH_REMOTE_TOKEN` holds, created on the remote with
`azathoth remote token create`:

```python
from uuid import UUID

from azathoth import api

workflow_id = UUID("11111111-1111-1111-1111-111111111111")

with api.open("azathoth.db") as instance:
    remote = instance.remote("https://azathoth.example.com")
    capabilities = remote.capabilities()
    pushed = remote.push(workflows=[workflow_id])
    pulled = remote.pull(workflows=[workflow_id])
```

| Call | Returns |
| --- | --- |
| `remote.capabilities()` | The remote's `Capabilities`: its protocol, versions, edition, plugins, and whether it accepts restricted data. |
| `remote.push(workflows=, tools=, benchmarks=)` | A `PushReport`: the revisions the remote received, numbered there, how many it held, and `warnings` of what would stop them from running there. |
| `remote.pull(workflows=, tools=, benchmarks=, include_restricted=False)` | A `PullReport`: the revisions saved here, the lineages forked, and the restricted benchmarks withheld. |
| `remote.status(workflows=, tools=, benchmarks=)` | A `RemoteStatus`: for each component named, or every one either side holds, its `Relation` (`in_sync`, `ahead`, `behind`, `diverged`, `local_only`, `remote_only`) and each side's latest revision; for each model, whether it is authorized here and at the remote. |

Tools are named as `(tool_id, version)`. A push sends each document's
latest revision, the revisions it was reached by, and what it needs there:
the tool versions its tool steps match, the child workflows its steps name,
and the content its benchmark cases hold, sending only what the remote
lacks. It moves the remote only forward; a lineage that diverged there is
refused, and is pulled first. A pull brings the same back, and forks a
lineage that diverged here on the revision it builds on. Restricted data is
pushed only to a remote that accepts it, and pulled only with
`include_restricted` (ADR 0123). What could not be gathered is named in
each report's `unresolved`. Production state and the portfolio never
travel.

A status reads the remote's portfolio whenever it reaches the remote, and
keeps it; a remote that cannot be reached is no error, but a status whose
remote side is unknown, each relation `None`, its models read from the last
portfolio kept, as of `portfolio_synced_at` (ADR 0125).

`instance.remotes` gives remotes names, so `instance.remote("origin")`
reaches the remote it names (ADR 0126). A name is 1 to 64 letters, digits,
`_` and `-`; it holds no `:`, `/` or `.`, so `instance.remote` reads
anything that does as a URL. Each name keeps the variable its token is read
from, `AZATHOTH_REMOTE_TOKEN` unless another is given, or the command that
prints it, and never a token (ADR 0141):

```python
with api.open("azathoth.db") as instance:
    instance.remotes.add("origin", "https://azathoth.example.com")
    instance.remotes.add(
        "staging",
        "https://staging.example.com",
        token_variable="AZATHOTH_STAGING_TOKEN",
    )
    instance.remotes.add(
        "team",
        "https://team.example.com",
        token_command=["gcloud", "auth", "print-identity-token"],
    )
    pushed = instance.remote("staging").push(workflows=[workflow_id])
```

A token command is run as its arguments, without a shell, when its remote
is reached; it has 30 seconds to print the token alone, which is kept in
the process until 30 seconds before a JWT's expiry, or for 5 minutes. A
connected instance asks for it before each request. A command that prints
no token is an `InvalidArgumentError`, saying why, before anything is sent.
`api.token_of(remote, environ=None)` returns the token a `NamedRemote` is
reached with now: the one its variable holds in `environ`, the process's
own environment unless given, or the one its command prints.

| Call | Returns |
| --- | --- |
| `remotes.list()` | Every `NamedRemote`, ordered by name: its `name`, `url`, `token_variable` or `token_command`, and `added_at`. |
| `remotes.get(name)` | The `NamedRemote` of a name. |
| `remotes.add(name, url, token_variable=None, token_command=None)` | The `NamedRemote` it named, its URL without a trailing `/`, its token read from `AZATHOTH_REMOTE_TOKEN` when neither is given. |
| `remotes.remove(name)` | The `NamedRemote` it forgot. The last portfolio read from its URL is forgotten too, unless another name is kept for it; nothing at the remote changes. |

A name already given is a `ConflictError`, and one never given a
`NotFoundError`:

```text
Remote <NAME> is already named, for <URL>; remove it first, or choose another name.
No remote is named '<NAME>'; name one with `azathoth remote add <NAME> <URL>`.
Remote name '<NAME>' is not one: use 1 to 64 letters, digits, '_' or '-'.
Token variable '<VARIABLE>' is not an environment variable's name: use letters, digits and '_', not beginning with a digit.
Give a remote a token variable or a token command, not both.
```

```text
No remote token was given; set <VARIABLE> to one created on the remote with `azathoth remote token create`.
Name a workflow, tool version or benchmark to send.
Remote URL '<URL>' is not an http or https URL.
```

A pulled workflow's steps may name requirements no model of this
portfolio meets, since the portfolio never travels.
`models.matching(step_requirements, scope="catalog")` names every model
the configured providers serve that meets them, each marked `authorized`
or not, so an operator can authorize one here; `MatchScope` names the two
scopes. A model outside the portfolio has no declared data policy, so it
never matches restricted input.

## Connecting to a Remote

`api.connect(url)` connects to the service API a remote serves (ADR 0137).
What it returns is an `Instance`, as `api.open` returns, whose every call
is sent to the remote and answered as the remote's policy allows; what it
changes there is recorded as the caller's. It is reached with `token=`, or
the token `AZATHOTH_REMOTE_TOKEN` holds, and `instance.remote(name).connect()`
connects to a remote this instance named, with the token its own variable
holds. Nothing is sent until a call is made:

```python
from azathoth import api


def names(instance: api.Instance) -> list[str]:
    return [workflow.name for workflow in instance.workflows.list()]


with api.open("azathoth.db") as local:
    here = names(local)

with api.connect("https://azathoth.example.com") as remote:
    there = names(remote)
```

`Instance` is a Protocol that `Azathoth` and `ConnectedInstance` both
satisfy: every collection of calls, `describe`, `closed` and `close`, but
`remote` and `remotes`, which no remote serves. A connected collection is
typed as the local one, and takes the same arguments, bound as Python
binds them; only those given are sent, so the rest take the call's
defaults at the remote. It is not the local class, and only its calls are
attributes.

A refusal raises the error the local call would have raised, of the
nearest kind this Azathoth knows, with the remote's message: a
`PermissionDeniedError` with the policy's reason, a `NotFoundError`, a
`ModelInUseError` with its `dependents`. Any call may also raise:

- `RemoteRefusedError`, for a refusal of no kind this Azathoth knows, with
  the `status` and the `refusal` code it was refused with, such as 401
  `unauthenticated`;
- `RemoteUnavailableError`, a `RemoteRefusedError` too, for such a refusal
  with 503, such as `audit_unavailable`, which may be tried again later;
- `RemoteUnreachableError`, for a remote not reached, or a server that
  answers as no remote serving the service API does.

The eight calls that take a callback for their events, such as `runs.run`,
are jobs a remote runs on its runners (ADR 0138): a connected instance
submits one, hands each event the remote streams to its `on_event`, asks
the remote to stop it once its `cancel` is cancelled, and returns its
result or raises its refusal, as the local call does. A callback that
raises is told no more, and the job goes on; a token cancelled before the
call sends nothing. A stream that drops is followed again from the last
event seen, up to 5 more times, and then given up while the job goes on.
A job of a remote that runs none is a `RemoteRefusedError`, 501 `job`, and
one a stopped server could not resume is a `RemoteRefusedError`, 409
`interrupted`, saying how to go on. Each other call is one request, and
once the instance is closed every call raises `InstanceClosedError`.

A connected instance's `jobs` reaches a remote's jobs apart from their calls. `submit`
queues one and returns its `JobAccepted` without waiting, `follow` waits
for one, handing on its events, and returns its result, `get` returns its
`JobView`, `list` the caller's own jobs, and `cancel` asks one to stop. A
local instance has no `jobs`:

```python
with api.connect("https://azathoth.example.com") as remote:
    accepted = remote.jobs.submit("benchmarks.run", benchmark_id, workflow_id)
    result = remote.jobs.follow(accepted.job_id)
```

```text
The remote at <URL> could not be reached: <REASON>
The remote at <URL> does not serve <CALL>; it may not serve the service API, which a remote does from Azathoth 1.6.
The remote at <URL> answered <CALL> with <STATUS> without saying why; it may not be an Azathoth remote.
The remote at <URL> answered <CALL> with something other than its result; it may serve another version of the service API.
The remote at <URL> dropped the events of job <JOB_ID> 6 times, so they are no longer followed; the job goes on there, and jobs.get finds it.
```

## Tracing and Content

`api.open(database, telemetry=..., content=...)` takes the telemetry that
traces runs and invocations, as `AZATHOTH_TRACING` does for the command
line, and the S3 location that keeps resolved content, as
`AZATHOTH_CONTENT_STORE` does. Without them, nothing is traced and content
is kept in the database.

## Actions

A remote asks its policy whether a caller may make each call, by the action
catalog's actions (ADRs 0127 and 0133), and tells its audit what the call
did. `azathoth.api.calls` lists each call once, as a `ServiceCall`, and each
call's docstring and this table say the same (ADR 0134):

- **Actions** are asked every time, for the resource the call names, such as
  a workflow by its `workflow_id`. A listing asks once, then for each
  resource it returns, and leaves out those refused.
- **Also** are asked only when what is written holds, such as
  `read_restricted` for a restricted case.
- **Audit** is what the call may tell the audit it did. Reading what is not
  restricted is not audited; reading restricted data always is.

A local instance asks nothing: its owner may do everything. The calls that
name this instance's own remotes are never served, since remotes never hold
each other's tokens.

A remote serves each other call at `POST /v1/calls/<NAME>`, its arguments
a JSON object by name and its answer the call's result as JSON, and
records what a caller changes as theirs (ADR 0136). The calls that take a
callback for their events, such as `runs.run`, are jobs a remote runs on
its runners, asking and telling as their calls do when they are submitted
(ADR 0138). The remote's README says how each call travels and is
refused.

| Call | Actions | Also | Audit |
| --- | --- | --- | --- |
| `describe` | `read_capabilities` |  |  |
| `remote` | never served |  |  |
| `workflows.list` | `read_catalog` |  |  |
| `workflows.get` | `read_catalog` |  |  |
| `workflows.history` | `read_catalog` |  |  |
| `workflows.check` | `read_catalog` |  |  |
| `workflows.export` | `read_catalog` |  |  |
| `workflows.compare_revisions` | `read_catalog` |  |  |
| `workflows.import_document` | `import_workflow` |  | `workflow_imported` |
| `tools.list` | `read_catalog` |  |  |
| `tools.versions` | `read_catalog` |  |  |
| `tools.get` | `read_catalog` |  |  |
| `tools.definition` | `read_catalog` |  |  |
| `tools.implementations` | `read_catalog` |  |  |
| `tools.implementation` | `read_catalog` |  |  |
| `tools.refused_side_effects` | `read_catalog` |  |  |
| `tools.refuse_side_effects` | `declare_policy` |  | `tool_side_effects_refused` |
| `tools.allow_side_effects` | `declare_policy` |  | `tool_side_effects_allowed` |
| `tools.declare_data_labels` | `declare_policy` |  | `tool_policy_declared` |
| `tools.test_cases` | `read_catalog` |  |  |
| `tools.test_case` | `read_catalog` |  |  |
| `tools.history` | `read_catalog` |  |  |
| `tools.export` | `read_catalog` |  |  |
| `tools.compare_revisions` | `read_catalog` |  |  |
| `tools.usage` | `read_catalog`, `read_runs` |  |  |
| `tools.import_document` | `import_tool` | `import_process_tool` for a process tool | `tool_imported`, `process_tool_imported` |
| `tools.from_mcp` | `tool_from_mcp` |  | `tool_made_from_mcp` |
| `tools.install_standard` | `install_standard_tools` |  | `standard_tools_installed` |
| `benchmarks.list` | `read_catalog` |  |  |
| `benchmarks.get` | `read_catalog` | `read_restricted` for a restricted benchmark | `restricted_read` |
| `benchmarks.history` | `read_catalog` |  |  |
| `benchmarks.export` | `read_catalog` | `read_restricted` for a restricted benchmark | `restricted_read` |
| `benchmarks.compare_revisions` | `read_catalog` | `read_restricted` for a restricted case | `restricted_read` |
| `benchmarks.cases` | `read_catalog` |  |  |
| `benchmarks.case` | `read_catalog` | `read_restricted` for a restricted case | `restricted_read` |
| `benchmarks.import_document` | `import_benchmark` |  | `benchmark_imported` |
| `benchmarks.create` | `edit_benchmark` |  | `benchmark_created` |
| `benchmarks.add_case` | `edit_benchmark` | `read_runs` when the case is made from a run; `read_restricted` when the case is made from a run of restricted input | `benchmark_case_added`, `restricted_read` |
| `benchmarks.update_case` | `edit_benchmark` |  | `benchmark_case_changed` |
| `benchmarks.remove_case` | `edit_benchmark` |  | `benchmark_case_removed` |
| `benchmarks.executions` | `read_runs` |  |  |
| `benchmarks.execution` | `read_runs` |  |  |
| `benchmarks.run` | `run_benchmark` |  | `benchmark_run` |
| `benchmarks.compare` | `run_benchmark` |  | `benchmark_run` |
| `goals.list` | `read_catalog` |  |  |
| `goals.get` | `read_catalog` |  |  |
| `goals.import_document` | `import_goal` |  | `goal_imported` |
| `models.list` | `read_portfolio` |  |  |
| `models.get` | `read_portfolio` |  |  |
| `models.matching` | `read_portfolio` |  |  |
| `models.usage` | `read_catalog`, `read_runs` |  |  |
| `models.embed` | `run_workflow` |  |  |
| `providers.list` | `read_portfolio` |  |  |
| `portfolio.list` | `read_portfolio` |  |  |
| `portfolio.add` | `authorize_model` |  | `model_authorized` |
| `portfolio.set_data_policy` | `declare_policy` |  | `data_policy_declared` |
| `portfolio.remove` | `authorize_model` |  | `model_removed` |
| `judges.list` | `read_portfolio` |  |  |
| `judges.add` | `manage_judges` |  | `judge_added` |
| `judges.remove` | `manage_judges` |  | `judge_removed` |
| `runs.list` | `read_runs` |  |  |
| `runs.get` | `read_runs` | `read_restricted` for a run of restricted input | `restricted_read` |
| `runs.annotations` | `read_runs` |  |  |
| `runs.feedback` | `read_runs` |  |  |
| `runs.children` | `read_runs` |  |  |
| `runs.interrupted` | `read_runs` |  |  |
| `runs.replays` | `read_runs` |  |  |
| `runs.replay_summary` | `read_runs` |  |  |
| `runs.readiness` | `read_catalog` |  |  |
| `runs.run` | `run_workflow` |  | `workflow_run` |
| `runs.try_step` | `run_workflow` |  | `step_tried` |
| `runs.invoke` | `invoke` |  | `workflow_invoked` |
| `runs.record_feedback` | `annotate_run` |  | `run_annotated` |
| `runs.resume` | `annotate_run` |  | `run_resumed` |
| `invocations.list` | `read_runs` |  |  |
| `invocations.get` | `read_runs` | `read_restricted` for a run of restricted input | `restricted_read` |
| `invocations.annotations` | `read_runs` |  |  |
| `invocations.resume` | `annotate_run` |  | `run_resumed` |
| `production.get` | `read_catalog` |  |  |
| `production.revisions` | `read_catalog` |  |  |
| `production.promote` | `promote` | `read_runs` when promoted from an experiment | `workflow_promoted` |
| `production.roll_back` | `promote` |  | `workflow_rolled_back` |
| `experiments.list` | `read_runs` |  |  |
| `experiments.get` | `read_runs` |  |  |
| `experiments.compare` | `read_runs` |  |  |
| `experiments.promotable` | `read_runs` |  |  |
| `optimization.optimize` | `optimize` |  | `workflow_optimized` |
| `spend.report` | `read_spend` |  |  |
| `budgets.list` | `read_spend` |  |  |
| `budgets.set` | `set_budget` |  | `budget_set` |
| `budgets.clear` | `set_budget` |  | `budget_cleared` |
| `budgets.set_output_allowance` | `set_budget` |  | `budget_set` |
| `wiki.subjects` | `read_wiki_evidence` |  | `wiki_read` |
| `wiki.read` | `read_wiki_evidence` | `read_restricted` for a reading of restricted evidence | `wiki_read`, `restricted_read` |
| `wiki.receipt` | `read_wiki_evidence` | `read_restricted` for a receipt of restricted evidence | `wiki_read`, `restricted_read` |
| `wiki.page` | `read_wiki_evidence` | `read_restricted` for a page of restricted evidence | `wiki_read`, `restricted_read` |
| `wiki.topic` | `read_wiki_evidence` | `read_restricted` for a topic of restricted evidence | `wiki_read`, `restricted_read` |
| `wiki.recall` | `read_wiki_evidence` | `read_restricted` for a recall of restricted evidence; `run_workflow` when the recall would embed with the wiki's embedding model | `wiki_read`, `restricted_read` |
| `wiki.embedding` | `read_wiki_evidence` | | `wiki_read` |
| `wiki.set_embedding` | `judge_wiki` | | `wiki_embedding_set` |
| `wiki.clear_embedding` | `judge_wiki` | | `wiki_embedding_cleared` |
| `wiki.submit` | `submit_wiki` |  | `wiki_submitted` |
| `wiki.grants` | `read_wiki_evidence` |  | `wiki_read` |
| `wiki.grant` | `grant_wiki` |  | `wiki_granted` |
| `wiki.revoke` | `grant_wiki` |  | `wiki_revoked` |
| `wiki.workflow` | `read_wiki_evidence` |  | `wiki_read` |
| `wiki.set_workflow` | `judge_wiki` |  | `wiki_workflow_set` |
| `wiki.clear_workflow` | `judge_wiki` |  | `wiki_workflow_cleared` |
| `wiki.judge` | `judge_wiki` | `read_restricted` for a pass over restricted evidence | `wiki_verdict`, `restricted_read` |
| `wiki.weigh` | `judge_wiki` | `read_restricted` for a weighing pass over restricted evidence | `wiki_weight`, `restricted_read` |
| `wiki.waiting` | `read_wiki_evidence` | `read_restricted` for what waits of restricted evidence | `wiki_read`, `restricted_read` |
| `context.list` | `read_context` | `read_restricted` for restricted values | `context_read`, `restricted_read` |
| `context.get` | `read_context` | `read_restricted` for restricted values | `context_read`, `restricted_read` |
| `context.set` | `write_context` |  | `context_set` |
| `context.unset` | `write_context` |  | `context_unset` |
| `context.history` | `read_context` | `read_restricted` for restricted values | `context_read`, `restricted_read` |
| `context.compactor` | `read_context` |  | `context_read` |
| `context.set_compactor` | `compact_context` |  | `context_compactor_set` |
| `context.clear_compactor` | `compact_context` |  | `context_compactor_cleared` |
| `context.compact` | `compact_context` | `read_restricted` for a slice holding restricted values | `context_compacted`, `restricted_read` |
| `agents.list` | `read_agents` |  | `agent_read` |
| `agents.get` | `read_agents` |  | `agent_read` |
| `agents.history` | `read_agents` |  | `agent_read` |
| `agents.paused_runs` | `read_agents` |  | `agent_read` |
| `agents.grants` | `read_agents` |  | `agent_read` |
| `agents.create` | `manage_agents` |  | `agent_created` |
| `agents.launch` | `manage_agents`, `invoke` |  | `agent_launched` |
| `agents.set_loop` | `manage_agents` |  | `agent_looped` |
| `agents.grant` | `manage_agents` |  | `agent_granted` |
| `agents.revoke` | `manage_agents` |  | `agent_revoked` |
| `agents.pause` | `manage_agents` |  | `agent_paused` |
| `agents.resume` | `manage_agents` |  | `agent_resumed` |
| `agents.stop` | `manage_agents` |  | `agent_stopped` |
| `agents.end` | `manage_agents` |  | `agent_ended` |
| `remotes.list` | never served |  |  |
| `remotes.get` | never served |  |  |
| `remotes.add` | never served |  |  |
| `remotes.remove` | never served |  |  |

## Errors

Every error the API raises on purpose is an `ApiError` with a stable `code`:

| Error | Code | Raised when |
| --- | --- | --- |
| `InstanceNotFoundError` | `instance_not_found` | The SQLite file does not exist. |
| `InstanceUnavailableError` | `instance_unavailable` | PostgreSQL is named without the `postgres` extra. |
| `InstanceSchemaError` | `instance_schema` | The PostgreSQL database does not hold this Azathoth's schema. |
| `InstanceClosedError` | `instance_closed` | A call is made on a closed instance. |
| `NotFoundError` | `not_found` | No workflow, tool version, benchmark or goal has the ID named, no remote the name, or no MCP server serves the tool named. |
| `RevisionNotFoundError` | `revision_not_found` | It has no revision with the number named; a `NotFoundError` too. |
| `InvalidArgumentError` | `invalid_argument` | A history limit is below 1; a `ValueError` too. |
| `ConflictError` | `conflict` | A model is already authorized, or is a semantic judge, or another goal has the ID of one to import. |
| `ModelInUseError` | `model_in_use` | Active production uses the model; a `ConflictError` too. |
| `BudgetExceededError` | `budget_exceeded` | A budget refused a model call before it was asked, such as an embedding's; a `ConflictError` too (ADR 0164). |
| `ProviderConfigurationError` | `provider_configuration` | Bedrock is on without boto3, without a region, or with unusable prices. |
| `ProviderUnavailableError` | `provider_unavailable` | A provider could not be asked what it serves. |
| `InvalidDocumentError` | `invalid_document` | A document to import is refused; an `InvalidArgumentError` too. |
| `InvalidAuthorError` | `invalid_author` | The author given, or `AZATHOTH_AUTHOR`, is not `Name <email>` or `Name`, or no author can be told; an `InvalidArgumentError` too. |
| `RunNotStartedError` | `run_not_started` | No executable candidate could be made, such as for a missing tool. |
| `WorkflowResultMissingError` | `workflow_result_missing` | A workflow to promote declares no result. |
| `ExperimentNotFoundError` | `experiment_not_found` | No experiment has the ID named; a `NotFoundError` too. |
| `CandidateUnavailableError` | `candidate_unavailable` | No candidate of a workflow to promote could be made with the models authorized now. |
| `CandidateRebuildError` | `candidate_rebuild` | An experiment's winner cannot be rebuilt from the latest revision; a `CandidateUnavailableError` too. |
| `NothingToRollBackToError` | `nothing_to_roll_back_to` | The workflow is not in production, has no earlier revision, or the one named is already active; a `ConflictError` too. |
| `ContentUnavailableError` | `content_unavailable` | Content a call reads, such as a run's record of citation checks, is not in the content store, or is not what it should be. |
| `ModelNotAuthorizedError` | `model_not_authorized` | A step of the state a rollback would restore has no model the portfolio authorizes, or a judge to add is not authorized; a `ConflictError` too. |
| `RunNotResumableError` | `run_not_resumable` | The run finished, executes an invocation, is still held by another process, or its journal cannot be resumed; a `ConflictError` too. |
| `RunCancelledError` | `run_cancelled` | The run's token was cancelled before it finished, a benchmark's between its cases, or an optimization's between its candidates. |
| `JudgeUnavailableError` | `judge_unavailable` | A benchmark's semantic cases have no judge that may judge them, or a judge failed; a `ConflictError` too. |
| `RemoteUnreachableError` | `remote_unreachable` | A remote was not reached, or answered as no remote does. |
| `RemoteProtocolError` | `remote_protocol` | A remote speaks another protocol; nothing was sent. |
| `RemoteRefusedError` | `remote_refused` | A remote refused a push or pull, or a call of a connected instance with no kind this Azathoth knows, or what it sent cannot be kept here. |
| `RemoteUnavailableError` | `remote_unavailable` | A remote refused a call with 503 and no kind this Azathoth knows, such as when its audit is down; it may answer later. A `RemoteRefusedError` too (ADR 0137). |
| `RemoteDivergedError` | `remote_diverged` | A pushed lineage diverged at the remote; a `ConflictError` too. |
| `McpUnavailableError` | `mcp_unavailable` | An MCP server to make a tool from could not be reached or listed, or needs an authorization variable that is not set. |
| `PermissionDeniedError` | `permission_denied` | A remote's policy refused the caller the call's action; its message is the policy's reason (ADR 0127). A local instance never raises it. |

```text
Database <PATH> does not exist; run azathoth init.
This Azathoth instance is closed.
Workflow <WORKFLOW_ID> is not configured.
Workflow <WORKFLOW_ID> has no revision <NUMBER>.
Tool <TOOL_ID>@<VERSION> is not configured.
Tool <TOOL_ID>@<VERSION> has no revision <NUMBER>.
Benchmark dataset <BENCHMARK_ID> is not configured.
Benchmark dataset <BENCHMARK_ID> has no revision <NUMBER>.
Tool <TOOL_ID> is not configured.
Goal <GOAL_ID> is not configured.
Goal <GOAL_ID> already exists.
MCP server <SERVER> serves no tool named '<TOOL>'.
A history limit must be at least 1.
Model '<IDENTIFIER>' is not currently available.
Model '<IDENTIFIER>' is already authorized.
Model '<IDENTIFIER>' is not authorized.
Model '<IDENTIFIER>' is a semantic judge and was not deauthorized; remove it from the rotation first with: azathoth judge remove <IDENTIFIER>
Model '<IDENTIFIER>' is used by active production and was not deauthorized.
Workflow document must declare a result.
The run was cancelled.
```

The not-found messages are the ones the matching CLI commands print.
