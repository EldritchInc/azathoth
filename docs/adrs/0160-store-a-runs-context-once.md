# ADR 0160: Store a Run's Context Once

- Status: Accepted
- Date: 2026-12-06

## Context

A run is kept as its `WorkflowRun`, written out whole as JSON (ADR 0102),
and journaled while it executes (ADR 0105). Each step's execution records
the context it was given and the context it ended with, and so does each of
its attempts. The context a step is given is the run's context as its layer
began, followed by the events that bind its inputs. So every step repeated
the run's context up to its layer, three times or more, and a run's record
grew with the square of its steps. A chain of 100 steps, each writing one
event of 280 characters, took 9,592 KiB to store. The journal repeated the
same contexts in its `attempt.finished` and `layer.committed` entries.

Every one of those contexts but the run's final one is mostly a prefix of
it. The run's final context is its log: its initial context, then the
events of every step it committed, in order.

Nothing was ever removed either. A database kept every run, its journal,
its evaluations and its replay answers for as long as it existed, and
there was no way to drop runs nothing needed any more.

## Decision

- **A run's final context is its log, and every other context is stored
  as a prefix of it.** The run's initial context, and each step's and each
  attempt's initial and final context, is stored as
  `{"log_prefix": k, "events": [...]}`: the number of the log's leading
  events it begins with, and the events after them. Read back, it is the
  same context. A context that shares nothing with the log is stored with
  a prefix of 0 and all its events.
- **A journal is stored the same way.** Its log is the run's initial
  context, from `run.started`, followed by the events each
  `layer.committed` added. Every context an `attempt.finished` or a
  `layer.committed` entry records is stored as its prefix of the log as the
  journal stood when the entry was written. The repository keeps the logs
  of the last 64 journals it wrote, so writing an entry reads nothing back.
  It rebuilds a log from the database when another process wrote the
  entries before it, and stores an entry written before an entry ahead of
  it whole.
- **What was stored before 1.8 reads as written.** A context with no
  `log_prefix` is read as the whole context it holds, so runs and journals
  recorded by earlier versions need nothing done to them.
- **`azathoth run compact` stores them once.** It rewrites every run, then
  every journal, that holds a context written whole, a batch at a time
  (`--batch-size`, 100 by default), and says after each batch how many are
  done. A query finds the rows whose payload holds a context written whole,
  and each is read and checked before it is rewritten, so a step's own text
  that merely looks like one is passed over. A journal is rewritten up to
  its first missing entry. Each batch is kept once written, so a compaction
  stopped part way is finished by running it again. `azathoth init` says
  how many runs and journals are left: "3 runs and 2 journals were stored
  before 1.8; azathoth run compact stores each once."
- **`azathoth run prune --before` removes the runs nothing still needs.**
  A run that finished before a date or a time is removed with what was kept
  for it alone: its journal, its lease, its place among its parent's
  children, its evaluations and its replay answers. `--dry-run` says what
  it would remove and keep, and removes nothing. A run is kept, however
  old, when production, a benchmark's execution, an experiment, a
  benchmark case made from it, or a person's feedback names it, or while
  it holds one of the latest 999 answers replay could give under a key, for
  each source, step definition and sensitivity, evicted answers aside. A
  run is removed or kept with every run in its tree, and each batch removes
  whole trees in one transaction. A run that never saved its record is
  left, so it can still be resumed.
- **Both commands act on this machine's database.** Each takes `--remote`
  only to say why it never runs on one: "run compact rewrites this
  machine's database, so it takes no --remote." and "run prune removes runs
  from this machine's database, so it takes no --remote." A remote's
  operator runs them where the remote's database is, as with `init`.

This amends ADR 0102, whose runs were stored whole and kept for ever, and
ADR 0105, whose journal entries were stored whole.

## Consequences

- A run's record grows with its steps. The chain of 100 steps takes
  359 KiB, and its journal shrinks the same way.
- A run reads back exactly as it was recorded, from SQLite and from
  PostgreSQL, and resumes to the record an uninterrupted run makes. A test
  of every kind of step pins it, whatever the storage.
- Azathoth 1.7 cannot read a run 1.8 stored: it would read each context
  without its prefix. 1.8's schema version keeps a 1.7 process off a
  PostgreSQL database 1.8 has initialized. An SQLite database 1.8 has
  written should not be opened with 1.7 again.
- A finished run's journal is kept as long as the run. `run annotations`
  and `invocation show` read a run's citations from it, and the content a
  run's tools are given is read from its initial context.
- Pruning never changes what replay can give: no step keeps more than 999
  slots. Content in the content store is not removed with a run, as other
  runs may share it. A remote's job that named a pruned run still names
  it, and its run is gone.
- Two commands join those that never run on a remote, now sixteen.

## Alternatives Considered

### Give each step only its bound inputs

A step needs only the inputs it binds, so storing only those would shrink
every record further. But strategies read beyond their bound inputs today,
and what a step is given is behavior, not storage. It is its own change,
after an audit of what reads the whole context.

### A table of context events, referenced by ID

Events stored once in their own table, with each context a list of their
IDs, would share events across runs too. It needs a new table, a migration
of every run, and a join on every read, where a prefix of the run's own
log needs none.

### Compress the payload

Compression would shrink the repetition, not remove it: the record would
still grow with the square of its steps, only more slowly, and every reader
would pay to inflate it.

### Remove a finished run's journal when its record is saved

Resume needs a journal only while the run has no record. But citations and
content access read finished runs' journals, and with journals stored once
they cost little, so a journal goes only with its run.
