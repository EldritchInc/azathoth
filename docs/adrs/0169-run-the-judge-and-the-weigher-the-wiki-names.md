# ADR 0169: Run the Judge and the Weigher the Wiki Names

- Status: Accepted; amended by ADR 0170, ADR 0171
- Date: 2026-12-15

## Context

The wiki keeps what its judge decides and what its weighers make of each
claim (ADR 0165), but nothing ran them. A submission waited until
something outside the engine recorded a verdict, and a weight was kept
only when a workflow chose to keep one.

Judging and weighing are workflows, so people can read, test, benchmark
and replace them. The engine owns only what must hold whatever a workflow
does. Here that is five things. Which workflow judges, and which weighs,
and the models their runs may use. What each is given and must return. A
pass that runs them and keeps what they return, and what came to nothing.
Who may see a verdict's reasons, which rest on evidence in every
compartment. And what happens to a verdict once a claim it rested on stops
standing.

A judge reads every compartment, so its run sees evidence its caller may
not. Its run must not hand that evidence to a model the instance did not
choose for judging, and a reader must not learn from a verdict what the
reader could not see.

## Decision

- **The wiki names its judge and its weigher.** Each is a `WikiRole`, set
  as a `WikiWorkflowSetting`: a workflow, at least one judge model, a
  language model, and at least one decision model, at most 10 of each, each
  served and authorized when named. Every naming and clearing is kept, in
  order, in `wiki_workflows`, with who made it and when. The service API's
  `wiki.workflow`, `wiki.set_workflow` and `wiki.clear_workflow`, and
  `azathoth wiki judge` and `wiki weigher` `show`, `set` and `clear`, read
  and change them. Naming and running them is the new `judge_wiki` action,
  audited as `wiki_workflow_set` and `wiki_workflow_cleared`.
- **A role is a contract.** A judge is given a `JudgeInput`: its role's
  models, the submission with its evidence as recorded and counted, what
  stands in each subject and scope it claims, the earlier submissions of
  its subjects refused by then, and, for a submission made again, what
  broke its verdict. It returns a `JudgeOutput`. A weigher is given a
  `WeighInput`: its role's models, a claim with its end, the evidence it
  stands on with the digest a weight is kept under, and what stands in its
  scope. It returns a `WeighOutput`, a weight of any shape. The schemas are
  published in `docs/schemas` and written again with `python -m
  azathoth.wiki docs/schemas`. A workflow is named to a role only when it
  declares an input and an output schema that take every input
  `contract_examples` builds and allow every answer there;
  `contract_violations` says why one does not.
- **A run is held to the models it was given.** A run started for a role
  records the models it may use as a `workflow.run.models` event, and
  lineage carries them to every child. A step that would ask any other
  model sends nothing and fails with `ModelNotAllowedError`.
- **A pass runs what waits, oldest first.** `wiki.judge` and `azathoth
  wiki judge run` give each waiting submission to one production run of
  the judge's production revision, labelled as the most sensitive of all
  the evidence it is given. A verdict is kept with its run and audited as
  `wiki_verdict`. A run that fails, or answers with nothing the wiki can
  keep, is kept in `wiki_judging_attempts` as `failed` or `unfit`, and that
  revision does not try the submission again unless asked to retry. A
  budget's refusal is kept as `refused`, ends the pass, and blocks nothing.
  Each run is invoked under a key naming the submission, the revision and
  the attempt, so a stopped pass resumes it. `--limit` caps a pass.
- **A weighing pass runs what is due.** `wiki.weigh` and `azathoth wiki
  weigher run` give each standing claim that is due a weight its
  `WeighInput`, held to the weigher's models. A claim is due when the
  weigher's production revision kept no weight of its evidence as it is,
  or when that evidence has been seen twice as often as when it was
  weighed. A weight keeps how often its evidence had been seen, in
  `wiki_claim_weights.seen`, which is part of the key a weight is kept
  once under, so a later weight is kept beside the earlier one and the
  latest answers. Weights are audited as `wiki_weight`; runs that come to
  no weight are kept in `wiki_weighing_attempts`.
