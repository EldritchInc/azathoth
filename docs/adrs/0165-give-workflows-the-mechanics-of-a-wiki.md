# ADR 0165: Give Workflows the Mechanics of a Wiki

- Status: Accepted; amended by ADR 0166, ADR 0167, ADR 0169, ADR 0170, ADR 0172
- Date: 2026-12-08

## Context

1.8's agents and research workflows need a memory that outlives a run:
what the instance has been told about the world, where each part came
from, and whether it still stands. Many ideas of what that memory is, and
how its truth is decided, are reasonable. One operator wants three models
to vote on every claim, another wants Jev to decide, and another wants
everything accepted. Whatever the first workflows do, they will be
replaced as people learn what works for them.

So the engine should not decide what a claim means, whether it is true,
or who the people it names are. It should give workflows the mechanics:
somewhere to submit claims and the evidence for them, a record of every
decision made about them, a way to work out what stands, and a guarantee
that evidence reaches only those it may.

Evidence about one person must not reach another through the wiki, even
where pooling it would make the wiki know more. And a run that is only
being tried, by `workflow run`, must not change what production runs
read.

## Decision

- **Code keeps the mechanics, and workflows do the judging.** The engine
  knows no users, people, identities or kinds of evidence. A source, a
  compartment and a kind of evidence are strings it never reads meaning
  into. Whether a submission is accepted, and what a claim is worth, are
  workflows' answers, and the engine keeps them. Every verdict names the
  workflow revision that made it, so even an instance that accepts
  everything says so in a workflow.
- **What a workflow submits has a shape the engine checks, never its
  meaning.** A `Submission` holds 1 to 100 `Claim`s, at most one per
  subject and scope, 1 to 100 items of `Evidence`, the `Subject`s it
  introduces, and the kind it is submitted as: `new_fact`, `correction`,
  `overlay`, or none, left to the judge. A claim's `Lifetime` is
  `timeless`, `durable` with an optional hint of when to recheck it, or
  `short_lived` until a time, and stated by its source or guessed. An
  item of evidence names its source, the 1 to 50 compartments it is filed
  in, its kind and content, when it was given, and whether its source is
  the caller.
- **Everything is kept, and nothing is changed or removed.** Schema
  version 11 keeps subjects, submissions, verdicts, claims, their ends and
  weights in `wiki_subjects`, `wiki_submissions`,
  `wiki_submission_subjects`, `wiki_verdicts`, `wiki_claims`,
  `wiki_claim_ends` and `wiki_claim_weights`. A submission is decided
  once; a claim ends once, superseded by another, retired with a reason,
  or expired with its lifetime. What stands for a subject and scope at a
  moment is worked out from that history: the latest base claim standing
  then, and a live overlay in its place.
- **A tree's caller is recorded where it starts.** `workflow run`,
  `workflow invoke`, `job run` and the service API's `runs.run` and
  `runs.invoke` record who started a root run, as a `workflow.run.caller`
  event, last in its initial context: the instance's word for them, a
  principal, and whether it authenticated them. The command line is
  `AZATHOTH_AUTHOR` or the operating system user, never authenticated; a
  remote is the principal it authenticated. A queued job says nothing of
  who sent it, so the worker records no caller. A child records none of
  its own.
- **Lineage carries whether a tree is production, and its caller.** A
  tree is production when its root was started as a production
  invocation. A child's lineage carries that, and the caller, down the
  tree, in process and across one, as it carries the label and budget.
  Lineage that carries neither dumps as it did. This amends ADR 0104.
- **Only production writes to the wiki.** A step of a production tree
  submits to the wiki; a step of any other tree submits to its tree's own
  memory, `wiki_run_memory`, which that tree alone reads and no judge
  ever decides. A step submits at most once per position of its attempt,
  under `azathoth:<run>:<step>:<attempt>:wiki:<position>`, so a resumed
  attempt does not submit twice. `run prune` removes a pruned tree's own
  memory with it.
- **Evidence from the caller is attested only when the caller was.**
  Evidence that says its source is the caller is refused without a caller,
  or naming another; it is attested when the instance authenticated the
  caller.
