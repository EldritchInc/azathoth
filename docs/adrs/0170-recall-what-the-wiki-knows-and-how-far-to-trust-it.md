# ADR 0170: Recall What the Wiki Knows, and How Far to Trust It

- Status: Accepted
- Date: 2026-12-15

## Context

The wiki keeps claims, the evidence they stand on, the judge's verdicts and
the weighers' weights (ADRs 0165 and 0169). A step or an operator could
read a subject they already had the ID of, but not find one by its name or
by describing it. And what was read said what stands, not how far to trust
it: whether its verdict still holds, how much evidence of what kind it
rests on, and what the weigher made of it.

A reading is several queries. A write between them could give a page that
never existed, half before the write and half after it.

Finding a subject by description can use an embedding model, and embedding
spends. The engine must not spend on a reader's behalf where the reader was
not allowed to start work that spends, and a step's recall must not spend
at all, or recalling would cost each run something nobody chose.

A reader must learn nothing of a subject it may not see, not even that the
wiki keeps one.

## Decision

- **The wiki has a revision.** `revision()` is 0 until something is kept,
  then raised once by each write that changes what a reading returns, in
  the same transaction: a subject added, a submission kept, a verdict, a
  re-judging, a weight and the lifetimes that lapsed. It is kept in
  `wiki_revision`. A write that keeps nothing new, such as a submission made
  again under its key, leaves it, and grants are kept apart and do not
  raise it. The service API reads the revision before and after each page,
  topic, reading and recall, and reads again when the wiki changed between
  them, up to 5 times, after which it is a `ConflictError`. Each says in
  `revision` the revision it was read at.
- **Each claim shown says how far to trust it.** `WikiJudging.veracity`
  returns a `Veracity`: how the claim stands for the reader, `accepted`,
  `under_review` or `ended`; the named weigher's weight of it for the
  reader's view, while its evidence is the evidence weighed, and which
  revision gave it; the kinds of evidence the reader may see that it rests
  on, as an `EvidenceKindSeen` each, attested or not, how many items and how
  often seen, naming no one; when that evidence was last given; and when
  its lifetime ends and whether it ran out. The service API's readings and
  pages give one for each claim they show, weighed by the weigher in
  production, and `azathoth wiki show` and `wiki page` print it.
- **Recall finds subjects by a name or a description.** `recall` asks the
  wiki as a reader may see it. Each subject whose name or alias is what was
  asked, case and spacing aside, is a match, those named so first. When
  none is, what was asked is a description, matched against each subject's
  name, aliases and page summary as the reader is shown them. Each match is
  a `RecallMatch`: what of it matched, `name`, `alias` or `description`, a
  score for a description, its page, and each claim's `Veracity`. A
  `RecallAnswer` says how it searched, `name`, `text` or `embeddings`, what
  it searched, the revision read, and whether it is complete or was cut at
  its limit, 1 to `MAX_RECALLED` subjects. It asks by 1 to
  `MAX_ASKED_LENGTH` characters. Nothing found is an answer too. A subject
  is matched only when something of it is visible to the reader,
  `visible_subject`, so a reader learns nothing of one it may not see.
- **A description is matched by embeddings or by shared words.** The wiki
  names one embedding model, served and authorized, as a
  `WikiEmbeddingSetting`; every naming and clearing is kept in order in
  `wiki_embedding_settings`, with who made it and when. `WikiEmbeddings`
  keeps each text's vector once per model in `wiki_embeddings`, under its
  `text_digest`, and `embedded` embeds only the texts not kept yet. With a
  model named, a description matches the subjects whose texts are at least
  `MIN_SIMILARITY` alike, best first. With none named, it matches by the
  share of the description's words each subject's texts hold. When the
  model cannot be asked, for a budget, a provider or the model itself, the
  recall matches by shared words and `searched` says why.
- **Only a recall that would spend asks to start work.** The service API's
  `wiki.recall` reads every compartment. On a remote it is
  `read_wiki_evidence`, `read_restricted` too for a recall of restricted
  evidence, and `run_workflow` too when the recall would embed with the
  wiki's embedding model: a model is named, nothing is named as asked, and
  a text it would compare has no vector kept. `would_embed` says so before
  the recall runs, embedding nothing, and a recall by name, or of texts all
  kept, only reads. `wiki.embedding` is `read_wiki_evidence`;
  `wiki.set_embedding` and `wiki.clear_embedding` are `judge_wiki`, audited
  as `wiki_embedding_set` and `wiki_embedding_cleared`.
- **A step recalls as its run, and never embeds.** The standard tool
  `wiki_recall`, on the `wiki` runtime, recalls as the step's run may see
  the wiki, through `WikiAccess.recall`, each claim weighed by the weigher
  in production. A step matches a description by shared words only, so
  recalling never spends a run's budget on a model nobody named for it.
- **An operator recalls from the command line.** `azathoth wiki recall`
  prints each match with its summary and veracity, and `azathoth wiki
  embedding show`, `set` and `clear` read and change the embedding model;
  each says the same here and on a remote.

This amends ADR 0165: the wiki keeps a revision, readings are consistent at
one revision, and the wiki is searched by name and description, not only
read by ID. It amends ADR 0169: the weigher's weight in production is shown
with each claim as its confidence.

## Consequences

- A busy wiki can refuse a reading that changed under it 5 times running.
  Readers ask again; the revision tells them what they read.
- A recall by description reads every subject the reader may see. That is
  fine at the sizes a wiki holds today; an index comes when it is not.
- Shared words find a description only where it shares its words, so a
  step's recall by description is coarser than an operator's with a model
  named.
- Vectors are kept per model, so naming a new model embeds every text
  again once, and naming an old one again reuses what was kept.
- Recall answers what stands now or at a time; it does not yet carry what
  a step recalled into a replay. Tool-step replay comes later and covers it.
- `would_embed` reads the wiki once before a recall on a remote, so a
  recall can still embed when a text changed in between. The remote does
  not refuse it then; the window is one request long.

## Alternatives Considered

### Let a step's recall embed

Better matches in steps. But each run would spend on a model nobody chose
for it, and a recall in a map of 100 items would spend 100 times.

### Ask run_workflow of every recall on a remote

Simpler to state. But a recall by name never spends, and asking for more
than a reader needs makes readers hold actions they should not.

### Lock the wiki while a reading runs

No retries. But a long reading would hold up every write, and SQLite and
PostgreSQL lock differently.

### Say that a subject exists without showing it

A reader would know to ask for a grant. But it would learn what the wiki
keeps from evidence it may not see, which is what compartments exist to
prevent.
