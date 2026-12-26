# ADR 0177: Replay Tool Steps

- Status: Accepted
- Date: 2026-12-26

## Context

ADR 0153 lets a step that asks a model replay its model's recorded answers
from the evidence of earlier runs. It left tool steps out: "a tool step
may not, since a tool may send, write or delete." A tool that only reads,
such as a recall of the wiki, still costs time each time it runs, and the
wiki's recall may embed what it was asked; core 7 left recall replay for
this decision.

ADR 0163 since gave a tool implementation a way to say what it does,
declared side effects from read, write, delete, send and spend, so whether
a tool only reads is now something its author can say. A tool that reads
what the instance keeps, the wiki above all, answers differently as what
it reads changes, and for whoever reads: an answer recorded for one caller
must never reach another whose grants differ.

## Decision

- **An implementation says it is replayable.** `ToolImplementation`
  gains `replayable`. Only an implementation that declares its side
  effects, and they are `read` at most, may say so, and none given content
  inputs or keeping an extraction, since a replayed output names nothing
  kept. Anything else is refused when it is imported. One that does not
  say so serializes without it, so no implementation's digest changes.
  `tool implementation-show` says `Replayable: yes`.
- **The standard wiki reads are replayable.** `wiki_read`, `wiki_page` and
  `wiki_recall` are replayable from their implementations' version 1.1.0;
  their tools stay at 1.0.0.
- **A tool call is known by its key.** `tool_replay_key` is the digest of
  the implementation's content digest, the inputs the step binds, and what
  the tool reads at, versioned and marked a tool's, so it never matches a
  model's key. An executor whose tools read what the instance keeps says
  what they read at, `replay_reads`. The wiki's says the wiki revision,
  the reader the step's run reads as, its caller and, for a tree not
  started for production, the tree whose own memory it reads too. So a
  changed wiki asks again, a revoked grant changes the reader, and an
  output is never given for another caller's, reader's or tree's.
- **A tool's strategy names its key.** `ToolStrategy.replay_key` names the
  key of a replayable implementation and none otherwise, and its output's
  metrics name it as `replay_key`, so the run's evidence holds it and a
  run that succeeds records it, as a step asking a model does. The runner
  names a step's key inside the running step, so a tool reading the
  instance's memory names what it would read at.
- **A tool step replays as a model step does.** A tool step may name
  `replay`. On its first attempt a runner that replays gives it one of the
  outputs found under its key with probability n/(slots+1), read from the
  evidence of the run that holds it, and otherwise runs the tool. Scopes
  `model` and `step` keep their meaning, `model` sharing outputs among
  every step running the same implementation given the same inputs.
  Production, labels, retries, eviction, a resumed run's journal, and
  `latest` and `off` work as ADR 0153 says; `latest` gives a replayable
  tool step the latest output whether or not it names `replay`. This
  amends ADR 0153: a tool step may replay, when its tool is replayable.
- **A step that cannot replay is refused when its candidate is made.** A
  step naming `replay` whose tool resolves to an implementation that is
  not replayable is a `WorkflowGenerationError`, naming the step, the
  implementation and the tool, before anything runs.
- **The report counts tool steps.** A `ReplayedStep` says its `kind`,
  `model` or `tool`, and every step its `saved_seconds`, the time its
  replayed answers' sources took. A tool costs nothing, so the time is
  what replaying it saved. `WorkflowReplaySummary` counts `tool_steps`
  apart from the `steps` that asked a model, and the report and summaries
  total the time saved. `workflow replays` shows a tool step as one.

## Consequences

- A workflow that recalls the same thing again and again from an
  unchanged wiki reads it once, and its steps run sooner; a wiki that
  changed is read again.
- No recorded output crosses callers, grants or trial trees, so replay
  leaks nothing a run could not have read itself.
- A tool's author's word decides whether it is replayable, as it decides
  what the tool does (ADR 0163). A tool that reads something outside the
  instance, such as a web page, may be marked replayable, and its outputs
  are then replayed while the page changes, until its slots roll.
- The standard wiki reads' implementations move to 1.1.0; an instance
  that installed 1.0.0 keeps running it until the standard tools are
  installed again.
- Model steps' keys and reports are as they were, but for the time each
  replayed answer saved, which every report now says.

## Alternatives Considered

### Replay any tool that declares no write, delete, send or spend

No opt-in. But a tool that reads something changing all the time, a clock
or a queue, would replay without its author ever saying its output may be
given twice. A tool replays only when its author says it may.

### Key the wiki's tools by the caller alone

A key without the wiki revision would replay a recall across wiki changes,
until its slots roll, so a step would read what the wiki no longer says.
A recall of an unchanged wiki is what is worth replaying.

### A scope of its own for tools

A `tool` scope would name what `model` scope already means for a tool:
every step running the same thing given the same inputs. Two names for one
meaning would be one too many.

### Make `context_get` replayable

Reading the context is cheap, and the context changes with every write.
Keyed by the slice's revision, it would rarely replay, and would save
nothing worth a key.
