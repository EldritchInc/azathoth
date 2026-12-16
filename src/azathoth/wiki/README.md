# The Wiki

`azathoth.wiki` keeps the wiki's mechanics: what a workflow may submit,
what the instance's judge decided about it, what stands, and who may see
which evidence
([ADR 0165](../../../docs/adrs/0165-give-workflows-the-mechanics-of-a-wiki.md)).
It never decides whether a claim is true, and it knows no users, people or
kinds of evidence. Judging and weighing are workflows; the engine keeps
what they decide.

```python
from azathoth.wiki import Submission, WikiAccess, WikiJudging
```

# Shapes

The engine checks a submission's shape, never its meaning:

```text
Submission
├── subjects      the subjects it introduces, each a Subject: id, name and aliases
├── claims        1 to 100, at most one per subject and scope
│   └── Claim     subject_id, scope ("" for the whole subject), value, lifetime,
│                 links_to (the subject it links to, if any)
├── evidence      1 to 100
│   └── Evidence  source, compartments (1 to 50), kind, content, given_at,
│                 source_is_caller
└── kind          new_fact, correction, overlay, or None for the judge to say
```

A `Lifetime` is `timeless`, `durable` with an optional
`recheck_after_seconds`, or `short_lived` until a time, and its `basis` says
whether its source stated it or it was guessed. An overlay's claims are
short-lived. A source, a compartment and a kind of evidence are strings the
engine reads no meaning into.

A `Verdict` accepts a submission as a kind, rejects it with a `reason`, or
finds it `insufficient`, naming what is `missing`; it names the judge
revision that made it, and the claims it `rests_on`. A `Receipt` says where
a submission stands: `waiting`, or `accepted`, `rejected` or
`insufficient` with its verdict and when it was decided.

# What Is Kept

A `WikiRepository` (in memory, SQLite, or the SQL database
`Repositories.wiki` opens) keeps subjects, submissions, verdicts, claims,
their ends and weights, in tables of schema version 11. Nothing is changed
or removed but how often evidence was seen and each submission made:

- `record_submission` keeps a submission with its evidence as recorded,
  once under its key, or folds the same submission made again into the
  one kept (see Seen Again).
- `record_decision` keeps a verdict, the claims it accepts, the subjects
  they introduce, and the ends they make, in one transaction. A
  submission is decided once.
- A claim ends once: `superseded` by the claim that replaced it, `retired`
  with a reason, `expired` when its lifetime does, or `rejudged` by the
  submission that judged its own again; `record_expiries` keeps each lapsed
  lifetime's end.
- `history(subject_id)` returns every claim accepted of a subject, with its
  end. `standing(subject_id, scope, at)` works out what stood then: the
  latest base claim standing, and a live overlay in its place.
- `revision()` is the wiki's revision: 0 until something is kept, then
  raised once by each write that changes what a reading returns, in the
  same transaction, and kept in `wiki_revision`. A write that keeps nothing
  new, such as a submission made again under its key or a weight already
  kept, leaves it. Grants are kept apart and do not raise it (ADR 0170).

# Seen Again

Evidence is named by its identity, `evidence_identity`: the digest of what
it says, from whom, in which compartments, of what kind, whether its
source says it is the caller, whether that is attested, and its label. It
is kept once where it was submitted, the wiki or one tree, in
`wiki_evidence`, with an `EvidenceSighting`: how many times it was seen,
and when it was first and last given and recorded, and by which runs
([ADR 0166](../../../docs/adrs/0166-keep-evidence-seen-again-once-and-count-it.md)).
A submission keeps which items it gave, and when each was given to it.

A submission is named by `submission_identity`: where it is written, and
the subjects, claims, kind and evidence it holds. The same submission made
again folds into the latest one kept while that one waits, was rejected or
found insufficient, or was accepted and every claim it made still stands;
otherwise it is a new submission. Its `resubmitted` says how often it was
made, and when and by which run last. `wiki_submission_keys` answers each
step attempt's key with the submission kept. How often each was seen or
made is the one thing updated in place, and `evidence_digest`, which a
weight answers for, leaves it out.

# What the Judge and Weigher Are Given

The instance names a workflow to judge the wiki and one to weigh it, each a
`WikiRole`, with the models its runs may use: at least one judge model, a
language model, and at least one decision model
([ADR 0169](../../../docs/adrs/0169-run-the-judge-and-the-weigher-the-wiki-names.md)).
Every naming and clearing is kept in `wiki_workflows`. A workflow whose
steps must differ
([ADR 0171](../../../docs/adrs/0171-let-a-step-run-on-a-model-other-than-the-ones-it-checks.md))
is named only with enough models for each to run on one of its own, so a
judge that checks its draft on another model names at least two judge
models, and its runs never put both on one.

