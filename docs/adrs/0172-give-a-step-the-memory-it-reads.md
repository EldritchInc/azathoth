# ADR 0172: Give a Step the Memory It Reads

- Status: Accepted; amended by ADR 0174, ADR 0176
- Date: 2026-12-23

## Context

The wiki keeps what an instance has been told about the world (ADR 0165),
and steps reached it only through the standard wiki tools: a tool step
read a page, and a later step was bound to what it returned. A prompt step
that needed a subject's page needed a step before it to fetch one, and
nothing a reader could see said which memory a step was shown, or what
that memory held when the step ran.

1.8's agents also need a memory a workflow can change: a tone the operator
set, what an agent last decided, a cursor through work not yet done. The
wiki is the wrong place for that. Its claims are judged, stand or are
overturned, and keep their history as evidence, while these are values,
set and set again, the last writer winning.

Both must be read as the run reads. A run sees only what its caller's
compartments and its label allow, and a value the operator filed for one
team is no more for another team's runs than a claim is. Both must be
recorded as well: a run replayed, resumed or reviewed must say what its
step was shown, since a model asked about different memory may answer
differently, and memory changes between runs.

What a step is given is otherwise what it reads by name (ADR 0161), so
memory is given the same way: declared by the step, kept in its
definition, and read only as declared.

## Decision

- **The mutable context keeps keyed values in slices.**
  `azathoth.mutable_context` keeps the instance's slice, `instance`, and
  an agent's, `agent:` and its ID. A key is one line of up to 255
  characters with no space around it; a value is any JSON value, null
  included, of up to 65536 characters of compact JSON. The last writer
  wins. Each slice has a revision, raised by every set and unset, and
  every write is kept as a `ContextWrite`, never changed or removed, with
  the `ContextWriter` that made it: a run and maybe its step, an author,
  or no one named. Schema version 11 adds `context_values` and
  `context_writes`, which `Repositories.context` opens.
- **A tree not started for production keeps its writes to itself.** As
  the wiki keeps such a tree's submissions to it (ADR 0165), a step of a
  benchmark, an experiment or a run not invoked writes its tree's own
  slice, `run:` and its root run's ID, and reads the instance's values
  with its tree's over them: a key the tree holds a value for that the
  step may see shows that value. No other tree reads it, production's
  included. Only a step of a tree started for production, or of a run
  with no lineage, writes the instance's slice. An operator reads a
  tree's slice as any other, and never writes it.
- **The context is filed as wiki evidence is, under the wiki's grants.**
  A value is filed in compartments, `everyone` unless its writer names
  others, and labelled, internal unless its writer says otherwise. One
  grant decides who may read both. An unset is filed and labelled as the
  value it removed was, so a reader who could not see the value does not
  see it removed. This amends ADR 0165: compartments and their grants
  decide what a run sees of the mutable context too, and `Reader.may_see`
  is how either is asked.
- **Operators read and write it.** The service API's `context` lists,
  gets, sets and unsets values and reads the history, recording the
  author the instance records with each write. `azathoth context list`,
  `show`, `set`, `unset` and `history` ask it, here or on a remote. On a
  remote, reading is `read_context`, with `read_restricted` too for
  restricted values, and writing is `write_context`; each is audited as
  `context_read`, `context_set` or `context_unset`.
- **A step declares what it reads.** A step whose prompt or decision a
  template renders may declare `reads`, each filling one variable of its
  template that no binding fills: `page`, a subject's page; `links`, the
  pages up to `MAX_LINK_HOPS` links from it; `topic`, the page of each
  subject in a topic, up to `MAX_TOPIC_DEPTH` levels deep; `recall`, what
  the wiki recalls of a question, at most `MAX_RECALLED` subjects; and
  `context`, one key's value or every value of the instance's slice. A
  subject or question is named, or the step input that holds it is. Each
  read takes at most `max_tokens`, up to `MAX_READ_TOKENS`. A tool step
  reads nothing. Reads are part of the step's definition and its
  digests; a step that declares none serializes as it always did.
