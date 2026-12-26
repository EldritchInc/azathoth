# Mutable Context

`azathoth.mutable_context` keeps the mutable context: slices of keyed
values that runs and operators read and write, and every write ever made
to them
([ADR 0172](../../../docs/adrs/0172-give-a-step-the-memory-it-reads.md)).

```python
from azathoth.mutable_context import CONTEXT_INSTANCE_SLICE, ContextWriter
```

# Slices, Keys and Values

A context is kept in slices. The instance has a slice of its own,
`instance`. An agent's slice is `agent:` and the agent's ID, so agents add
slices without changing what a slice is. A tree of runs not started for
production, a benchmark, an experiment or a run not invoked, writes a
slice of its own, `run:` and its root run's ID, which no other tree reads.
What such a tree writes to its agent's slice goes in `run:`, its root
run's ID, `/agent:` and the agent's ID ([ADR 0174](../../../docs/adrs/0174-run-workflows-for-agents.md)). A key is one line of up to 255
characters, with no space around it. A value is any JSON value, null
included, of up to 65536 characters of compact JSON. A step reads another
agent's slice only while a grant lets its agent read it, and never writes
it ([ADR 0175](../../../docs/adrs/0175-keep-agents-working.md)).

A value is filed in compartments and labelled as wiki evidence is:
`everyone` and internal unless its writer says otherwise, so one grant
decides who may read both. What a compartment means is the workflows' to
say; the engine reads no meaning into its name.

```text
ContextValue
├── slice, key
├── value
├── compartments    `everyone` by default
├── sensitivity     None for internal
├── revision        the slice's revision the set that wrote it raised
├── written_by      a run and maybe its step, an author, or no one named
└── written_at
```

# Writes

The last writer wins: a key's value is what its latest set wrote, until an
unset removes it. Each slice has a revision, 0 until it is first written,
raised by one with every set and unset. Every write is kept as a
`ContextWrite`, in the order made, and none is ever changed or removed, so
a context's history can always be read back. An unset is filed in the
compartments, and labelled, as the value it removed was, so a reader who
could not see the value does not see it removed either. Unsetting a key
that has no value writes nothing.

A `ContextRepository` (in memory, SQLite, or the SQL database
`Repositories.context` opens) keeps values in `context_values` and writes
in `context_writes`, tables of schema version 11:

```python
from datetime import UTC, datetime

from azathoth.persistence.repositories import open_repositories

context = open_repositories("azathoth.db").context
context.set_value(
    CONTEXT_INSTANCE_SLICE,
    "tone",
    "formal",
    written_by=ContextWriter(),
    written_at=datetime.now(UTC),
)
context.values(CONTEXT_INSTANCE_SLICE)
context.history(CONTEXT_INSTANCE_SLICE, key="tone")
```

The service API's `context` reads and writes it, recording the author the
instance records with each write, and `azathoth context` asks that, here or
on a remote.

# The Compactor

Every write is kept, so a slice's history only grows. The instance names a
compactor, a workflow that keeps what matters
([ADR 0176](../../../docs/adrs/0176-compact-the-mutable-context.md)). It is given one
compartment group of a slice at a time, a `CompactInput`: the compartments
and the label the group is filed under, its values now, and its writes
since the slice was last compacted, the latest `MAX_COMPACTION_WRITES` of
them, with how many earlier ones were left out. It returns a
`CompactOutput`: the keys of the group to set, each with its value, the
keys to unset, and why. It is never given a value of another group, so what
it returns draws on nothing filed for anyone else.

`compact_input` builds what it is given. A workflow fits when its input
schema takes every input `contract_examples` builds and its output schema
allows every answer there, as `contract_violations` checks; the schemas are
published in `docs/schemas` as `context-compactor-input.json` and
`context-compactor-output.json`, written by `python -m
azathoth.mutable_context docs/schemas`. `Repositories.context_workflows`
keeps every naming and clearing, a `ContextCompactorSetting`, in
`context_workflows`, and what is named now is the latest.

A compaction compacts a slice as it stood when it started, `through`, and
is given what was written since the slice was last compacted, `since`.
`compaction_groups` names the groups written in between, and `values_at`
works out a slice's values at a revision from its history, so a compaction
carried on later is given the same. `Repositories.context_compactions`
keeps each `ContextCompaction`, numbered in its slice, in
`context_compactions`, kept again as each group is compacted and once it is
finished, and each `ContextCompactionAttempt` that came to no compaction in
`context_compaction_attempts`. The service API runs the compactor and
applies its answers.

Once a slice is compacted, `ContextRepository.fold` removes each write up
to the revision it was compacted through that a later write to its key
superseded, as `superseded` names them. Each key's latest write is kept,
an unset still in effect included, so a slice's values and revision are as
they were; `azathoth context fold` folds a slice of this machine's
database. Pruning a tree's runs removes its slice, `run:` and its root
run's ID, and its agents' under it.

# Reading It in a Step

A step reads the context as its run reads: its caller's compartment, the
compartments granted that caller, and `everyone`, under the run's label,
through the same grants as the wiki. A value it may not see reads as no
value. A step of a tree started for production reads and writes the
instance's slice. A step of any other tree writes its tree's slice, and
reads the instance's values with its tree's over them: `tree_slice` names
the slice a lineage's tree writes, or none for production's, and
`visible_values` what a reader is shown of them. A step declares a `context` read, of one key or every value of the
instance's slice, and is given it rendered as each key and its JSON; the
standard `context_get` and `context_set` tools read and write it from a
step at run time, `context_set` writing as the step.

A step of a tree that acts for an agent may instead reach the agent's
slice, with `slice: "agent"`, in the same way (ADR 0174). `context_reach`
names the slices a lineage reaches of a `ContextScope`, `instance` or
`agent`: the one it reads, its tree's own over it, and the one it writes;
for a tree that acts for no agent, the agent's is a `ContextScopeError`.

`MemoryAccess` holds the wiki and the context a step reads.
`providing_memory` makes one current for the work inside it, and
`environment_memory` opens the one Azathoth's environment configures:

```python
from azathoth.mutable_context.memory import MemoryAccess, providing_memory
```