`judge_input` builds what a judge is given, a `JudgeInput`: its role's
`RoleModels`, the submission with its evidence as recorded and counted,
what stands in each subject and scope it claims, and the earlier
submissions of its subjects rejected or found insufficient, with their
verdicts. A judge returns a `JudgeOutput`, which `verdict` turns into a
verdict naming the judge revision that ran. `weigh_input` builds a
`WeighInput`: the models, a claim and its end, the evidence it stands on
with its `evidence_digest`, and what stands in its scope. A weigher
returns a `WeighOutput`, a weight of any shape.

A judge reads every compartment, so its reasons may rest on evidence a
reader may not see. `records_given` names every submission whose evidence
a judge is given at a moment: the submission, those that made what stands,
and the earlier refusals; `judged_records` works that out again for a
decided submission as it stood just before its verdict, since the wiki
keeps every claim and verdict with its time. `shown_receipt` gives a reader
who may not see all of it the decision and when it was made, in a
`Receipt` with `withheld` set and no verdict, and `WikiAccess` shows every
receipt so.

Their schemas are published in `docs/schemas` as `wiki-judge-input.json`,
`wiki-judge-output.json`, `wiki-weigher-input.json` and
`wiki-weigher-output.json`, and written again with:

```bash
python -m azathoth.wiki docs/schemas
```

A workflow fits a role when it declares an input and an output schema, its
input schema takes each input `contract_examples` builds, and its output
schema allows each kind of answer there. `contract_violations` says why
one does not; a workflow that does not fit is never named.

The service API's `wiki.judge` runs the judge on each submission
`WikiRepository.waiting` returns, oldest first, as a production run that
may use only its role's models: they are recorded in the run's initial
context and carried down its tree, and a step asking any other model sends
nothing. A run that comes to no verdict is kept in `wiki_judging_attempts`
as a `JudgingAttempt`: failed, unfit, or refused by a budget. A failed or
unfit attempt keeps that judge revision from trying the submission again
unless asked to retry.

A verdict rests on claims. When one stops standing, other than by running
out its lifetime and not by that verdict's own decision, the verdict is
broken. `WikiJudging.queue_rejudging`, which ends every judging pass, makes
its submission again as a new submission, kept in `wiki_rejudgings` as a
`Rejudging` naming the submission judged again, its verdict and the
`ClaimEnd` that broke it. It is never folded into another, nor counted as
evidence seen again, and each submission is judged again once; its judge is
given the `Rejudging` as `JudgeInput.rejudges`. Deciding it ends the claims
still standing of the submission it judges again, `rejudged` by it, unless
the evidence is found insufficient. A verdict resting on a standing claim
of a submission that is broken, or waits to be judged again, waits for it:
once that one is decided, its claims end and break what rests on them, so
re-judging runs down in dependency order. A verdict rests only on claims
kept before it, so every walk ends.

`WikiJudging.veracity` says how far a reader may trust a claim at a moment,
as a `Veracity` (ADR 0170): how it stands, `accepted`, `under_review` or
`ended`; the named weigher's weight of it for the reader's view while its
evidence is the evidence weighed, and which revision gave it; the kinds of
evidence the reader may see that it rests on, attested or not, how many
items and how often each was seen, naming no one; when that evidence was
last given; and when its lifetime ends, and whether it has run out.

`WikiJudging.review` says why a decided submission is under review, as an
`UnderReview`: `broken` while its verdict is broken and it waits to be made
again, `rejudging` while the latest submission made again of it waits to be
judged again, and `insufficient` once that one is found short of evidence,
which leaves its claims standing until a later one decides. It names its
claims still standing, the end that broke its verdict, the submission made
again and what was missing; `withheld` drops the end and what was missing,
which are the verdict's reasons. Deciding a submission made again of one
made again ends the claims still standing back to the submission first
made.

`wiki.weigh` runs the weigher the same way on each claim that stands and
is due a weight: the weigher revision kept no weight of the claim's
evidence as it is, or that evidence has been seen twice as often as when
it was weighed, `times_seen` adding every item's sightings. The weight is
kept with how often the evidence was seen then, in `ClaimWeight.seen`, and
a run that comes to no weight is kept in `wiki_weighing_attempts` as a
`WeighingAttempt`.

# Who Writes Where

A root run records who started it, its caller, as a `workflow.run.caller`
event, and lineage carries the caller, and whether the tree was started
for production, down the tree. `WikiAccess` submits, asks after and reads
as a step of a tree, or outside any run:

- A step of a production tree submits to the wiki; a step of any other
  tree to that tree's own memory, a `RunMemory` kept in
  `wiki_run_memory`, which only that tree reads and no judge decides.
- A step submits once per position of its attempt, under
  `azathoth:<run>:<step>:<attempt>:wiki:<position>`.
- Evidence that says its source is the caller is refused without a
  caller, or naming another, and attested when the caller was
  authenticated.

# Compartments

