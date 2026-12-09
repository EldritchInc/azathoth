# ADR 0167: Work Out Pages, Links and Topics From Claims

- Status: Accepted
- Date: 2026-12-08

## Context

The wiki keeps claims, one subject and scope at a time (ADR 0165). A
reader who wants to know about a subject needs it whole: what stands in
every scope, which other subjects it is tied to, which tie to it, and what
it is filed under. A workflow recalling what the wiki holds needs the same.

The usual wiki keeps a page of prose and rewrites it as it learns. Here
that would go wrong three ways. Prose written from one reader's evidence
shows it to every other reader, and prose written for each reader is a
page per reader to keep up. Prose drifts from the claims it was written
from, and nothing says which sentence rests on what. And every accepted
claim would mean rewriting pages, with a model, before anyone reads them.

How subjects relate is knowledge like any other: someone said the route
passes the park, and a judge accepted it. It should be submitted, judged,
corrected and shown only to those who may see its evidence, as every claim
is.

## Decision

- **A page is worked out, never written.** `page_of` works a subject's
  page out at a moment, for a reader, from the claims the wiki accepted.
  Nothing about a page is stored, so a page is never stale and has
  nothing to keep up. It holds what stands in each scope, the subjects
  its standing claims link to, the subjects whose standing claims link to
  it, the topics it is in and, for a topic, its members.
- **A link is a claim.** A `Claim` may name, in `links_to`, the subject it
  links its own subject to, never itself. A submission linking to a
  subject the wiki neither keeps nor introduces is refused. Claims are
  found by the subject they link to through the `wiki_claims.links_to`
  column and its index, `wiki_claims_by_link`. A claim linking nowhere
  leaves `links_to` out of its JSON, so the digest of every claim made
  before links is unchanged.
- **A topic is a link in a topic's scope.** A subject is in a topic when
  its claim in the scope `topic:<id>` stands and links to that topic; a
  claim in that scope linking anywhere else is refused. A topic is a
  subject like any other, with claims, a page and topics of its own, so
  topics nest. Topics are walked up from a subject, and members down from
  a topic, level by level, each subject once, 1 to 8 levels.
- **A backlink is another subject's standing claim.** A subject is linked
  from another only while that subject's claim linking here stands, so a
  link corrected away stops being a backlink with no change to this
  subject.
- **A page shows only what its reader may see.** Only claims whose
  submissions' evidence the reader may see count, as for every reading
  (ADR 0165). A subject at the other end of a link is named only when
  something of it is visible to the reader; otherwise only its id, which
  the visible claim already holds, is shown.
- **A summary is written from the claims alone.** `render_summary` writes
  a page in a few lines, with no model and no prose of its own: the
  subject's name, what stands in each scope with the subject a link
  reaches, its topics, the subjects linking to it and its members:

  ```text
  The way home from NetCost
    {"route": "Neptune Ave"}
    passes: {"side": "north"} -> Asser Levy Park
  Topics: Commutes
  ```

- **A step reads a page as its run.** The standard tool `wiki_page`, the
  `page` operation of the `wiki` runtime, returns the page and its
  summary as the step's run may see them. A page is worked out from
  accepted claims only, so what a tree not started for production
  submitted stays in its own memory and is never on a page.
- **An operator reads pages and topics in every compartment.** The
  service API's `wiki.page` and `wiki.topic`, and `azathoth wiki page` and
  `wiki topic`, are the `read_wiki_evidence` action. Each names the most
  sensitive label of the evidence behind the claims it shows, and a remote
  asks `read_restricted` too for a page of restricted evidence or for a
  topic of restricted evidence.

This amends ADR 0165: a claim may link its subject to another, and the
`wiki_claims` table keeps the link.

## Consequences

- A page costs a reading of each subject it touches whenever it is read,
  and a topic walk a page for each subject it reaches. Nothing is cached;
  a page read often can be kept by the workflow that reads it.
- A summary is plain lines, not something to read aloud. A workflow that
  wants prose writes it from the page, and may submit it as a claim of its
  own, which is judged like any other.
- Relations carry evidence, lifetimes and verdicts. Saying the route no
  longer passes the park is a correction, and the page follows it.
- A reader may see the id of a subject it can see nothing else of, when it
  may see a claim linking to it. The id is part of that claim.
- One claim per subject and scope means one link per scope. A subject
  linked to several others in the same way uses a scope for each.

## Alternatives Considered

### Keep a page of prose a model writes

Easy to read. But one page shows every reader the evidence of all, a page
per reader multiplies the writing, and prose cannot say what each sentence
rests on. A workflow can still write prose from a page.

### Keep links in a table of their own

Links could carry fields claims do not. But they would need their own
evidence, judging, correction and visibility, which claims already have.

### Give a subject a list of its topics

Simpler to read. But a subject's topics would change in place, outside
judging, and a topic named by one reader's evidence would show to all.

### Walk topics as deep as they go

No reader would miss a topic. But a long or looping chain would read the
wiki without end. Eight levels are walked at most, and each subject once.
