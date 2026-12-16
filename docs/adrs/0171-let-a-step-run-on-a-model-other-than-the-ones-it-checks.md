# ADR 0171: Let a Step Run on a Model Other Than the Ones It Checks

- Status: Accepted
- Date: 2026-12-15

## Context

A check is worth little when it runs on the model whose work it checks. A
second judge, a verifier or a critic on the same model tends to share the
first one's blind spots, and agree with it for the same reasons it was
wrong. A wiki judge that checks its own draft verdict is the first case in
the engine (ADR 0169), and workflows in `azathoth-workflows` will have more.

Nothing said so. Each step chose its model alone: candidate generation took
each step's first model it may use, production each step's first
executable approved model (ADR 0063), and optimization substituted each
step's model by a cheaper one without looking at the others. Two steps on
portfolio selections ran on the same model whenever the portfolio's first
model fit both.

The rule belongs to the workflow, so it travels with it, and every place
that chooses a model must keep it. Effort is a variant of one model (ADR
0152), so the same model asked for at another effort is the same model.
The same model served by two providers has no identity the catalog knows.

## Decision

- **A step names the steps whose model it must never run on.**
  `WorkflowStepSpecification.distinct_from` names steps of its workflow.
  Distinctness holds both ways: neither step runs on the other's model,
  whichever named the other, and `WorkflowSpecification.distinct_steps`
  names every step a step must differ from. Only a step that asks a model
  names any. A step naming none serializes without the field, so existing
  documents and their content digests are unchanged.
- **The same model is the same `provider/model`, whatever effort.**
  `same_model` compares identifiers without their effort. The same model
  served by another provider is another model.
- **A workflow that cannot keep it is refused at import.** A step naming
  itself or one step twice, a tool step naming any, a step naming one the
  workflow does not have or one that runs a tool, and two steps that must
  differ naming the same fixed model are each refused, saying which steps
  and which model.
- **A model of its own is chosen for each such step.** `choose_distinct`
  takes each step's options in the order it prefers them. A step with no
  step to differ from takes its first, as before. The others are chosen in
  the workflow's order, each taking its first option whose model no step it
  must differ from took; when that leaves a later step none, the earlier
  step takes its next. A workflow whose first options already differ runs
  on them. `usable_models` says what each could use when no choice works.
- **Every choice of a model keeps it.** Candidate generation chooses so
  for runs, resumes, benchmarks, experiments and child workflows in
  process, keeping the order a restricted run prefers (ADR 0123), and fails
  with a `WorkflowGenerationError` when it cannot. A step tried alone has
  no step to differ from. Production chooses so among each step's
  executable approved models, `resolve_production_choices`, and an
  invocation that cannot fails with the stable code `no_distinct_model`.
  Optimization never proposes substituting a step by a model a step it
  must differ from runs on.
- **A wiki role names only a workflow its models can keep apart.**
  `wiki.set_workflow` refuses a workflow whose steps that must differ cannot
  each run on a model of their own from the role's models, so a judge that
  checks its draft names at least two judge models. Its runs, production
  runs held to those models, keep the steps apart.
- **A run says what each step passed over.** A step that ran on a model
  other than its first keeps, in `passed_over`, the models it preferred,
  on its candidate step and its step run. `RunStepDetail` carries it, and
  `run show` names it after the model. A step that passed over none
  records none.
- **The command line shows it.** `workflow show` and `workflow production`
  name, under each step, the steps it must differ from, and `workflow
  export` keeps them.

This amends ADR 0063: a production step never runs on the model of a step
it must differ from, even when that model is its primary. It amends ADR
0169: a role's models must be able to keep its workflow's steps apart.

## Consequences

- A workflow with a check needs at least as many models as it has steps
  that must each differ. A portfolio of one model runs none of them, and
  says why rather than running a check on the model it checks.
- A step may run on a model it prefers less, costing more or answering
  slower, and its run says which models it passed over and why.
- The same model served by two providers is two models, so a workflow can
  run a check on the same weights through another provider. The ADR
  accepts that until the catalog knows which models are the same.
- The choice backtracks, so a workflow with many steps that must differ
  and many options each can take longer to choose. Workflows have a few
  such steps; a limit comes when one does not.
- The editor in `azathoth-ui` shows and edits `distinct_from` in 1.8.

## Alternatives Considered

### Pick distinct models at random

Simpler, and spreads load. But two runs of one workflow would run on
different models for no reason a reader could see, and benchmarks and
replays would no longer compare like with like.

### Name the models a step may not use

Direct. But a workflow on portfolio selections does not know its models
when it is written, and a list of models goes stale as the portfolio
changes. Naming steps says what is meant.

### Treat the same model from two providers as one

Closer to what a check needs. But the catalog has no shared identity
across providers, and matching names after the provider would guess, and
sometimes guess wrong.

### Fail a run that would put two steps on one model

No choosing at all. But most workflows that need a check can run one
with the models they have, and refusing them would push every author to
pin fixed models by hand.
