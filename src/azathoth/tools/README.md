# Tools

`azathoth.tools` defines Azathoth's durable tool capability, implementation,
resolution, execution, and verification architecture.

A tool is not represented as one opaque executable object.

V1 deliberately separates several concepts:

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

with persistence, resolution, and verification remaining independent concerns.

The central architectural distinction is:

```text
capability
    ≠
implementation
    ≠
execution
```

# Architectural Role

The tool subsystem allows workflows to depend on durable capabilities without
embedding runtime execution machinery directly into workflow specifications.

Conceptually:

```text
DURABLE REQUIREMENT

ToolRequirement
      │
      ▼

CAPABILITY RESOLUTION

ToolResolver
      │
      ▼
ToolDefinition
      │
      ▼

IMPLEMENTATION RESOLUTION

ToolImplementationResolver
      │
      ▼
ToolImplementation
      │
      ▼

EXECUTION ADAPTATION

ToolExecutor
      │
      ▼
ToolStrategy
      │
      ▼
Strategy
```

The package also provides:

```text
ToolRepository

ToolCatalog
ToolImplementationCatalog

ToolTestCase
ToolVerifier
ToolVerification
```

These pieces are intentionally separated so that capability identity,
implementation choice, execution, persistence, and empirical verification do
not become one hidden policy layer.

# Public Surface

The V1 tools package exports:

```python
from azathoth.tools import (
    InMemoryToolRepository,
    PythonToolExecutor,
    SQLiteToolRepository,
    ToolCatalog,
    ToolCatalogLoader,
    ToolDefinition,
    ToolDocument,
    ToolDocumentRevision,
    ToolEntrypointError,
    ToolExecutionError,
    ToolExecutor,
    ToolImplementation,
    ToolImplementationCatalog,
    ToolImplementationResolver,
    ToolInputSchema,
    ToolMatcher,
    ToolOutputSchema,
    ToolRepository,
    ToolRequirement,
    ToolRequirementMatch,
    ToolRequirements,
    ToolResolver,
    ToolStrategy,
    ToolTestCase,
    ToolTestResult,
    ToolVerification,
    ToolVerifier,
    UnsupportedToolRuntimeError,
    decode_tool_document,
    earliest_identical_tool_revision,
    encode_tool_document,
    require_tool_repository,
)
```

That public API spans several layers, but those layers retain explicit
responsibility boundaries.

# ToolDefinition

`ToolDefinition` describes a durable, versioned tool capability.

It is immutable.

Conceptually:

```text
ToolDefinition
├── id
├── name
├── description
├── version
├── input_schema
└── output_schema
```

A tool definition answers:

```text
What capability exists?

What structured input does it accept?

What structured output does it promise?
```

It does not answer:

```text
Which implementation executes it?

Which runtime executes that implementation?

Which implementation should be preferred?
```

Those are separate concerns.

# Tool Identity and Version

A tool definition has:

```text
id

version
```

The pair:

```text
(tool id, tool version)
```

identifies one exact durable capability contract.

The same tool identity may therefore have multiple definition versions.

Conceptually:

```text
Tool ID
   │
   ├── version 1.0.0
   ├── version 2.0.0
   └── version 3.0.0
```

This allows capability evolution without conflating versions of the contract.

# ToolInputSchema

`ToolInputSchema` wraps structured JSON-compatible schema data describing a
tool's expected input.

```text
ToolInputSchema
└── json_schema
```

The schema itself is durable data.

It is not executable validation code or a runtime adapter.

# ToolOutputSchema

`ToolOutputSchema` similarly describes the structured output contract.

```text
ToolOutputSchema
└── json_schema
```

Together:

```text
input schema
     │
     ▼
ToolDefinition
     │
     ▼
output schema
```

describe the capability boundary independently from any implementation source.

# Capability Is Not Implementation

The fundamental tool-domain distinction is:

```text
ToolDefinition
    capability contract

ToolImplementation
    executable realization
```

A tool definition may exist even when no executable implementation is
available in the current runtime.

Likewise, multiple implementations may realize the same exact tool definition.

```text
ToolDefinition
      │
      ├── ToolImplementation A
      ├── ToolImplementation B
      └── ToolImplementation C
```

Capability identity therefore does not imply implementation identity.

# ToolRequirement

`ToolRequirement` describes one required capability.

It is immutable and contains:

```text
name

optional version

optional runtime
```

Example:

```python
from azathoth.tools import ToolRequirement

requirement = ToolRequirement(
    name="word_count",
    version="1.0.0",
    runtime="python",
)
```

These fields participate at different stages of resolution.

That distinction matters.

# Requirement Semantics

The capability portion of a requirement is:

```text
name

optional version
```

The runtime portion is:

```text
optional runtime
```

V1 does not treat runtime as part of capability-definition matching.

Instead:

```text
name/version
    │
    ▼
ToolDefinition resolution

runtime
    │
    ▼
ToolImplementation resolution
```

This keeps:

```text
what capability is required
```

separate from:

```text
what kind of implementation may realize it
```

# ToolRequirements

`ToolRequirements` is an immutable ordered collection of
`ToolRequirement` objects.

```text
ToolRequirements
├── requirement 1
├── requirement 2
└── requirement 3
```

Resolution preserves declaration order.

This gives callers deterministic correspondence between requested capabilities
and their resolution results.

# ToolMatcher

`ToolMatcher` defines deterministic capability matching.

For one definition and one requirement:

```text
definition.name
    must equal
requirement.name
```

If the requirement has a version:

```text
definition.version
    must equal
requirement.version
```

If the requirement version is absent, every version with the matching name may
match.

Conceptually:

```text
ToolRequirement(
    name="word_count",
    version=None,
)
        │
        ▼
word_count 1.0.0
word_count 2.0.0
word_count 3.0.0
```

assuming those definitions exist in catalog order.

# Runtime Does Not Affect Definition Matching

`ToolMatcher` does not inspect the requirement's runtime.

This is intentional.

```text
ToolMatcher
    capability matching

ToolImplementationResolver
    runtime constraint matching
```

A Python requirement and JavaScript requirement still refer to the same durable
tool capability if their name and version match.

The runtime determines which implementation is acceptable, not which
capability definition exists.

# ToolRequirementMatch

`ToolRequirementMatch` records whether a requirement matched at least one
definition.