- **Compartments decide who may see evidence.** A run reads as the
  compartment `everyone`, its caller's, `caller:<principal>`, and the
  compartments the instance granted that caller, under its own label:
  evidence more sensitive than the run's label is not given to it, and
  unlabelled evidence is internal. Evidence keeps the label of the run
  that recorded it. A reader is shown only what it works out from the
  evidence it may see: a submission only that evidence, a claim only when
  some of its evidence is visible, the subject only when something of it
  is, and what stands only from visible claims. A weight for a narrower
  reader is worked out from what that reader may see, and kept under that
  reader's view. Grants are kept in `wiki_grants`, each with who made it
  and when, and revoking one removes it.
- **A step reaches the wiki through standard tools.** A fifth tool
  runtime, `wiki`, runs the engine's own `submit`, `receipt` and `read`,
  and only from a step, as that step. The standard tools `wiki_submit`,
  `wiki_receipt` and `wiki_read` are installed by `azathoth init` and
  `tool install-standard`.
- **Judging and weighing workflows reach the wiki through seams.**
  `WikiJudging` keeps a verdict only from the judge revision the instance
  runs, only for an undecided submission in the wiki, and only resting on
  claims the wiki keeps. An acceptance is of the kind declared: a new fact
  only where no claim stands, a correction only over one that does, and an
  overlay only of short-lived claims. A weigher's result is kept once per
  claim, evidence digest, weigher revision and view, and answers for the
  claim only while its evidence is the one weighed. Running the judge and
  the weigher is left to the next decision.
- **An operator reads the wiki in every compartment.** The service API's
  `wiki` lists subjects, reads what stands, the history and the
  submissions, says where a submission stands, submits outside any run as
  the instance's caller, and grants and revokes compartments, recording
  who granted each. `azathoth wiki` does the same, here or on a remote. A
  remote serves them under three new actions: `read_wiki_evidence` for
  every read, `submit_wiki`, and `grant_wiki`. A reading or receipt of
  restricted evidence asks `read_restricted` too. On a remote, every read
  is audited as `wiki_read`, beside `wiki_submitted`, `wiki_granted` and
  `wiki_revoked`.

## Consequences

- Any idea of how a wiki decides what is true is a workflow, and can be
  replaced without changing the engine. An instance whose judge accepts
  everything says so in a workflow revision every verdict names.
- Nothing about a person reaches a run their caller started unless it was
  filed in a compartment that caller holds. A wiki of many callers knows
  less as a whole than one that pooled their evidence.
- A run tried with `workflow run` cannot change what production reads,
  and what it submitted is gone when it is pruned.
- A root run an entry point starts records its caller whenever the entry
  point can tell who that is, so an initial context that held nothing
  before may hold one event.
- `read_wiki_evidence` reads every compartment. Granting it, or granting a
  compartment with `grant_wiki`, lets a principal read evidence about
  others; neither is one of ADR 0127's high-privilege actions, and a
  policy decides who holds them.
- A submission waits until core 6 runs the instance's judge. Until then,
  only a workflow or code calling `WikiJudging` decides one.

## Alternatives Considered

### Let the engine judge claims

A built-in judge would make the wiki useful on its own. But every choice
it made, which models, how many, how sure, would be the engine's, and
changing it would change every instance. A judge that is a workflow is
the operator's to choose and replace.

### Keep people and identities in the engine

The engine could know users, and link what each said. But who someone is
depends on what the instance's workflows are for, and an identity the
engine resolved would let evidence about one person reach another's
runs. Compartments are strings a workflow chooses, and the engine reads
no meaning into them.

### Let every tree write to the wiki

Simpler. But a run being tried would change what production reads. A
tree not started for production keeps what it submits to itself.

### Pool all evidence and filter only what is shown

The wiki would know more, and each reader would be shown only some of it.
But what stands, and any weight, would then be worked out from evidence
the reader may not see, and so tell them something of it. What a reader
is shown is worked out only from what it may see.

### Update claims in place

A smaller history. But a claim that changed could not be traced to what
changed it, and a judgement could not be re-examined. Nothing is changed
or removed.
