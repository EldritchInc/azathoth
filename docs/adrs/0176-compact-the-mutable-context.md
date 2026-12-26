# ADR 0176: Compact the Mutable Context

- Status: Accepted
- Date: 2026-12-26

## Context

ADR 0172 keeps every write to the mutable context, so a run can say what
it read at a revision, and left one decision open: "Compacting a long
history into the values that matter, with the current context in hand, is
a follow-up decision; nothing is removed until it is made." Since ADR 0175
an agent keeps working: a loop that writes its slice every minute writes
half a million times a year, and its keys pile up as each run adds its
own.

Which values matter is not the engine's to say. A tone set three times is
one value; a draft long sent is none; two keys that say the same thing are
one. That is judgement, and judgement belongs in a workflow people can
read, benchmark and replace, as the wiki's judge is. What the engine must
hold whatever a workflow says is narrower: a compaction may draw on
nothing filed for anyone else, may not undo a write made after it was
given the slice, may be stopped and carried on, and removes history only
once a compaction stands for it.

A tree not started for production writes a slice of its own, `run:` and
its root run's ID, read by that tree alone. Its runs are pruned (ADR
0160), but its slice was kept for ever.

## Decision

- **The instance names a compactor.** A compactor is a workflow whose
  input schema takes a `CompactInput` and whose output schema allows every
  `CompactOutput`, published as `docs/schemas/context-compactor-input.json`
  and `context-compactor-output.json`. `context.set_compactor` names one,
  refusing one that does not fit, and `context.clear_compactor` names
  none; `context_workflows` keeps every naming and clearing with who made
  it and when, and `context.compactor` shows what is named, its revision
  in production and every naming before. `azathoth context compactor
  show`, `set` and `clear` ask them.
- **A compactor is given one compartment group at a time.** A group is the
  compartments and the label values are filed under. A `CompactInput` holds
  the slice, the group, the group's values, and the group's writes since
  the slice was last compacted, the latest `MAX_COMPACTION_WRITES` of them
  with how many were left out. It is never given a value of another group,
  so what it returns draws on nothing filed for anyone else. A
  `CompactOutput` holds the keys to set, each with its value, the keys to
  unset, and why; a key is named once at most.
- **A compaction compacts the slice as it stood when it started.**
  `context.compact` and `azathoth context compact` start a
  `ContextCompaction` of a slice, numbered in its slice, with `since`, the
  revision it was last compacted at, and `through`, its revision now, or
  carry on one left unfinished. Each group written between them is given
  to one production run of the compactor's production revision, labelled
  as the group is, and built from the slice at `through`, so a compaction
  carried on later is given the same. Nothing is compacted when nothing
  was written since.
- **An answer is applied as writes by its run.** Each key set is filed in
  the group's compartments and labelled as the group is. A key written
  after `through` by anyone else keeps that later write, named in `kept`.
  A run whose writes are already in the slice is not applied again. An
  answer setting a key of another group, or unsetting a key that is no
  value of its own, is refused whole.
- **A run that comes to no compaction is kept, and carried on.** A run that
  fails, or answers what no compaction could make, is a
  `ContextCompactionAttempt`, `failed` or `unfit`, kept in
  `context_compaction_attempts`, and the compaction waits; the next pass
  tries that group again as its next attempt. A budget's refusal is kept
  as `refused` and ends the pass. A compaction is finished once every
  group was compacted, naming the slice's revision then, its own writes
  included. Each run is invoked under a key naming the slice, the
  compaction, the compactor revision, the group and the attempt, so a pass
  stopped part way through resumes.
- **A tree's slice and an ended agent's are never compacted.** A `run:`
  slice is refused, and an ended agent's is a conflict, as writing it is
  (ADR 0174).
- **Compacting is an action of high privilege.** Naming, clearing and
  compacting are the new `compact_context` action, audited as
  `context_compactor_set`, `context_compactor_cleared` and
  `context_compacted`; seeing what is named is `read_context`. A remote
  asks `read_restricted` too, before anything runs, when any write to the
  slice is restricted. Compacting rewrites what an agent remembers, and
  folding removes history. This amends ADR 0127: seven actions are of
  high privilege, not six.
- **Folding removes what a compaction superseded.** `ContextRepository.fold`
  removes each write up to a revision that a later write to its key
  superseded, and nothing else: each key's latest write is kept, an unset
  still in effect included, so a slice's values and its revision are as
  they were. `azathoth context fold` folds a slice of this machine's
  database through the `through` of its latest finished compaction, and a
  slice never compacted folds nothing; context fold removes writes from
  this machine's database, so it takes no --remote. This amends ADR 0172:
  a write is kept until a compaction stands for it and it is folded.
- **Pruning a tree removes its slice.** `run prune` removes a tree's
  slice, `run:` and its root run's ID, and its agents' slices under it,
  with the tree's runs.

## Consequences

- An agent that works for months keeps a slice whose values are what its
  compactor judged worth keeping, and whose history, once folded, holds
  each key's latest write and what came after the last compaction.
- What a run read stays said by the run: each declared read records its
  text and digest (ADR 0172), so folding the writes behind it changes
  nothing a kept run shows.
- A compactor never sees one person's values beside another's, so it
  cannot carry what Jennifer said into Brian's group. A slice of many
  groups costs a run for each group written since.
- Compaction is chaotic in the same way writes are: a run that wrote after
  a compaction started keeps its write, and the compactor's answer for that
  key is dropped.
- A compaction left unfinished holds the next one back: `since` moves on
  only when a compaction finishes, so no group's writes are skipped.
- Schema version 11 is unreleased, so `context_workflows`,
  `context_compactions` and `context_compaction_attempts` join it.
- `examples/workflows/context-compactor.json` is a compactor to start from.

## Alternatives Considered

### Compact in the engine by rule

Keeping only the last N writes of each key, or each key's latest value,
needs no workflow. But it would fold two keys that say the same thing
never, and keep a draft long sent for ever. What matters is judgement, and
the engine holds no judgement of its own.

### Give the compactor the whole slice at once

One run per slice is cheaper. But the compactor would see every group's
values together, and one answer could carry a value filed for one person
into a key another reads. A remote would also have to ask
`read_restricted` of every compaction of a slice holding anything
restricted. One run per group keeps each answer within what its group may
see.

### Let a compaction overwrite later writes

Applying an answer whatever was written since is simpler. But the
compactor was given the slice as it stood, and a write made after that is
newer than anything it decided. The later writer wins, as it always does.

### Remove history as soon as a compaction finishes

Folding in the same pass needs no second command. But removing history is
the one change that cannot be undone, and a remote's operator should
choose it on their own database, as they choose `run prune`. A compaction
adds writes; only a fold removes any.

### Keep a tree's slice after its runs are pruned

A tree's slice is read by that tree alone. Once its runs are gone nothing
can read it, and keeping it only grows the database.