```text
ToolRequirementMatch
├── requirement
└── matched
```

It is an immutable result of capability matching.

It does not contain implementation choice or execution evidence.

# ToolCatalog

`ToolCatalog` is an immutable reproducible inventory of durable
`ToolDefinition` objects.

```text
ToolCatalog
└── definitions: tuple[ToolDefinition, ...]
```

Catalog order is preserved.

The catalog rejects duplicate references for the same:

```text
(tool id, tool version)
```

pair.

This ensures one exact capability reference appears at most once in a catalog.

# ToolCatalog Queries

V1 supports exact and grouped lookup.

An exact definition may be resolved by:

```text
tool id + version
```

The catalog may also return:

```text
all definitions for one tool ID

all versions for one tool ID

all definitions with one exact name
```

The catalog does not rank or optimize those results.

It is immutable inventory.

# ToolResolver

`ToolResolver` performs deterministic capability resolution over a
`ToolCatalog`.

```text
ToolRequirement
      │
      ▼
ToolResolver
      │
      ▼
ToolMatcher
      │
      ▼
ToolDefinition(s)
```

Resolution preserves catalog order.

For example, if the catalog contains:

```text
word_count 1.0.0
word_count 2.0.0
```

then:

```text
ToolRequirement(
    name="word_count",
)
```

may resolve both definitions in that same order.

An exact version requirement resolves only matching definitions.

Unknown capabilities or versions resolve to an empty tuple.

# Empty Resolution Is Explicit

`ToolResolver.resolve()` does not manufacture a fallback.

```text
unknown requirement
      │
      ▼
()
```

Likewise:

```text
requested version unavailable
      │
      ▼
()
```

Higher-level candidate generation determines what such a failure means for the
workflow being constructed.

The tool resolver itself remains deterministic and policy-light.

# ToolImplementation

`ToolImplementation` describes a durable, versioned executable realization of
one exact tool definition.

It is immutable.

Conceptually:

```text
ToolImplementation
├── id
├── tool_id
├── tool_version
├── version
├── runtime
├── entrypoint
├── source
├── command            (process implementations only)
├── timeout_seconds    (process implementations only)
├── side_effects       (left out when undeclared)
├── data_labels        (left out when undeclared)
└── replayable         (left out unless true)
```

Several identities therefore coexist deliberately:

```text
tool_id
    capability identity

tool_version
    capability contract version

implementation id
    implementation identity

implementation version
    implementation version
```

These must not be collapsed.

# Implementation Version Versus Tool Version

Consider:

```text
ToolDefinition
    tool_id = A
    version = 2.0.0
```

An implementation may be:

```text
ToolImplementation
    id = X
    tool_id = A
    tool_version = 2.0.0
    version = 1.3.0
```

The two versions mean different things.

```text
tool_version
    version of the capability contract implemented

version
    version of this implementation artifact
```

This separation allows implementation changes without redefining the tool
capability itself.

# What an Implementation Does, and What It May Be Given

An implementation declares what it may do beyond returning its output, as
`side_effects`, and the labels of the data it may be given, as
`data_labels` (ADR 0163):

```text
side_effects
    read      reads data beyond its inputs, such as a file or a bucket
    write     writes data somewhere outside Azathoth
    delete    deletes data somewhere outside Azathoth
    send      sends data out of the instance, such as a query to a service
    spend     costs money to run, such as a paid search
    []        none of these

data_labels
    public, internal, restricted: at least one
```

Each is kept in that order, each name once, so a declaration digests the
same however it was written. An implementation that declares neither
serializes without them, so its digest is what it was before 1.8.

What is undeclared is assumed broadly:

```text
side_effects undeclared   →   SIDE_EFFECTS, all five
data_labels undeclared    →   UNDECLARED_DATA_LABELS, public and internal
```

`side_effects_in_effect` and `data_labels_in_effect` return what an
implementation may do and be given, declared or not, and `may_receive(label)`
whether it may be given data of a label, data without one counting as
internal.

Every standard tool declares both. `split_s3_object` may read and write,
`read_s3_object` may read, and the rest do none of these; each may be given
data of every label. `run_workflow`, `loop_workflow` and `map_workflow`
declare none: recording a child's run is Azathoth's own work, and the
child's own tool steps are guarded as any run's.

A declaration is its author's word. Azathoth does not check that a tool does
only what it declares.

An implementation may also say it is `replayable`: a step running it may
then replay its recorded outputs instead of running it again, as a step
asking a model replays its answers ([ADR 0177](../../../docs/adrs/0177-replay-tool-steps.md)). Only an implementation that
declares its side effects, and they are `read` at most, may say so, and
none given content or keeping an extraction, since a replayed output names
nothing kept:

```text
A replayable tool implementation does nothing but read; this one may write.
```

The standard `wiki_recall`, `wiki_page` and `wiki_read` are replayable, from
their implementations' version 1.1.0. An implementation that does not say
so serializes without it, so its digest is what it was.

A replayable tool's output is kept under its key, `tool_replay_key`: the
implementation's content digest, the inputs the step binds, and what the
tool reads at, which its runtime's executor says as `replay_reads`. The
wiki's executor says the wiki's revision, the reader the step's run reads
as, its caller and, for a tree not started for production, the tree; so a
changed wiki asks again, and an output is never given for another
caller's, reader's or tree's. A `ToolStrategy` names that key before it
runs, as `replay_key`, and its output's metrics name it, so the run's
evidence holds it; a tool that is not replayable names none.

## The Operator's Word

An instance's operator may declare, for one implementation, the labels it
may be given here, whatever its document says. A `ToolDataLabelPolicy` is
kept by a `ToolPolicyRepository` (in memory, SQLite, or the SQL database
`Repositories.tool_policies` opens) in `tool_data_label_policies`, beside the
implementation and never in it, with its author and when it was declared.
It outranks the implementation's own while it stands.

The operator may also refuse side effects for the whole instance. Each
`RefusedSideEffect` is kept in `tool_refused_side_effects` with who first
refused it and when, and `refused_tool_side_effects(policies)` returns them
as a set. Both tables are schema version 11's.

## Guarded Where Data Is Sent

`AzathothRuntime` takes `tool_data_labels`, the labels the operator declared
by implementation, and `refused_tool_side_effects`, and gives both to its
`ToolImplementationResolver`, which gives them to each `ToolStrategy` it
builds. Before a tool step writes any input file or starts any process:

```text
may the tool do something this instance refuses?
    yes  →  ToolSideEffectRefusedError, "Step <STEP_ID> ran nothing. ..."

may the tool be given data of the running step's label?
    no   →  ToolDataRefusedError, "Step <STEP_ID> sent nothing. ..."
```

`tool_side_effect_refusal` and `tool_data_refusal` write the reasons, each
naming the tool, its implementation, why, and the command that would let it.
`ToolStrategy.side_effect_refusal()` and `ToolStrategy.refusal(label)` return
them without running anything, which is how readiness names them.

# Runtime

`ToolImplementation.runtime` names the execution runtime required by the
implementation.

Azathoth supports four runtimes:

```text
mcp        a tool an MCP server serves, called by McpToolExecutor
process    source executed as a script by ProcessToolExecutor
python     trusted source executed in process by PythonToolExecutor
workflow   a child workflow invoked in process by WorkflowToolExecutor
```

`supported_tool_runtimes()` returns them. Runtimes are checked before anything
runs:

- `tool import` rejects a document whose implementation uses another runtime,
  before the database is opened
- candidate generation raises `WorkflowGenerationError`
- execution raises `UnsupportedToolRuntimeError`

```text
Tool implementation <ID> uses unsupported runtime 'javascript'; supported runtimes: context, mcp, process, python, wiki, workflow.
```

Stored records are never rejected on decode, so the check lives at import and
generation rather than in the model.

Runtime is implementation metadata.

It is not part of the `ToolDefinition`.

That means the same capability contract can theoretically have multiple
runtime realizations:

```text
ToolDefinition
      │
      ├── Python implementation
      ├── JavaScript implementation
      └── other implementation
```

subject to available executors.

When a step's requirement names no runtime, an implementation on the
`workflow` runtime is chosen before the others; otherwise they are taken in
the order the catalog holds them. A requirement that names a runtime is met
only by implementations on it.

## The Workflow Runtime

A `workflow` implementation invokes child workflows in the process running
its step (ADR 0159). It runs no source: its entrypoint names one of the
engine's operations.

```text
run    invoke one child and return its result
loop   invoke a child until it is done, carrying its state
map    invoke a child once per item of a list, several at a time
```

It may declare a timeout, and declares no command, environment grants or
content inputs:

```json
{
  "id": "c1000000-0000-4000-8000-000000000016",
  "tool_id": "c1000000-0000-4000-8000-000000000001",
  "tool_version": "1.0.0",
  "version": "1.0.0",
  "runtime": "workflow",
  "entrypoint": "run",
  "timeout_seconds": 60.0
}
```

Each child is invoked as `azathoth workflow invoke --idempotency-key` would
invoke it, against the database and providers Azathoth's environment
configures, under its step attempt's key and lineage. An application that
invokes children some other way makes its own `ChildWorkflows` current for
the work inside `providing_child_workflows(...)`.

# Entrypoint

`ToolImplementation.entrypoint` identifies the callable entrypoint inside the
implementation source.

V1 defaults this field to:

```text
run
```

The executor owns interpreting that entrypoint according to the implementation
runtime.

An MCP implementation declares no entrypoint, and is serialized without one.
A workflow implementation's entrypoint names the engine's operation it runs:
`run`, `loop` or `map`.

# Source

`ToolImplementation.source` stores the implementation source as durable data.
Every implementation but an MCP or a workflow one declares a source; an MCP
one declares its binding instead, and a workflow one the operation it runs.

This is a major architectural distinction:

```text
durable implementation description
    =
ToolImplementation

execution machinery
    =
ToolExecutor
```

The implementation contains what should be executed.

The executor provides the runtime semantics for executing it.

# ToolImplementationCatalog

`ToolImplementationCatalog` is an immutable ordered inventory of durable
implementation artifacts.

```text
ToolImplementationCatalog
└── implementations: tuple[ToolImplementation, ...]
```

Duplicate implementation identifiers are rejected.

The catalog supports:

```text
exact implementation lookup

all implementations for one tool identity

all implementations for one exact tool definition version
```

Catalog order is preserved.

# Implementation Resolution

`ToolImplementationResolver` maps a resolved `ToolDefinition` to
implementations for that exact capability version.

```text
ToolDefinition
      │
      ▼
(tool id, version)
      │
      ▼
ToolImplementationCatalog
      │
      ▼
matching implementations
```

The resolver requires:

```text
implementation.tool_id
    =
definition.id

implementation.tool_version
    =
definition.version
```

This prevents an implementation targeting one version of a capability from
silently executing for another version.

# Runtime-Constrained Implementation Resolution

When resolving for a full `ToolRequirement`, the implementation resolver can
also apply its optional runtime constraint.

```text
ToolDefinition
      │
      ▼
exact matching implementations
      │
      ▼
requirement.runtime
      │
      ▼
runtime-compatible implementations
```

If no runtime is specified:

```text
all exact-definition implementations
```

are returned.

If a runtime is specified:

```text
implementation.runtime == requirement.runtime
```

must also hold.

# Resolution Does Not Rank Implementations

`ToolImplementationResolver` returns matching implementations.

It does not decide which one is "best." It orders them only by what may
run at all: `resolve_for_requirement` puts those that do nothing the
instance refuses first, then those that may be given the run's label, then,
for a requirement that names no runtime, those that run children in process
(ADRs 0159, 0163).

```text
resolution
    ≠
ranking

resolution
    ≠
optimization
```

If multiple matching implementation artifacts exist, that multiplicity remains
explicit for higher-level policy.

The resolver does not silently introduce:

```text
cheapest selection

fastest selection

latest-version preference

arbitrary first-item preference
```

as optimization policy.

# Process Implementations

A `process` implementation declares the command that interprets its source,
and optionally a timeout:

```json
{
  "runtime": "process",
  "entrypoint": "run",
  "source": "import json\nimport sys\n...",
  "command": ["python3"],
  "timeout_seconds": 30.0
}
```

The source is the script itself, so the implementation's content digest covers
exactly what executes.

Validation rules:

```text
Process tool implementations must declare a command.
Process tool implementation command arguments cannot be empty.
Only process tool implementations may declare a command or timeout.
```