- **A step is read its memory as its run reads, once its inputs are
  bound.** The runner reads each declared read as the step's run: its
  caller's compartment, the compartments granted that caller, and
  `everyone`, under the run's label. Each is rendered as lines, a claim
  with its claim ID, confidence and lifetime, a context value as its key
  and JSON, and cut to its budget of tokens as `tokens_at_most` counts
  them, ending with how many lines were cut. Each lands in the step's own
  context as a `memory.read` event, never in the run's log, and fills its
  variable when the template renders. A read that cannot be read fails
  the step once, as a `WorkflowMemoryReadError`, under its failure policy.
- **A step run records what each read read.** `WorkflowStepRun.reads`
  keeps a `RecordedRead` for each: its variable, kind and target, the
  revision of the memory it read, the digest of what the step was shown,
  and how many lines were cut. `RunStepDetail.reads` carries them, and
  `run show` names them after the step's model. A step that reads nothing
  records none.
- **A resumed step is given what it read then.** A journaled run records
  a step's reads as a `memory.read` journal entry before its first
  attempt, and a run resumed before the step's layer commits gives the
  step what it read, not what memory holds now.
- **Changed memory is another replay key.** A call's key names the
  prompt as it was filled, so a step whose memory changed asks its model
  anew, and its answers are kept under the key of what it was shown. This
  amends ADR 0153: a prompt is filled with its inputs and the memory it
  read, and a step's definition, read in scope `step`, includes its
  reads.
- **Tools read and write it too.** The standard `context_get` and
  `context_set` tools run on the `context` runtime, the engine's own
  operations, only in a step of a run. `context_get` reads as the run
  reads, and `context_set` writes as the step, labelled at least as
  sensitive as the run, filed for `everyone` unless compartments are
  given, in the slice its tree writes. `context_get`,
  `wiki_page` and `wiki_recall` return a `read` beside what they show,
  recorded as a declared read is, so a step's output keeps what each tool
  read.

## Consequences

- What a step may be shown is part of what it is. A workflow says which
  memory each step reads and how much, a reviewer sees it in `workflow
  show`, and a change to it is a content change.
- A run says what each step was shown: its step run by digest and
  revision, and the step's execution, whose context holds each
  `memory.read`, by its text, though the memory it read may since have
  changed.
- A value filed for one team is read only by that team's runs, under the
  grants the wiki already keeps, with nothing more to grant.
- Every write is kept, so a context's history only grows. Compacting a
  long history into the values that matter, with the current context in
  hand, is a follow-up decision; nothing is removed until it is made.
- A benchmark or experiment of a workflow that writes the context and
  reads it back runs as the workflow would, without changing what any
  other run reads. A run not invoked, such as one to try a change out,
  changes nothing another run reads either; only invocations do.
- A read of the context in a tree not started for production names the
  tree's slice in its target, beside the instance's. Its revision is the
  instance slice's, and its digest covers what the step was shown.
- Which slice an agent's steps read and write, and how an agent is named,
  is the agents decision's to make, and with it how a tree not started for
  production keeps an agent's writes. Steps read and write the instance's
  slice, or their tree's, until then.
- A step reads its memory once, before its first attempt; its retries are
  given the same memory.

## Alternatives Considered

### Read memory only through tools

No new step field. But a step would need a tool step before it for every
read, and nothing in a step would say what it was shown. Declared reads
make that part of the step, and the tools remain for workflows that decide
at run time what to read.

### Keep the context in the wiki

One store. But wiki claims are judged and stand or fall as evidence, while
context values are set by whoever writes last. Putting values through a
judge would slow every write, and a value set again would read as a claim
overturned.

### Keep only each key's latest value

Smaller. But a run replayed or reviewed could not say what it read at a
revision, and compaction would have no history to compact from.

### Give the context grants of its own

Finer control. But one team would then be granted twice, once for the
wiki and once for the context, and the two would drift apart.

### Refuse writes from trees not started for production

Simpler. But a benchmark or experiment of any workflow that writes the
context could not run at all, and so could not be compared or tuned.

### Add memory to the run's log

Every later step could read what an earlier one was shown. But a step is
given only what it reads (ADR 0161), and one step's memory, read as its
run reads, is no more another step's input than its prompt is.
