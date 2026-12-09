# ADR 0166: Keep Evidence Seen Again Once, and Count It

- Status: Accepted
- Date: 2026-12-08

## Context

The wiki keeps everything it is given, and changes and removes nothing
(ADR 0165). Workflows give it the same thing over and over: a dispatcher
that says "Take Neptune Ave." every hour, a research workflow that finds
the same page on each run, a step that resubmits what it found because its
tree ran again. Each of these was a new submission, holding its evidence
twice, under a random name, waiting for the judge again. 1,000 runs making
the same submission took 2,452 KiB.

That a source said the same thing again is worth knowing; a weigher may
count it. A thousand copies of what it said are not.

## Decision

- **Evidence is named by what makes it the same evidence.** Its identity
  is the digest of what it says, from whom, in which compartments, of what
  kind, whether its source says it is the caller, whether that is attested,
  and its label, none for internal. When it was given, when it was
  recorded and which run sent it are not part of it. A submission gives
  each item of evidence once.
- **Attestation and the label are part of what makes it the same.** An
  attested item and an unattested one are different evidence, and so are
  the same words under two labels, so a restricted repeat never raises a
  public item's count, and an unattested one never raises an attested
  item's.
- **Each item is kept once where it was submitted, and counted.**
  `wiki_evidence` keeps each item once for the wiki and once for each tree
  that submitted it to its own memory, so a trial run never touches
  production's counts. Beside it is its sighting: how many times it was
  seen, and when it was first and last given, first and last recorded, and
  by which run first and last. A submission keeps which items it gave, and
  when each was given to it.
- **A submission made again is kept once.** A submission is named by where
  it is written, the wiki or one tree, and the subjects, claims, kind and
  evidence it holds, in an order of its own. The same submission made again
  folds into the latest one kept while that one waits, was rejected or
  found insufficient, or was accepted and every claim it made still stands.
  Its `resubmitted` counts how often it was made, and when and by which run
  last; its first time, run and key are kept. A tree's own memory always
  folds, since nothing in it is judged.
- **Once a claim it made has ended, it is a new submission.** The same
  submission after its claim was corrected, retired or lived out says
  something the wiki stopped holding, and the judge decides it again.
- **A step attempt's key answers with the submission kept.**
  `wiki_submission_keys` keeps the submission each key answers with, so an
  attempt that runs again is answered as before, and another submission
  under its key is refused. `run prune` removes a tree's evidence and keys
  with it.
- **A count never invalidates a weight.** A claim's evidence is weighed
  under the digest of its items' identities alone. A weigher reads how
  often each was seen when it weighs.
- **Readers are told how often.** Every reading, page, receipt and the
  `wiki_read` tool carry the counts; `azathoth wiki submit` says when it
  made a submission again and what the judge already decided:

  ```text
  Submitted <SUBMISSION_ID> again; it has been made 3 times, and was accepted.
  ```

- **A submission may name a subject the wiki keeps exactly as it is kept**,
  so the same introducing submission can be made again; another subject
  under a kept id is refused.

This amends ADR 0165: how often each item of evidence was seen and each
submission made, and when and by which run last, are the one thing the
wiki updates in place. What was said, and every decision about it, never
changes.

## Consequences

- 1,000 runs making the same submission take 356 KiB, of which 116 KiB is
  the empty database and most of the rest the key each run's step writes
  under.
- A source repeating itself does not wait for the judge again, unless what
  it repeats is something the wiki stopped holding.
- When an item was given between its first and last time is not kept, nor
  which runs other than the first and last sent it. A workflow that needs
  every time it was given can give the time as part of what it says.
- The same words under two labels, or attested and not, are counted apart,
  so a weigher sees lower counts than if they were pooled.
- Databases written by the wiki before this decision store submissions
  another way and must be made again; 1.8 has not been released, so no
  release wrote one.

## Alternatives Considered

### Keep every occurrence, each with its own time and run

Nothing about a repeat would be lost. But the footprint this decision
removes would come back, one row per occurrence. The first and last of
each, and how many, are kept.

### Pool evidence across labels and attestation

Counts would be higher, and the wiki smaller. But a count is visible to
whoever may see the item, so a restricted repeat would raise what a public
reader sees, and an unattested source could raise an attested item's
count by repeating it.

### Always fold a submission made again

Simpler. But a source saying again what the wiki corrected would be
counted on the old, accepted submission, and never judged against what
stands now.

### Reweigh a claim whenever its evidence is seen again

Weights would always count the latest repeats. But every repeat would
start a weighing workflow, and its result would be stale by the next one.
A weigher reads the counts when it weighs, and core 6 decides when that is.