An implementation that leaves `command` and `timeout_seconds` unset serializes
without them. Existing Python tools therefore keep byte-identical documents and
unchanged content digests, and re-importing one over its latest revision
appends nothing.

# ToolExecutor

`ToolExecutor` is the runtime execution protocol.

It defines:

```python
async def execute(
    implementation: ToolImplementation,
    inputs: dict[str, JsonValue],
) -> dict[str, JsonValue]: ...
```

The boundary is therefore:

```text
ToolImplementation
        +
structured inputs
        │
        ▼
ToolExecutor
        │
        ▼
structured output
```

The protocol does not require a specific runtime implementation.

# RuntimeToolExecutor

`RuntimeToolExecutor` is the executor Azathoth composes everywhere tools run:
candidate generation, production, and `tool verify`.

It dispatches each implementation to the executor registered for its runtime:

```text
ToolImplementation(runtime="python")   ──► PythonToolExecutor
ToolImplementation(runtime="process")  ──► ProcessToolExecutor
anything else                          ──► UnsupportedToolRuntimeError
```

`default_tool_executors()` returns a fresh executor per supported runtime.

# Tool Implementation Is Not Tool Executor

Another critical distinction is:

```text
ToolImplementation
    durable executable artifact

ToolExecutor
    process-local execution service
```

The implementation may be persisted and reconstructed.

The executor is runtime behavior.

This mirrors Azathoth's broader separation between durable intent and
process-local executable services.

# PythonToolExecutor

V1 provides `PythonToolExecutor`.

It executes trusted Python tool implementations in process.

```text
ToolImplementation(runtime="python")
        │
        ▼
PythonToolExecutor
        │
        ▼
load source
        │
        ▼
resolve entrypoint
        │
        ▼
call with structured inputs
        │
        ▼
structured output
```

The executor supports both synchronous and awaitable entrypoint results.

A synchronous entrypoint runs in a worker thread through `asyncio.to_thread`,
so a slow tool never blocks the event loop that its concurrent workflow
siblings share. An async entrypoint is awaited on the event loop.

# Trusted In-Process Execution

`PythonToolExecutor` is explicitly an executor for trusted Python
implementations.

It evaluates implementation source in process using a constrained builtin
namespace.

This is not a general-purpose operating-system sandbox.

The architectural guarantee is narrower:

```text
known runtime
+
controlled execution path
+
structured input/output validation
```

Applications must not interpret in-process tool execution as isolation of
untrusted arbitrary code.

# Supported Runtime

The Python executor validates that the implementation runtime is one it
supports.

Unsupported runtimes raise:

```text
UnsupportedToolRuntimeError
```

An executor therefore does not silently attempt to interpret implementation
source using the wrong runtime.

# McpToolExecutor

`McpToolExecutor` runs an `mcp` implementation by calling the tool its
binding names (ADR 0119). The binding is durable data, as a source is:

```text
McpToolBinding
├── server          a stdio server's command, or an HTTP server's URL
├── tool            the name the server lists the tool under
├── schema_digest   mcp_schema_digest(inputSchema, outputSchema) when pinned
└── credentials     an HTTP server's authorization variable
```

Each call opens its own connection, lists the server's tools, every page,
and calls the tool only while the digest of its served schemas is the
pinned one. The inputs are the call's arguments. The output is the tool's
structured content, or its text blocks joined by newlines as `text`; a
result holding an image, audio or a resource fails, naming the kind. A
result marked as an error, an unreachable server and a call that outlasts
the implementation's timeout fail with `ToolExecutionError`, quoting at most
the last 500 characters of what the server said.

A stdio server is started with the environment a process tool would get, its
base variables and grants and the step's trace context, but no lineage and
no timeout variable. An HTTP server is sent `traceparent`, `tracestate` and
`Authorization: Bearer` with the value of the authorization variable, read
when the call is made; a variable that is not set fails the step before
anything is sent.

The MCP SDK is the `azathoth-ai[mcp]` extra. Only `azathoth.tools.mcp_client`
imports it, and only when an MCP implementation runs, so
`McpUnavailableError` names the extra where it is missing.

`McpToolExecutor.served_tool` lists a server's tools without calling
anything, and `mcp_tool_document` turns what it lists into a pinned tool
document, which is how `azathoth tool from-mcp` writes one.

# ProcessToolExecutor

`ProcessToolExecutor` runs a `process` implementation as a subprocess:

```text
source ──► temporary script
command + [script path]
        │
        ▼
asyncio.create_subprocess_exec
        │
stdin   ◄── inputs as one JSON object
stdout  ──► one JSON object (the output)
stderr  ──► quoted on failure
```

The script path is appended after the command's own arguments, so
`["python3", "-u"]` runs `python3 -u <script>`. The temporary script is deleted
once the process exits.

The process runs in Azathoth's working directory, so a tool can itself run
`azathoth workflow invoke`. This is how child workflows are composed: as
separate processes, not as a dedicated step type.

## Process Environment

A process does not inherit Azathoth's environment (ADR 0099). It receives:

- the platform's base variables, when Azathoth has them;
- the variables its implementation grants itself;
- `AZATHOTH_TOOL_TIMEOUT_SECONDS`, when the implementation declares a timeout;
- `TRACEPARENT` and `TRACESTATE`, when its step is traced (ADR 0100);
- `AZATHOTH_LINEAGE`, when it runs in a workflow step (ADR 0104).

Nothing else reaches it, so a secret such as a provider key, a database path
or a cloud credential never reaches a tool that did not ask for it.

| Platform | Base variables |
| --- | --- |
| macOS, Linux | `PATH`, `HOME`, `USER`, `LOGNAME`, `SHELL`, `LANG`, `LC_*`, `TZ`, `TMPDIR`, `TERM` |
| Windows | `PATH`, `PATHEXT`, `SYSTEMROOT`, `SYSTEMDRIVE`, `WINDIR`, `COMSPEC`, `TEMP`, `TMP`, `USERPROFILE`, `HOMEDRIVE`, `HOMEPATH`, `APPDATA`, `LOCALAPPDATA`, `PROGRAMDATA`, `NUMBER_OF_PROCESSORS`, `PROCESSOR_ARCHITECTURE`, `OS` |

On Windows, names match in any case.

An implementation grants itself more by name, or by a prefix ending in `*`:

```json
{
  "runtime": "process",
  "command": ["python3"],
  "environment": ["GITHUB_TOKEN", "AWS_*"]
}
```

- A grant is a variable name, `[A-Za-z_][A-Za-z0-9_]*`, optionally followed
  by `*` to grant every variable with that prefix. A bare `*` is refused.
- Grants are unique, and only process implementations take them.
- A granted variable Azathoth does not have stays absent.
- Grants are part of the implementation's content and digest, and
  `tool implementation-show` names them. An implementation without grants
  serializes without `environment`.

`process_tool_environment(implementation)` returns exactly the environment an
implementation runs with, including the variables the engine manages:

```python
from azathoth.tools import process_tool_environment

environment = process_tool_environment(implementation)
```

When the implementation declares `timeout_seconds`, the process also sees it
(ADR 0093):

```text
AZATHOTH_TOOL_TIMEOUT_SECONDS=<timeout_seconds>
```

A tool that runs for a long time, such as a loop over child workflows, reads
it to stop cleanly before it is killed. The variable is managed by the
engine: it cannot be granted, and a process without a declared timeout never
sees it, even when Azathoth itself runs inside a tool that has one.

When tracing is on (ADR 0100), a process run by a traced step also sees that
step's W3C trace context:

```text
TRACEPARENT=00-<trace ID>-<step span ID>-01
TRACESTATE=<vendor state>
```

`TRACESTATE` appears only when the trace has one. Both are managed by the
engine, like the timeout: they cannot be granted, and a copy in Azathoth's
own environment never reaches a tool, so a process outside a traced step
sees neither. A child `azathoth` that sees them continues the trace under the
step that started it. `process_tool_environment` takes the trace context of
the active telemetry's current span, or the one passed as `trace_context`.

A process run by a workflow step also sees that step's lineage (ADR 0104):
the step attempt, its run's depth and its root run, as compact JSON:

```text
AZATHOTH_LINEAGE={"step":{"workflow_id":"<ID>","run_id":"<ID>","step_id":"<ID>","attempt":1},"depth":0,"root":{"workflow_id":"<ID>","run_id":"<ID>"}}
```

A child `azathoth` that sees it records where it was started from, one level
deeper, and the engine refuses a child nested too deeply. Like the other
managed variables it cannot be granted:

```text
AZATHOTH_LINEAGE is set by the engine from the running step and cannot be granted.
```

and a copy in Azathoth's own environment, which is how a child `azathoth`
receives its parent's, never reaches a tool: each step hands on its own.
`process_tool_environment` takes the running step's lineage, or the one passed
as `lineage`.

| Managed variable | Set when |
| --- | --- |
| `AZATHOTH_TOOL_TIMEOUT_SECONDS` | The implementation declares `timeout_seconds` |
| `TRACEPARENT` | The process runs in a traced step |
| `TRACESTATE` | The process runs in a traced step whose trace has state |
| `AZATHOTH_LINEAGE` | The process runs in a workflow step |

`MANAGED_ENVIRONMENT_VARIABLES` names all four.

A tool that runs `azathoth` itself grants what that invocation needs, as the
standard composition tools do:

```json
"environment": [
  "AZATHOTH_DATABASE",
  "OPENROUTER_API_KEY",
  "AZATHOTH_OTEL",
  "OTEL_*",
  "AZATHOTH_BEDROCK",
  "AZATHOTH_BEDROCK_PRICING",
  "AWS_*"
]
```

`AZATHOTH_OTEL` and `OTEL_*` let the child export its part of the trace.
`AZATHOTH_BEDROCK`, `AZATHOTH_BEDROCK_PRICING` and `AWS_*` let it run Bedrock
models with its parent's region, prices and AWS credentials (ADR 0103). A
tool that never runs `azathoth` needs none of them.

Python implementations run in Azathoth's own process and see its whole
environment. They are trusted; a tool that is not belongs in a process
implementation.

Failures are explicit `ToolExecutionError`s:

```text
Tool implementation <ID> command 'x' was not found.
Tool implementation <ID> command 'x' could not be started.
Tool implementation <ID> timed out after <T> seconds.
Tool implementation <ID> exited with status <N>: <last 500 characters of stderr>
Tool implementation <ID> exited with status <N>.
Tool implementation <ID> produced invalid output.
```

A process that times out, or whose step is cancelled, is killed, so a tool
never outlives its step.

Like Python tools, process tools are trusted. The executor does not sandbox
the command: it runs with the operator's permissions.

## Content Inputs

A process implementation may name some of its inputs content inputs
(ADR 0114):

```json
"content_inputs": ["document"]
```

Each must be bound to a content handle (ADR 0112), naming content the run
received: content a `workflow.input.resolved` event records in the initial
context of the run, or of a run above it in its lineage. The engine reads the
bytes from the content store, checks them against their digest, and writes
them to a file of their own, `document.pdf` here, in a temporary folder. The
tool is given the file in place of the handle:

```json
{"document": {"path": "/tmp/azathoth-content-.../document.pdf", "digest": "<SHA-256>", "media_type": "application/pdf", "size_bytes": 482113}}
```

The folder is removed once the tool is done, however it ends. A tool never
reads the content store itself, so it needs no database path or cloud
credential to read a document.

A handle that names content the run never received is refused before the
tool runs, so knowing a digest is not enough to read the content it names:

```text
Content input 'document' of tool segment_pdf names content <SHA-256>, which this run never received.
```

Only a step's own initial context and its ancestors' count: an event a step
adds while the run is under way claims nothing. A runner given no content
access, as a benchmark's is, refuses a tool that takes content inputs. Only
process implementations take them, and an implementation without them
serializes as it always has.

## Extraction Outputs

An implementation with content inputs may name the output holding what it
extracted from them (ADR 0114):

```json
"extraction_output": "extraction"
```

The output must be a segmented text (ADR 0113) of one of the tool's content
inputs, under the media type it was given and naming the tool itself. The
engine keeps it in the content store, records it as an `extraction`
resource of the step beside the tool's own, and replaces it with an
extraction handle naming it:

```json
{"extraction": {"tool": "segment_pdf", "version": "1", "digest": "<SHA-256 of the extraction>", "source_digest": "<SHA-256 of the PDF>", "media_type": "application/pdf"}}
```

An extraction of content the tool was not given is refused, and nothing is
kept:

```text
Tool segment_pdf returned an extraction of content <SHA-256>, which it was not given.
```

An implementation without an extraction output serializes as it always has.

### Extraction Sources

A process implementation may instead, or as well, name one of its inputs its
extraction source (ADR 0168), so a tool can divide into segments a value a
step gave it, such as what an MCP tool answered, and a cited step can cite
it:

```json
"extraction_source": "source",
"extraction_output": "extraction"
```

The engine works out what the source is from the value it handed the tool:
a string is its UTF-8 bytes, extracted as `application/json` or any `text/*`
type, and any other value is its canonical JSON, keys sorted, with no
insignificant whitespace and nothing escaped, extracted as
`application/json`. The extraction's `source_digest` must be the digest of
those bytes. The engine keeps the bytes and the extraction, records the
extraction with the input it was of, `"source_input": "source"`, and
replaces it with its handle:

```json
{"extraction": {"tool": "segment_json", "version": "1.1.0", "digest": "<SHA-256 of the extraction>", "source_digest": "<SHA-256 of the value>", "media_type": "application/json"}}
```

A tool given no value under its extraction source, or run where there is no
content store to keep it in, is refused:

```text
Tool segment_json extracts from its 'source' input, but was given no such input.
```

```text
Tool segment_json extracts from its 'source' input, which this run cannot keep: it has no content store.
```

A source kept from a value was received by no run, so a citation of it
names its digest but no origin, and `invocation show --links` has no
document to link it to. An implementation without an extraction source
serializes as it always has.

# Entrypoint Validation

If implementation source cannot provide the configured callable entrypoint,
execution raises:

```text
ToolEntrypointError
```

This makes invalid implementation configuration explicit.

# Execution Failure

Tool execution failures derive from:

```text
ToolExecutionError
```

Execution exceptions from the implementation are translated into this tool
execution boundary.

The caller receives an explicit failure rather than an arbitrary implementation
exception leaking as architectural policy.

# Structured Outputs

`ToolExecutor` returns:

```text
dict[str, JsonValue]
```

`PythonToolExecutor` validates implementation output against that structured
JSON-compatible boundary.

If an implementation produces invalid output, execution fails with
`ToolExecutionError`.

This means tool execution does not inject arbitrary live Python objects into
workflow value propagation.

# Capability Schema Versus Runtime Output Validation

The V1 implementation contains two distinct concepts:

```text
ToolOutputSchema
    durable capability contract metadata

executor output type validation
    runtime JSON-compatible structural boundary
```

These should not be confused.

The frozen Python executor validates that returned output is a structured
JSON-compatible dictionary.

The tool package does not make the executor itself a general JSON Schema
validation engine for `ToolOutputSchema`.

# ToolStrategy

`ToolStrategy` adapts one resolved tool implementation to Azathoth's common
`Strategy` contract.

```text
ToolImplementation
        +
ToolExecutor
        │
        ▼
ToolStrategy
        │
        ▼
Strategy
```

It exposes:

```text
StrategyMetadata

resolved ToolImplementation

async run(Context) -> StrategyOutcome
```

This means workflow execution does not require an entirely separate generic
execution abstraction for tools.

Its outcome states its cost: `StrategyExecutionMetrics(estimated_cost_usd=0.0)`,
since a tool calls no model, so a run with tool steps can be scored (ADR
0117). A tool that starts child runs, such as `run_workflow`, `loop_workflow`
or `map_workflow`, costs what its children cost, which the workflow runner
adds from their journals.

# ToolStrategy Runtime Binding

A `ToolStrategy` contains:

```text
metadata
implementation
executor
```

The implementation identifies the durable executable artifact.

The executor provides process-local execution mechanics.

```text
durable implementation
        +
runtime executor
        │
        ▼
executable ToolStrategy
```

Like prompt-backed strategies, the resulting strategy is a runtime realization.

# Workflow-Bound Tool Inputs

`ToolStrategy` extracts structured inputs from the workflow step context.

It looks for context events of type:

```text
workflow.input.bound
```

produced by:

```text
workflow-runner
```

Each valid input event contains:

```text
name

value
```

Conceptually:

```text
workflow value binding
        │
        ▼
ContextEvent(
    event_type="workflow.input.bound",
    producer="workflow-runner",
)
        │
        ▼
ToolStrategy
        │
        ▼
dict[str, JsonValue]
        │
        ▼
ToolExecutor
```

This connects tool execution to the common immutable context architecture.

# Workflow Input Validation

`ToolStrategy` rejects malformed workflow-bound input events.

A bound input name must be a non-empty string.

A bound input must contain a value.

The same input name cannot be bound more than once.

Invalid bindings raise:

```text
ToolExecutionError
```

This prevents ambiguous or malformed workflow context from being silently
turned into tool arguments.

# ToolStrategy Outcome

After execution:

```text
ToolExecutor
    │
    ▼
dict[str, JsonValue]
    │
    ▼
StrategyOutcome.output
```

The tool strategy returns the structured tool output through the common
strategy abstraction.

It does not implement workflow output routing itself.

# Tool Requirements in Workflows

Workflow specifications can declare tool-backed steps through
`ToolStepSpecification`.

The durable relationship is:

```text
WorkflowStepSpecification
        │
        ▼
ToolStepSpecification
        │
        ▼
ToolRequirement
```

The workflow does not need to persist a live `ToolExecutor`.

Instead, candidate generation resolves the requirement using runtime tool
composition.

# Tool Candidate Generation

The V1 tool-backed workflow path is:

```text
ToolRequirement
      │
      ▼
ToolResolver
      │
      ▼
ToolDefinition
      │
      ▼
ToolImplementationResolver
      │
      ▼
ToolImplementation
      │
      ▼
ToolStrategy
      │
      ▼
WorkflowCandidateStep
```

This mirrors the model-backed architecture:

```text
durable requirement
      │
      ▼
runtime resolution
      │
      ▼
executable candidate
```

# Tools Do Not Own Workflow Orchestration

`ToolStrategy` executes one resolved implementation.

It does not own:

```text
dependency ordering

workflow input/output mapping

conditions

retries

failure policies

workflow completion

workflow persistence
```

Those remain responsibilities of `azathoth.workflows`.

The distinction is:

```text
tool execution
    ≠
workflow orchestration
```

