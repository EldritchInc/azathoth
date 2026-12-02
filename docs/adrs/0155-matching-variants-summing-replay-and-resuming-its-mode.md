# ADR 0155: Matching Variants, Summing Replay and Resuming Its Mode

- Status: Accepted
- Date: 2026-12-02

## Context

Building the editor on 1.7 (its ADR 0021) found three gaps in what 1.7's
first pre-release gives a client.

A step whose needs ask for efforts runs on each matching model's variants
at the efforts asked that it takes (ADR 0152). Candidate generation finds
them with `ModelQuery.variants`, but `models.matching` returned the models
themselves, so a client asking what a step would run on was answered with
models it would not run on as they are, and had to work the variants out
for itself.

`runs.replays` reports one workflow (ADR 0153). A client saying what
replay did across an instance asked it once for each workflow, and each
call read that workflow's runs again.

A configured run may be told to replay as its steps say, to give the
latest answers, or to ask every model. The journal of a run recorded what
it executes and the context it starts from, not its replay mode, so a run
started with `latest`, interrupted and resumed, resumed as its steps say.

## Decision

- **Matching names the variants a step would run on.** `models.matching`
  finds models as candidate generation does, by
  `query.variants(catalog.find(query))`. With `efforts` in its
  requirements, it returns each matching model's variants at the efforts
  asked that it takes, in effort order, and no model that takes none of
  them; with none, the models themselves, as before.
- **A variant's summary names its effort.** `ModelSummary.effort` is the
  effort a variant asks its model for, or None for a model. A variant's
  identifier is `<provider>/<model>@<effort>`; its other fields are its
  model's, and its `command` shows its model, since `models.get` names
  models. It is authorized, and may receive restricted input, as its
  model's portfolio entry says.
- **`runs.replay_summary` sums replay across an instance.** It reads every
  kept run once, builds each workflow's report as `runs.replays` does, and
  sums it as a `WorkflowReplaySummary`: its configured and production
  runs, the steps that asked a model, the answers asked and replayed, and
  what they spent and saved, unpriced ones counted apart. A workflow with
  no configured or production run is left out. Workflows follow the order
  their configuration was first imported, then those no longer configured,
  named from their latest run. The `ReplaySummary` totals what they spent
  and saved.
- **It is a `read_runs` call,** as `runs.replays` is, and a remote serves
  it. `azathoth workflow replays` without a workflow prints it.
- **A run's journal records its replay mode.** `run.started` names the
  mode the run was told, `replay_mode`, and a run with no replay journals
  `slots`. `runs.resume` replays in the mode the run started in.
- **A journal without one reads as `slots`,** how every run replayed
  before the mode was journaled, so journals written by 1.7.0b1 resume as
  they would have.

## Consequences

- What a client is told a step would run on is exactly what candidate
  generation tries; the two cannot drift apart.
- A model summary gains `effort`, None for every model `models.list` and
  `models.get` return.
- The editor's setup page asks one call, not one for each workflow, and
  the runs are read once.
- A run started to re-run a workflow cheaply while a later step is edited
  stays cheap when it is resumed.
- `run.started` gains a field. A journal is read by the same release that
  writes it, and an older one reads as before.

## Alternatives Considered

### Leaving variants to the client

The editor worked them out from each model's efforts. Every client would
repeat it, and could get it wrong as Azathoth's rule changes; candidate
generation already has the answer.

### A separate call for matching variants

Requirements that ask for efforts have one answer: the variants. A second
call would leave `models.matching` answering a question no run asks.

### Summing in the client

It needs a call for each workflow, each reading that workflow's runs, and
a list of workflows first, which leaves out workflows no longer
configured.

### Resuming in `slots` always

A resumed run would behave as one never told how to replay. A person who
asked for `latest` would pay for every step again, and one who asked for
`off` to measure the models would be given recorded answers.