A `Reader` holds compartments and the most sensitive label it may be
given. A run reads as `everyone`, its caller's `caller:<principal>`, and
the compartments the instance granted that caller (`CompartmentGrants`,
kept in `wiki_grants`), under its own label; unlabelled evidence is
internal. `Reader.anyone()` sees every compartment, of any label, as the
`read_wiki_evidence` action does.

A reader is shown only what it works out from the evidence it may see. A
submission shows only that evidence, a claim none of whose evidence is
visible is not shown, the subject is named only when something of it is
visible, and what stands is worked out from the claims that are.

# Judging and Weighing

`WikiJudging` is how judging and weighing workflows reach the wiki:

- `record_verdict` keeps a verdict only from the judge revision the
  instance runs, only for an undecided submission in the wiki, and only
  resting on claims it keeps. A new fact is accepted only where no claim
  stands, a correction only over one that does, and an overlay only of
  short-lived claims:

  ```text
  A new fact stands where no claim does, but claim <CLAIM_ID> stands for subject <SUBJECT_ID>; accept it as a correction.
  ```

- `record_weight` keeps a weigher's result once per claim, evidence
  digest, weigher revision, reader's view and how often the evidence was
  seen, in `wiki_claim_weights`; `weight` returns the latest only while the
  claim's evidence is the evidence weighed. `claim_evidence` and `evidence_digest` give a weigher what it
  weighs.

# Pages

A page is worked out, never written
([ADR 0167](../../../docs/adrs/0167-work-out-pages-links-and-topics-from-claims.md)).
`page_of` works a subject's `SubjectPage` out at a moment, for a reader,
from the claims the wiki accepted, and nothing about it is stored:

- `claims`: what stands in each scope, by scope.
- `links`: the subjects its standing claims link to, through a claim's
  `links_to`; a claim never links to its own subject, and a submission
  linking to a subject neither kept nor introduced is refused.
- `topics`: the topics it is in. A subject is in a topic when its claim in
  the scope `topic:<id>` stands and links to that topic, which
  `topic_scope` names and `topic_of` reads back.
- `backlinks` and `members`: the subjects whose standing claims link to
  it, other than in its topic scope, and those that do, for a topic.

Only claims whose evidence the reader may see count, and a subject at the
other end of a link is named only when something of it is visible to the
reader; otherwise a `PageLink` gives only its id. `reached_topics` and
`reached_members` walk nested topics level by level, each subject once,
1 to `MAX_TOPIC_DEPTH` levels, each `ReachedSubject` naming the claim that
reached it. `WikiRepository.linking` finds the claims linking to a
subject.

`render_summary` writes a page in a few lines from its claims alone:

```text
The way home from NetCost
  {"route": "Neptune Ave"}
  passes: {"side": "north"} -> Asser Levy Park
Topics: Commutes
```

A step reads a page as its run through `wiki_page`; `WikiAccess.page`
reads accepted claims only, so what a tree not started for production
submitted is never on a page.

# Recalling

`recall` asks the wiki what it knows by a name or a description, as a
reader may see it
([ADR 0170](../../../docs/adrs/0170-recall-what-the-wiki-knows-and-how-far-to-trust-it.md)).
Each subject whose name or alias is what was asked, case and spacing aside,
is a `RecallMatch`, those named so first, topics among them: its page as
the reader is shown it, and each claim's `Veracity`. When nothing is named so, what was asked is a description,
matched against each subject's name, aliases and page summary as the
reader is shown them: by an `Embedder`'s vectors, best first and no less
alike than `MIN_SIMILARITY`, or by the share of its words each holds. The
answer's `method` says which, and each match's `score` how well it
matched. `WikiEmbeddings` keeps every naming of the embedding model in
`wiki_embedding_settings`, and each text's vector once per model in
`wiki_embeddings`; `embedded` embeds only the texts not kept yet. A subject
is matched only when something of it is visible to the reader, so a reader
learns nothing of one it may not see, not even that it is kept.
`visible_subject` says whether it is. A `RecallAnswer` says how it searched
and what, the wiki's revision it read, and whether it is complete or was
cut at its limit, 1 to `MAX_RECALLED` subjects; nothing found is an answer
too.

`would_embed` says, before a recall runs, whether it would embed: only a
description some of whose texts have no vector kept for the model. A step
recalls as its run through `wiki_recall`; `WikiAccess.recall` gives each
claim the weight of the weigher its `weigher` names, and embeds nothing,
so it matches a description by shared words.

# Reaching the Wiki

A step reaches it through the standard tools `wiki_submit`, `wiki_receipt`,
`wiki_read`, `wiki_page` and `wiki_recall`, on the `wiki` runtime. An operator reads it,
its pages and its topics in every compartment, submits outside any run and
grants compartments through the service API's `wiki`, or `azathoth wiki`,
here or on a remote.