# ToolRepository

`ToolRepository` is the persistence contract for durable tool artifacts.

It persists three artifact types:

```text
ToolDefinition

ToolImplementation

ToolTestCase
```

The repository exposes independent save, get, and ordered collection operations
for each, plus revisioned tool documents:

```text
save_document(document)                        appends the next revision
save_document_revision(document)               also says where it sits, and whether it is new
document_lineage(tool_id, version)             every revision's lineage, oldest first
latest_document_revision(tool_id, version)
document_revision(tool_id, version, number)
document_revisions(tool_id)                    every version, import order
```

It does not execute or resolve any of them.

# Tool Document Revisions

A `ToolDocument` bundles one exact definition version with its
implementations and test cases. Each `save_document` appends a
`ToolDocumentRevision` under that `<TOOL_ID>@<VERSION>`:

```text
ToolDocumentRevision
├── tool_id / tool_version
├── number            1, 2, 3 … per tool version
├── document
├── content_digest    sha256 of the document's canonical JSON
└── imported_at       None for versions saved before revisions existed
```

A save builds on the latest revision of its version, or, with `based_on`, on
the revision whose revision digest it names; one built on an earlier revision
forks (ADR 0122). It records who authored it with `author`. A document
identical to the revision it builds on appends nothing and changes no
artifact: `save_document_revision` returns that revision with `created`
false.

The definition, implementation, and test case collections hold the current
artifacts, defined by the latest revision of each version:

- the new revision's definition, implementations, and test cases are added,
  or replaced in place
- implementations and test cases the previous revision held and the new one
  drops are removed
- a test case still held by the latest revision of another version of the
  same tool stays current

A document whose implementation ID belongs to another tool or another version,
or whose test case ID belongs to another tool, is rejected and changes
nothing. Versions saved artifact by artifact before revisions are first
recorded as revision 1 of their own, holding the version's implementations
and every test case of the tool.

`ToolStrategy` records the content digest of the implementation it ran as the
`implementation_digest` attribute of its resource binding. Implementation IDs
survive revisions while their source may change, so the digest pins the exact
code a run executed.

# Repository Semantics

Current repository implementations include:

```text
InMemoryToolRepository

SQLiteToolRepository
```

Both persist durable domain artifacts.

Repository responsibility ends at storage and reconstruction.

```text
ToolRepository
    stores artifacts

ToolResolver
    resolves capability

ToolImplementationResolver
    resolves implementation

ToolExecutor
    executes implementation

ToolVerifier
    verifies implementation
```

These responsibilities are deliberately separate.

# Durable Artifacts Are Append-Oriented

The single-artifact savers reject replacement of an already stored artifact
identity.

Changes to a tool are represented as new document revisions rather than
silent overwrites: history keeps every revision, and the current artifacts
follow the latest one.

# ToolCatalogLoader

`ToolCatalogLoader` reconstructs immutable runtime-facing tool artifacts from a
repository.

It can load:

```text
ToolCatalog

ToolImplementationCatalog

ToolTestCase tuple
```

Conceptually:

```text
ToolRepository
      │
      ▼
ToolCatalogLoader
      │
      ├── ToolCatalog
      ├── ToolImplementationCatalog
      └── ToolTestCase(s)
```

The loader reconstructs data.

It does not resolve capabilities, choose implementations, or execute tools.

# Persistence Versus Runtime Composition

After reconstruction:

```text
ToolCatalog
      │
      ▼
ToolResolver

ToolImplementationCatalog
      │
      ▼
ToolImplementationResolver
```

These resolver instances are process-local runtime services.

The persistent catalogs themselves remain immutable data.

This maintains the broader Azathoth rule:

```text
persist durable artifacts

compose runtime behavior
```

# Runtime Composition

`AzathothRuntime` carries:

```text
ToolCatalog

ToolImplementationCatalog

ToolResolver

ToolImplementationResolver
```

The runtime constructs its resolvers from the supplied catalogs.

Conceptually:

```text
persisted/reconstructed ToolCatalog
             │
             ▼
        ToolResolver

persisted/reconstructed ToolImplementationCatalog
             │
             ▼
   ToolImplementationResolver
```

The runtime does not move resolution logic into persistence.

# ToolTestCase

`ToolTestCase` is an immutable durable verification case.

It contains:

```text
id

tool_id

name

description

inputs

expected_output
```

Both inputs and expected output use structured JSON-compatible values.

A test case expresses:

```text
Given these inputs

this tool capability is expected to produce this output
```

It is durable evidence intent, not an executor.

# Test Case Identity

A test case belongs to:

```text
tool_id
```

and has its own independent UUID identity.

The V1 test-case model does not contain an implementation ID.

That means test cases describe expected behavior for the tool capability and
can be applied when verifying a concrete implementation.

# ToolVerifier

`ToolVerifier` executes a `ToolImplementation` against durable
`ToolTestCase` objects using a supplied `ToolExecutor`.

```text
ToolImplementation
        +
ToolTestCase(s)
        +
ToolExecutor
        │
        ▼
ToolVerifier
        │
        ▼
ToolVerification
```

Verification therefore reuses the same execution abstraction rather than
implementing a separate tool runtime.

# ToolTestResult

Every verification case produces a `ToolTestResult`.

It contains:

```text
test_case_id

passed

expected_output

actual_output

duration_seconds
```

Pass/fail is determined by exact equality:

```text
actual_output == expected_output
```

The result therefore records both the judgment and the evidence used to make
it.

# ToolVerification

`ToolVerification` aggregates the results for one implementation.

It contains:

```text
implementation_id

results

verified_at
```

and derives:

```text
passed_count

failed_count

pass_rate

passed
```

An empty verification does not pass.

```text
results = ()
    │
    ▼
passed = False
pass_rate = 0.0
```

Verification therefore requires actual evidence.

# Verification Is Not Capability Resolution

Verification asks:

```text
Does this implementation satisfy these test cases?
```

Capability resolution asks:

```text
Which tool definitions satisfy this requirement?
```

These are different operations.

```text
resolution
    ≠
verification
```

Likewise, implementation resolution asks:

```text
Which implementation artifacts target this exact definition?
```

It does not assert those implementations are correct.

# Verification Is Not Optimization

`ToolVerification` produces objective implementation evidence.

It does not rank multiple implementations or automatically select a winner.