- **What waits is named before anything runs.** `wiki.waiting` and
  `azathoth wiki judge waiting` and `wiki weigher waiting` say what a pass
  would run next, what it would skip, how many wait or are due, and the
  most sensitive label of the evidence it would give its workflow. A
  remote asks `read_restricted` as well as `judge_wiki` for a pass over
  restricted evidence, and for a weighing pass over restricted evidence,
  checking before the pass runs; `wiki.waiting` asks `read_restricted` for
  what waits of restricted evidence.
- **A verdict's reasons go only to who may see what they rest on.** What
  a judge was given is worked out again from the times the wiki keeps, as
  it stood just before the verdict, by `judged_records`. A receipt, a
  reading and a judge run are labelled as the most sensitive of all of it.
  A receipt asked for without reasons, and every receipt `wiki.submit`
  returns, shows the decision and when it was made, with
  `Receipt.withheld` set and no verdict. A step reading a receipt through
  the standard wiki tools is shown it the same way unless it may see every
  item its judge was given.
- **A broken verdict is judged again.** A verdict rests on claims. When
  one stops standing, other than by running out its lifetime and not by
  that verdict's own decision, the verdict is broken. Once through, each
  judging pass makes each broken submission again as a new submission,
  kept in `wiki_rejudgings` as a `Rejudging` naming the submission judged
  again, its verdict and the `ClaimEnd` that broke it; the next pass judges
  it, and its judge is given the `Rejudging` as `JudgeInput.rejudges`. It
  is never folded into another submission nor counted as evidence seen
  again, and each submission is judged again once. Deciding it ends the
  claims still standing of the submission it judges again, back to the
  submission first made, as `rejudged` by it, unless the judge finds the
  evidence insufficient, which leaves them standing. A verdict resting on
  a standing claim of a submission that is broken, or waits to be judged
  again, waits for it, so re-judging runs down what rests on what, one
  pass at a time. A verdict rests only on claims kept before it, so no
  verdicts rest on each other in a cycle and every walk ends.
- **What is under review is shown with why.** A decided submission is
  under review while its verdict is broken, while it waits to be judged
  again, and once it is judged again and found short of evidence.
  `WikiJudging.review` returns an `UnderReview`: its state, `broken`,
  `rejudging` or `insufficient`, its claims still standing, the end that
  broke its verdict, the submission made again and what was missing.
  Readings, pages and receipts flag those claims' last accepted values
  with it, and `azathoth wiki show`, `page` and `receipt` print it. Why
  rests on the submissions that made and ended the claim that broke the
  verdict, so their evidence labels what shows it; a receipt without
  reasons shows neither the end nor what was missing.

This amends ADR 0165: the wiki runs the judge and weigher it names, keeps
what came to nothing, judges again what a changed claim breaks, and keeps
each weight with how often its evidence was seen. It amends ADR 0104: a
child's lineage carries the models its tree may use.

## Consequences

- An instance with no judge named keeps every submission waiting, as
  before. Naming one changes nothing until a pass runs; 1.9's triggers can
  start passes.
- A pass answers while the request waits, so on a remote `--limit` keeps
  it short. Running a pass as a job on the remote's workers is a later
  change.
- A judge that cites no claims in `rests_on` is never judged again. The
  starter judges cite what they rest on.
- A re-judgement found insufficient stays under review until something
  breaks its own verdict. Asking for what is missing, through context
  slices, comes with core 8.
- The re-judging sweep finds submissions through the subjects the wiki
  keeps. A rejected submission whose claims are all of a subject it
  introduced is not found.
- Re-judging re-accepts: a submission upheld again keeps new claims, and
  its old ones end, so what rested on them is judged again in turn.
- Steps do not yet see what is under review; recall's veracity tags carry
  it in core 7.

## Alternatives Considered

### Run the judge inside the engine as code

Fewer moving parts. But the judge is the instance's to choose, test and
replace, and code would fix one way of judging for everyone.

### Let a judge's run use any model it names

Simpler to set up. But a judge reads every compartment, and a model
nobody chose for judging would see it all.

### Overwrite a weight when the evidence is seen more often

One weight per claim and weigher. But a weight once shown would change
in place, and nothing would say what it was before.

### Change a verdict in place when a claim it rests on ends

No new submissions. But the wiki keeps every verdict as it was made, and
a reader could no longer tell what was decided, when, and why.

### Re-judge everything resting on a claim at once

One pass would finish a cascade. But a verdict judged before what it
rests on is judged again would be judged against claims about to end.
