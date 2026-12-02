# Replaying Model Calls

A step that asks a model the same small question again and again, such as
a yes or no, a label or a number, pays for each answer and waits for it,
though earlier runs already hold answers it could give. A step may say
that it replays: it keeps some of its model's recorded answers, and gives
one of them again instead of asking, some of the time (ADR 0153).

Nothing is cached apart from the runs. An answer is read from the evidence
of the run that holds it, and an index says where each one is.

Each command is shown for the macOS Terminal and for Windows PowerShell.
Start with Azathoth installed and its venv active.

## 1. Let a Step Replay

A prompt step or a decision step says how it replays with `replay`:

```json
{
  "id": "6a1d1f0e-2c51-4b7e-9d0f-3a8e5c2b7d41",
  "specification": {"...": "..."},
  "replay": {"slots": 9, "scope": "model"}
}
```

`slots` is how many recorded answers the step keeps, from 0 to 999. With n
of them kept, at most `slots`, it gives one at random with probability
n/(slots+1), and otherwise asks its model, whose answer is then recorded
too. With 9 slots it replays at most 90% of the time, so it always asks
fresh at least 10% of the time and notices when its model changes. With 0
it never replays.

`scope` is `model`, the default, or `step`. A model's answer does not
depend on the workflow asking it, so in scope `model` every step that asks
the same model the same thing shares its answers. In scope `step`, a step
is given only answers its own definition recorded, so it starts afresh
when it is changed. Changing its slots does not start it afresh.

A tool step never replays: a tool may send, write or delete. A step that
does not replay serializes as steps always did, so no workflow's digest
changes.

## 2. What Counts as the Same Question

A call is known by its key: the model that answers, at its effort; what it
was asked, the prompt filled with the run's inputs, or a decision's
questions; and how its answer is read. Content is keyed by its digest. A
step whose prompt changes, or whose model or effort does, asks afresh.

## 3. Whose Answers a Run Is Given

| Run | Given | Records its own as |
| --- | --- | --- |
| Production | Production's answers only | production |
| Configured (`workflow run`, `runs.run`) | Production's and configured | configured |
| Benchmark or experiment | None | Nothing |

What production does never depends on a workflow someone configured and
tried. Benchmarks and experiments always ask, so they measure the model.

A run is never given an answer more sensitive than it is: a public run is
given only public answers, an internal run public and internal ones.

A run records its answers only when it succeeds. An answer it was given
again is not recorded again, so one answer never fills more than one slot.

## 4. Re-running While You Edit

`workflow run --replay` says how a configured run replays:

| Mode | Each step that asks a model |
| --- | --- |
| `slots` | Replays as its own `replay` says. The default. |
| `latest` | Is given the latest answer found, whatever its slots, and asks only when none is found |
| `off` | Asks its model, and records the answer |

Editing a workflow's last step, re-run it with `latest`, and only that step
asks its model:

```bash
azathoth workflow run 9d1f5a3e-7b2c-4e8d-a1f0-6c3b2e9d7a15 --input '"the old ones wait"' --replay latest
```

```powershell
azathoth workflow run 9d1f5a3e-7b2c-4e8d-a1f0-6c3b2e9d7a15 --input '"the old ones wait"' --replay latest
```

In the library, `instance.runs.run(workflow_id, replay=api.ReplayMode.LATEST)`
does the same. `workflow invoke` takes no `--replay`: production replays
only as its steps say.

## 5. Taking an Answer Back

A run judged bad is evicted: none of its answers is given again, even if it
is later judged good.

```bash
azathoth run feedback 2b7e0c4d-9a1f-4e3b-8d6c-5f0a2e7b9c13 --bad --reason "The label was wrong."
```

```powershell
azathoth run feedback 2b7e0c4d-9a1f-4e3b-8d6c-5f0a2e7b9c13 --bad --reason "The label was wrong."
```

A run that failed records nothing, and an answer whose run is no longer
kept is not given: the step asks its model instead.

## Resuming Keeps the Mode

A run records the replay mode it was told as it starts. An interrupted run
resumed with `azathoth run resume` replays in that mode, so one started
with `--replay latest` resumes giving the latest answers, and one started
with `--replay off` resumes asking ([ADR 0155](adrs/0155-matching-variants-summing-replay-and-resuming-its-mode.md)).

## 6. What Replay Did

`workflow replays` reads a workflow's configured and production runs and
says, for each step that asked a model, how its answers came:

```bash
azathoth workflow replays 9d1f5a3e-7b2c-4e8d-a1f0-6c3b2e9d7a15
```

```powershell
azathoth workflow replays 9d1f5a3e-7b2c-4e8d-a1f0-6c3b2e9d7a15
```

```text
Workflow: 9d1f5a3e-7b2c-4e8d-a1f0-6c3b2e9d7a15
Runs: 12 configured, 40 production
Spent: $0.004200
Saved: $0.018900

Step 6a1d1f0e-2c51-4b7e-9d0f-3a8e5c2b7d41
  Replay: 9 slots, scope model
  Asked: 14
  Replayed: 38 (73%)
  Spent: $0.004200
  Saved: $0.018900 (2 unpriced)
  Stability: 11 of 12 agree (92%)
```

`Saved` is what the replayed answers cost when they were asked. An answer
of unknown cost, or one whose run is no longer kept, saved an amount nobody
knows, so it is counted apart, never as free.

`Stability` says how often the model gave the same answer to the same
question: of the asked answers to a question asked more than once, how
many agree with its most common answer. A step whose model nearly always
agrees is safe to replay with many slots. One that rarely does may be one
whose answers are meant to vary, such as a character choosing among a few
lines: keep its slots few, so it still varies.

The report compares answers by their digest and never shows one. In the
library it is `instance.runs.replays(workflow_id)`, a `read_runs` call.

## Across Every Workflow

`workflow replays` without a workflow says what replay did in each
workflow that has a configured or production run, after the instance's
totals:

```bash
azathoth workflow replays
```

```powershell
azathoth workflow replays
```

```text
Workflows: 1
Spent: $0.004200
Saved: $0.018900

Workflow 9d1f5a3e-7b2c-4e8d-a1f0-6c3b2e9d7a15 (label tickets)
  Runs: 12 configured, 40 production
  Steps that asked a model: 1
  Asked: 14
  Replayed: 38 (73%)
  Spent: $0.004200
  Saved: $0.018900 (2 unpriced)
```

Every kept run is read once. In the library it is
`instance.runs.replay_summary()`, a `read_runs` call
([ADR 0155](adrs/0155-matching-variants-summing-replay-and-resuming-its-mode.md)).

## What a Run Says

A replayed step's metrics name the run and step its answer came from as
`replayed_from`, and keep the model and the key. It cost nothing and took
no tokens, since nothing was asked. Spend counts it as free.
