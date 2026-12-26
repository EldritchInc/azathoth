# ADR 0153: Replaying Model Calls

- Status: Accepted; amended by ADR 0172, ADR 0177
- Date: 2026-12-02

## Context

A model gives the same prompt the same answer, or nearly, for small
things: a number, yes or no, a label. A step that asks one of those again
and again pays for each answer and waits for it, and stops when its
provider does, though its runs already hold answers it could give.

Azathoth keeps every run's evidence: what each step was asked, which model
answered, and what it said. A cache apart from that evidence would be a
second record of the same answers, to be kept in step with the first,
purged with it and labelled as it is.

Some answers should vary. A step that always gave one recorded answer
would never notice its model change, and an answer worth varying, as a
game's character picks one of a few lines each time, would never vary.

## Decision

- **A step replays from its own evidence, not from a cache.** A step that
  asks a model may say how it replays its model's recorded answers, as
  `replay`. Its answers are found in the evidence of runs that asked the
  same thing.
- **A step keeps slots, and always runs fresh some of the time.** `slots`
  is how many recorded answers it keeps, from 0 to 999. With n of them
  kept, at most `slots`, it replays one at random with probability
  n/(slots+1), and otherwise asks its model, whose answer is then recorded
  too. With 9 slots, it replays at most 90% of the time, and always runs
  fresh at least 10%; with 0, it never replays.
- **A call is known by its key.** The key is the digest of the model that
  answers, at its effort (ADR 0152); what it was asked, a prompt filled
  with its inputs, or a decision's questions, content named by its digest;
  and how its answer is read, its output format. A key names its version,
  so a key made otherwise never matches it.
- **A step's metrics name its answer's key.** A prompt or decision step
  bound to a model records the key of what it asked as `replay_key` in
  its metrics, so a run's evidence says which answers it holds. A step
  with no model bound records none, and metrics without a key serialize
  as they always did.
- **An index points at the evidence.** Each answer a run recorded is
  indexed by its key: the run and step that hold it, the digest of that
  step's definition, whether a production run or a configured one gave
  it, the run's label, and when. The index holds digests and identifiers,
  never an answer; the answer stays in the run. A run and step are
  indexed once. The index is two tables, `replay_answers` and
  `replay_evicted_runs`, which schema version 10 adds.
- **Answers are found latest first, as sensitive as the run asking.** A
  lookup by key returns at most the answers asked for, the latest first,
  from the sources asked for, and only those labelled no higher than the
  run that asks.
- **An evicted run is never replayed.** Evicting a run marks it, so none
  of its answers, kept or recorded later, is found again. Evicting it
  twice evicts nothing more.
- **Scope `model` shares answers; scope `step` keeps them.** A model's
  answer does not depend on the workflow asking it, so scope `model`, the
  default, lets every step that asks a model the same thing share its
  answers. Scope `step` finds only answers recorded with the digest of
  the step's definition, all of it but how it replays, so the step keeps
  answers of its own until it is changed, and changing its slots does not
  start it afresh. The key itself never holds the step, so one answer
  serves either scope.
- **The runner replays, before the step asks.** A step names the key of
  what it would ask before asking it. A runner that replays looks the key
  up on the step's first attempt, draws, and either gives the step the
  chosen answer, read from the evidence of the run that holds it, or lets
  it ask its model. A retry always asks, so an answer that no longer fits
  the step is not given twice. A resumed run reuses the attempts its
  journal recorded, so it replays as it did before it stopped.
- **A replayed answer says so.** Its metrics name the run and step it came
  from as `replayed_from`, keep the model and key, and cost nothing and
  take no tokens, since nothing was asked.
- **Production is given only production's answers.** A production run is
  given only answers production runs recorded, so what production does
  never depends on a workflow someone configured and tried. A configured
  run is given either. Each records its answers as its own kind.
  Benchmarks, experiments and optimization neither give answers nor
  record them, so what they measure is always the model.
- **Only a run that succeeded records, and only what it was asked.** A run
  records its answers when it succeeds; one that fails records none,
  since an answer it was given may be why. An answer it was given again
  is not recorded again, so one answer never fills more than one slot.
- **A configured run may be told how to replay.** `workflow run --replay`
  and `runs.run(replay=...)` take a `ReplayMode`. `slots`, the default,
  replays as each step says. `latest` gives every step that asks a model
  the latest answer found under its key, whatever its slots, even none, in
  its own scope and within its run's label, and asks only when none is
  found. `off` asks every model, and still records what each answers, so
  it refreshes the slots. A production run is never told: it replays only
  as its steps say, and a production replay told `latest` is refused.
- **A report says what replay did.** `workflow replays <WORKFLOW_ID>` and
  `runs.replays`, a `read_runs` call, read a workflow's configured and
  production runs. For each step that asked a model they count the answers
  asked and replayed, what the asked cost and the replayed saved, and how
  often the model agreed with itself: of the asked answers to a key asked
  more than once, how many are that key's most common answer. An answer
  of unknown cost, or a replay whose source is gone, is counted apart,
  never as free. Answers are compared by digest of their JSON, so the
  report holds no answer and shows nothing of a restricted run.
- **A run judged bad is evicted.** Judging a run bad evicts it, and judging
  it good later does not bring it back.
- **An answer whose evidence is gone is not given.** When the run that
  holds an answer is no longer kept, or its step no longer holds an answer
  under the key, the step asks its model. A run whose answers cannot be
  indexed returns as it ran: its evidence matters more than the index.
- **Only a step that asks a model replays.** A prompt step or a decision
  step may; a tool step may not, since a tool may send, write or delete.
- **A step that does not replay serializes as steps always did,** so no
  workflow's digest changes.

## Consequences

- A step can be told to replay without anything else about it changing.
- A step that replays asks its model less often, and a run of it may cost
  less and finish sooner. Its answers come from fewer calls, so they vary
  less; more slots keep more of them, and a step that must vary keeps few.
- A label never leaks through replay: a run is given only answers its own
  label could have been given.
- The database schema moves to version 10. An SQLite file gains the two
  tables when they are first used; a PostgreSQL database gains them with
  `azathoth init`.
- Two workflows asking one model the same question share its answers, and
  a step whose prompt changes, or whose model or effort does, asks afresh.

## Alternatives Considered

### A cache of answers

A store of answers by key would answer faster than a search of evidence,
but would be a second record to keep, label and purge as the first is. An
index of the evidence, by key, answers as fast.

### Always replaying the latest answer

One answer per key, always given, never varies and never runs fresh, so it
never notices its model change. It suits a person re-running a workflow
while editing a later step, not a workflow in production, so it is a mode
a configured run is told, `latest`, and never a step's setting.

### Workflow revision in every key

A model's answer does not depend on the workflow asking it. Keying by the
workflow's revision would start every step afresh at every revision,
though nothing it asks had changed; scope `step` does that for a step
whose own definition changed.
