# ADR 0163: Declare What a Tool Does and What It May Be Given

- Status: Accepted
- Date: 2026-12-07

## Context

Sensitivity labels guard every path by which Azathoth sends a run's data
to a model (ADR 0123). They did not guard tools: a tool step received a
restricted run's data as it would any run's, and ADR 0123 left tool data
policies for later, once there was a way to say what a tool does with
data.

A tool may do more than return its output. `read_s3_object` reads a
bucket, `split_s3_object` writes to one, and azathoth-tools' `web_search`
sends a query to a search engine that charges for it. An operator could
learn this only by reading each tool's source, and could not say "nothing
here may spend" or "nothing here sends restricted data anywhere".

That matters more now. azathoth-tools holds tools other people write, to
be run here, and 1.8's agents run workflows without a person watching
each step.

## Decision

- **An implementation declares what it may do.** `side_effects` names
  what it may do beyond returning its output: `read` data beyond its
  inputs, `write` or `delete` data outside Azathoth, `send` data out of
  the instance, and `spend` money. An empty list declares that it does
  none of them. An implementation that declares nothing may do anything,
  so it counts as doing all five.
- **An implementation declares the data it may be given.** `data_labels`
  names the labels of the data it may be given, at least one. An
  implementation that declares none may be given public and internal
  data, never restricted.
- **Both are part of the implementation.** Each is kept in one order, each
  name once, so a declaration reads and digests the same however it was
  written. An implementation that declares neither serializes without
  them, so every implementation written before 1.8 keeps its digest.
- **Every standard tool declares both.** `split_s3_object` may read and
  write, `read_s3_object` may read, and every other standard tool does
  none of these. Each may be given data of every label. Their process
  implementations are new versions; their workflow implementations, new
  in 1.8, declare from their first. Recording a child's run is Azathoth's
  own work, not a side effect of the tool that starts it, so
  `run_workflow`, `loop_workflow` and `map_workflow` declare none. Their
  children's tool steps are guarded as any run's.
- **The operator may declare otherwise.** `azathoth tool policy
  <IMPLEMENTATION_ID> --data-labels <LABELS>`, or
  `tools.declare_data_labels`, declares the labels one implementation may
  be given on this instance, whatever its document says. The declaration
  is kept beside the implementation, never in it, with who declared it and
  when. It outranks the implementation's own while it stands, and
  `--clear` returns the implementation to its own.
- **The operator may refuse what tools do.** `azathoth tool refuse
  --side-effects <SIDE_EFFECTS>`, or `tools.refuse_side_effects`, refuses
  them for the whole instance, keeping who first refused each and when.
  `azathoth tool allow --side-effects <SIDE_EFFECTS>` allows them again.
  Both are policy declarations on a remote, audited as
  `tool_side_effects_refused` and `tool_side_effects_allowed`; a tool
  policy is audited as `tool_policy_declared`.
- **A tool is guarded where data is sent.** A tool step whose tool may do
  something the instance refuses runs nothing. One whose tool may not be
  given the run's label sends nothing. Either fails before any input file
  is written or any process starts, and says why and what would let it:

  ```text
  Step <STEP_ID> ran nothing. Tool <TOOL> (implementation <IMPLEMENTATION_ID>) may send, which this instance refuses: it declares it may send. Allow it with `azathoth tool allow --side-effects send`, or choose a tool that does not.
  Step <STEP_ID> sent nothing. Tool <TOOL> (implementation <IMPLEMENTATION_ID>) may not be given restricted data: it does not declare the labels it may be given, so it may be given only public and internal data. If it may, declare so with `azathoth tool policy <IMPLEMENTATION_ID> --data-labels public,internal,restricted`; otherwise choose a tool that may.
  ```

  A tool that does something the instance refuses is refused whatever data
  it is given, so that is checked first.
- **Resolution prefers an implementation that may run.** Of a tool's
  implementations, those that do nothing the instance refuses come first,
  then those that may be given the run's data, then, for a step that names
  no runtime, those that run children in process (ADR 0159).
- **Readiness and production say so too.** `runs.readiness` resolves a
  tool step as a run would and names the refusal as its problem. A
  production caller is told the refusal in place of `Production workflow
  execution failed.`, as for a model that may not receive the run's data.
- **The operator's word is in schema version 11.** Tool policies are kept
  in `tool_data_label_policies` and refusals in
  `tool_refused_side_effects`.

This amends ADR 0123, under which tools were not guarded.

## Consequences

- An operator can see what each tool says it does, with `tool
  implementation-show`, and refuse what the instance must not do. A
  workflow that would do it fails before it starts doing anything, rather
  than part way through.
- Restricted data reaches a tool only when the tool's author, or the
  operator, declares that it may.
- A tool of your own that declares nothing, run on restricted data, now
  fails where it ran. Declare its `data_labels` in its document, or declare
  them here with `azathoth tool policy`.
- Refusing any side effect refuses every tool that declares nothing, since
  it may do anything. Declare what your tools do before refusing.
- A declaration is the author's or the operator's word, not something
  Azathoth checks. A tool written to do more than it declares can still do
  it; the guard keeps an operator from sending data, or doing work,
  somewhere by mistake, as labels always have.
- Refusals and tool policies are kept per instance. A remote keeps its
  own, and a push carries neither.

## Alternatives Considered

### Guess what a tool does from its source or its grants

A process tool granted `AWS_*` probably reads or writes S3. But a guess is
wrong as often as a tool is unusual, and an MCP tool's source is not here
to read. The author knows what the tool does.

### Let undeclared tools be given restricted data, as before

No workflow that runs today would fail. But restricted data would go
wherever any tool written before 1.8 sends it, without anyone having said
it may. A declaration is one line.

### Refuse side effects per workflow or per step

Finer, but the people who decide what an instance may do are its
operators, not each workflow's author. A finer refusal can be added beside
this one when one is needed.

### Keep the operator's declaration in the implementation

One place to look. But the implementation is the author's, its digest is
its identity, and an instance's policy is not part of it. A remote's
operator would then rewrite tools to set policy.
