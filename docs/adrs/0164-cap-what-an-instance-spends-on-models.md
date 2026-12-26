# ADR 0164: Cap What an Instance Spends on Models

- Status: Accepted; amended by ADR 0175
- Date: 2026-12-07

## Context

Azathoth records what each step's model call cost, and `azathoth spend`
reports it (ADR 0132, ADR 0162). Nothing stopped a call. A loop that ran
longer than meant, a map over more items than meant, or a judge asked of
every case kept asking models until it finished, and its cost was known
only once it had been spent.

A run's record is kept only once the run finishes, so what a run still
running has spent was in no record. A judge's call and an embedding were in
no step's record at all.

1.8's agents will start runs without a person watching each one. An
operator needs to say how much the instance may spend, and have Azathoth
keep to it before a call is asked, not report it after.

## Decision

- **Every model call is written as it is answered.** A `SpendMeter` asks
  every language, decision and embedding model, and writes each call to
  the spend ledger, `model_spend`, the moment it is answered: the model
  asked and the one that answered, when, its tokens, its cost and basis,
  and, for a step's call, its workflow, run, step, attempt and the root
  run of its tree. A call that fails writes nothing. Nothing in the ledger
  is changed or removed. Every runtime the command line and the service
  API compose meters its models, a child's in its own process included,
  and the service API's embed asks through a meter.
- **The operator sets budgets.** `azathoth budget set` and `budgets.set`
  set one budget per run, per run of one workflow, per UTC day, per ISO
  week from Monday, or per calendar month, in US dollars, with who set it
  and when. A budget per run counts a run's whole tree. One naming a
  workflow holds that workflow's runs in place of the one naming none. On
  a remote, setting and clearing them is the new `set_budget` action,
  audited as `budget_set` and `budget_cleared`.
- **A call's cost is bounded before it is asked.** Its ceiling is its
  prompt's tokens at the input price in effect now, and the output
  allowance at the output price. No provider's tokenizer is held here, so
  every three ASCII characters, rounded up, and every other character are
  taken to be a token each, more than any tokenizer makes them. A reply's
  length cannot yet be capped, so the output allowance, 4,096 tokens until
  the operator sets it, stands in for it.
- **A call held to a budget is asked only when it fits.** A step's call is
  held to its tree's budget per run, then, like every call, to the budgets
  per day, week and month. It is asked only when what the budget's calls
  spent, what is reserved for calls being asked, and its ceiling fit
  within the budget together. What a call spent is its cost, or its
  ceiling when its cost is unknown. Its ceiling is reserved under the
  reservations table's lock, so two calls, in one process or many, never
  both take the last of a budget. Answered, the reservation becomes its
  cost; failed, it is released; held by a process that died, it expires
  after an hour.
- **A call that would cross a budget is refused before its model is
  asked**, with `BudgetExceededError`, naming the budget, what was spent
  and reserved, what the call may cost, and what would let it run:

  ```text
  Step <STEP_ID> asked nothing. Model <MODEL> may cost up to $0.0615, which would take spend past the budget per day of $5.00: $4.98 spent and $0.005 reserved today (UTC). Raise it with `azathoth budget set --per-day <USD>`, or wait until tomorrow.
  ```

  A step so refused is not retried, since it would be refused again. A
  judge so refused ends judging. A production caller is told the refusal,
  and the service API's embed raises `api.BudgetExceededError`.
- **Under a budget, a call whose cost cannot be told is refused.** A model
  with no price, or a prompt that shows an image or a document, whose
  tokens cannot be counted before it is sent, has no ceiling:

  ```text
  Step <STEP_ID> asked nothing. Model <MODEL> cannot be held to the budget per run: the model has no price, so what it may cost cannot be told before it is asked. Under a budget, only a call whose cost can be told is asked.
  ```

  A model priced at zero, such as one on your own hardware (ADR 0145), has
  a ceiling of $0.00 and runs under any budget.
- **A run may be given a lower budget, never a higher one.** `workflow run
  --budget-usd` and `runs.run(budget_usd=...)` give one run a budget below
  the operator's budget per run; one above it is refused before the run
  starts:

  ```text
  A run's budget may lower the budget per run of $0.10, but not raise it to $0.25.
  ```

  It is recorded in the root run's initial context, as a
  `workflow.run.budget` event, and travels down the tree in each child's
  lineage, as the run's label does, so a child in its own process is held
  to it too. While it is the lower, the tree is held to it:

  ```text
  Step <STEP_ID> asked nothing. Model <MODEL> may cost up to $0.0615, which would take spend past the budget this run was given of $0.05: $0.00 spent and $0.00 reserved in run <ROOT_RUN_ID>. Start the run again with a larger `--budget-usd`.
  ```
- **Readiness says when a budget is spent.** `runs.readiness` lists each
  budget per day, week or month already spent, as `spent_budgets`.
- **Budgets live in schema version 11**, in `model_spend`,
  `spend_reservations`, `budgets` and `budget_settings`.

This amends ADR 0104: a child's lineage carries the budget its root run
was given.

## Consequences

- An operator can cap what the instance spends, and a run that would
  overspend stops before the call that would do it, not after.
- Every call the instance makes is in the ledger as it is answered,
  finished runs or not, judges and embeddings included.
- A budget can refuse a call that would have cost less than it: the
  ceiling counts more tokens than any tokenizer makes, and the whole
  output allowance. Lowering the output allowance lets more calls fit;
  a reply longer than it costs more than its ceiling said.
- Under any budget, an unpriced model cannot run, and neither can a prompt
  that shows an image or a document. Give the model a price in the prices
  document (ADR 0146), or clear the budget, to run them.
- With no budget set, nothing is refused, and each call is one more write
  to the database.
- An agent's budget is not here. Agents arrive in 1.8 with their own
  budgets on this ledger and its reservations.
- A run's budget is given only to `workflow run` and `runs.run`. A
  production invocation, `workflow invoke` and a job request, is held to
  the operator's budget per run of its workflow; giving one a budget of
  its own changes the versioned job envelope, and is left for later.

## Alternatives Considered

### Count what a run spent from its record

The record exists only once the run finishes, so a run still running could
spend without limit, and a judge's call and an embedding are in no step's
record. The ledger is written as each call is answered.

### Ask first, and count what it cost after

Simpler, and exact. But a call that crosses a budget would already have
been paid for, and two calls asked at once could each take the last of it.
A ceiling reserved before the call keeps to the budget.

### Count tokens with each provider's tokenizer

Exact, but a tokenizer for every provider is a dependency for each, some
providers publish none, and a count a little low lets a call through that
crosses the budget. A count that is never low keeps to it.

### Let an unpriced model run under a budget

Every local model would run without the operator pricing it at zero. But
"unknown" would then count as free, and a hosted model whose price was
never observed could spend without limit. Pricing a local model at zero is
one line.

### Let a run raise the budget it is held to

Convenient for a long run. But the operator's budget is the operator's, and
anyone who may start a run could spend past it. A run may lower it.