```text
verification
    ≠
optimization

pass rate
    ≠
deployment policy
```

Higher-level systems may use verification evidence when making decisions, but
the tool subsystem does not introduce that policy.

# Definition Is Not Availability

A durable `ToolDefinition` existing in the catalog means:

```text
this capability is configured
```

It does not guarantee:

```text
a compatible implementation exists
```

The distinction is:

```text
ToolCatalog
      │
      ▼
capability available for resolution

ToolImplementationCatalog
      │
      ▼
implementation artifacts available for resolution
```

Both layers must succeed before executable tool behavior can be composed.

# Implementation Metadata Is Not Runtime Support

Likewise, a `ToolImplementation` may declare:

```text
runtime="javascript"
```

while the current process only has a Python executor.

That implementation artifact can still exist durably.

Whether it can execute depends on the available `ToolExecutor`.

Therefore:

```text
implementation exists
    ≠
current executor supports it
```

# ToolStrategy Is Not Durable Capability

A `ToolStrategy` is a runtime adapter around:

```text
ToolImplementation
+
ToolExecutor
```

It should not be confused with the durable capability definition.

```text
ToolDefinition
    what the capability promises

ToolImplementation
    one durable realization

ToolStrategy
    runtime strategy adapter

ToolExecutor
    execution mechanics
```

All four serve different purposes.

# Tool Schema Is Not Source

Another important distinction is:

```text
ToolDefinition
    input/output contract

ToolImplementation
    executable source
```

The definition does not embed executable code.

The implementation does not redefine the durable capability contract.

That separation allows multiple implementation artifacts to target the same
stable definition.

# Tool Execution Is Not Provider Execution

Tools use their own `ToolExecutor` protocol.

They are not modeled as language models and do not depend on provider model
registries.

```text
ToolExecutor
    ≠
LanguageModel

ToolImplementation
    ≠
ModelMetadata
```

Both domains follow similar durable/runtime separation principles while
remaining distinct abstractions.

# Tool Architecture and Strategies

`ToolStrategy` satisfies Azathoth's common executable strategy contract.

This yields:

```text
ToolDefinition
      │
      ▼
ToolImplementation
      │
      ▼
ToolStrategy
      │
      ▼
Strategy
      │
      ▼
StrategyOutcome
```

Execution infrastructure can therefore treat a tool-backed workflow step
through the same broad executable boundary used elsewhere.

The tool package still retains tool-specific implementation and execution
semantics beneath that adapter.

# Tool Architecture and Workflows

Workflows own durable orchestration.

Tools own capability and implementation semantics.

```text
WorkflowSpecification
        │
        ▼
ToolStepSpecification
        │
        ▼
ToolRequirement
        │
        ▼
tool resolution
        │
        ▼
ToolStrategy
        │
        ▼
WorkflowCandidate
```

This allows a durable workflow to express:

```text
I require this tool capability
```

rather than:

```text
instantiate this process-local executor object
```

# Tool Architecture and Runtime

Runtime composition connects reconstructed durable tool state with resolution
services.

```text
ToolRepository
      │
      ▼
ToolCatalogLoader
      │
      ├── ToolCatalog
      │       │
      │       ▼
      │   ToolResolver
      │
      └── ToolImplementationCatalog
              │
              ▼
      ToolImplementationResolver
```

Those pieces become part of the runtime snapshot used by candidate generation.

# Tool Architecture and Persistence

Persistence contains:

```text
definitions

implementations

test cases
```

It does not contain:

```text
ToolResolver

ToolImplementationResolver

ToolExecutor

ToolVerifier execution state

ToolStrategy
```

Those are runtime/application services.

This preserves the boundary:

```text
durable data
    ≠
runtime behavior
```

# Tool Architecture and Optimization

The tools subsystem does not define a policy for selecting among multiple
capability definitions or implementations based on cost, latency, quality, or
other empirical evidence.

Resolution is deterministic matching.

Verification is deterministic evidence.

Optimization is a separate concern.

```text
matching
    ≠
ranking

verification
    ≠
selection

resolution
    ≠
optimization
```

# Complete V1 Tool Architecture

```text
                         DURABLE INTENT

                       ToolRequirement
                             │
                             ▼

                     CAPABILITY LAYER

                        ToolCatalog
                             │
                             ▼
                        ToolResolver
                             │
                             ▼
                       ToolDefinition
                  ┌──────────┴──────────┐
                  │                     │
                  ▼                     ▼
             input schema          output schema
                  │                     │
                  └──────────┬──────────┘
                             │
                             ▼

                    IMPLEMENTATION LAYER

               ToolImplementationCatalog
                             │
                             ▼
               ToolImplementationResolver
                             │
                             ▼
                    ToolImplementation
                  ┌──────────┼───────────┐
                  │          │           │
                  ▼          ▼           ▼
               runtime   entrypoint    source
                  │
                  └──────────┬───────────┘
                             │
                             ▼

                       EXECUTION LAYER

                       ToolExecutor
                             │
                             ▼
                      ToolStrategy
                             │
                             ▼
                         Strategy
                             │
                             ▼
                    StrategyOutcome


                       VERIFICATION LAYER

                    ToolTestCase(s)
                         +
                    ToolImplementation
                         +
                     ToolExecutor
                         │
                         ▼
                     ToolVerifier
                         │
                         ▼
                   ToolVerification
```

Persistence sits beside those runtime layers:

```text
ToolDefinition
ToolImplementation
ToolTestCase
       │
       ▼
ToolRepository
       │
       ▼
ToolCatalogLoader
       │
       ▼
immutable reconstructed catalogs
```

# V1 Tool Principles

The V1 tool architecture can be summarized as:

```text
capability
    ≠
implementation

tool version
    ≠
implementation version

requirement matching
    ≠
implementation resolution

implementation existence
    ≠
runtime support

resolution
    ≠
execution

execution
    ≠
verification

verification
    ≠
optimization

durable artifacts
    ≠
runtime services

tool strategy
    ≠
workflow orchestration
```

The central rule is:

```text
Persist the capability.

Persist its implementations.

Resolve explicitly.

Execute through a runtime boundary.

Verify with durable evidence.
```

That gives Azathoth a tool architecture where workflows can depend on stable
capabilities while executable implementations remain versioned, resolvable,
testable, and operationally separate.
