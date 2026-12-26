# Budgets

`azathoth.budgets` keeps what this instance spends on models, call by call,
and the caps its operator sets on that
([ADR 0164](../../../docs/adrs/0164-cap-what-an-instance-spends-on-models.md)).

```python
from azathoth.budgets import SpendMeter, SpentCall, metered_registry
```

# The Spend Ledger

A run's record is kept only once the run finishes, so the calls of a run
still running are in no record yet. The spend ledger is written as each
call is answered, so it holds every call the instance made, finished runs
or not:

```text
SpentCall
├── id
├── kind             completion, decision or embedding
├── asked            the model as asked for, such as openrouter/acme/small@low
├── provider, model  what answered
├── asked_at, answered_at
├── prompt_tokens, completion_tokens
├── cost_usd         None when unknown: unknown is never free
├── cost_basis       billed or estimated (ADR 0132)
├── workflow_id, run_id, step_id, attempt, root_run_id
│                    a step's call names them all; any other call none
├── agent_id         the agent a step's tree acts for, if any (ADR 0175)
└── ceiling_usd      what it was taken to be able to cost before it was asked
```

A `ModelSpendRepository` (in memory, SQLite, or the SQL database
`Repositories.model_spend` opens) keeps the calls in `model_spend`, a table
of schema version 11. `calls(since=..., until=..., root_run_id=...,
agent_id=...)` reads those answered from `since` until `until`, oldest
first, of one run's tree when given its root, and of the trees acting for
one agent when given the agent. Nothing in the ledger is changed or removed.

# The Meter

Every model call is asked by a `SpendMeter`, which writes it the moment it
is answered. A call that fails is written nowhere: no reply came, so none
says what it cost.

`metered_registry(registry, meter)` returns a registry whose every model,
language, decision and embedding, is asked through the meter, in the same
order. A model already metered is kept as it is, so a registry handed from
one runtime to another is metered once. A variant at an effort is written
as it was asked for, `provider/model@low`.

`AzathothRuntime(model_spend=...)` meters its registry, so prompt steps,
decision steps and judges ask through the meter; the command line and the
service API compose every runtime with their database's ledger, a child
run's in its own process included. The service API's `models.embed` asks
through a meter too.

A step's call is written with the step current when it was asked, so the
ledger knows each call's run and the root run of its tree (ADR 0104). A
judge's call and an embedding are asked outside any step.

# What a Call May Cost

Before it asks, the meter works out a call's `CallCeiling`: its prompt's
tokens at the input price, and the output allowance at the output price, at
the price in effect now, which a runtime reads from its catalog
(`catalog_pricing`). A reply's length cannot yet be capped, so the allowance
stands in for it; a reply longer than the allowance costs more than its
ceiling said.

No provider's tokenizer is held here, so tokens are taken to be more than
any tokenizer makes them:

```text
ASCII              a token every three characters, rounded up
any other          a token every character
a completion       its text, and the output allowance
a decision         its request as JSON, and the output allowance
an embedding       every text, and no output
```

A ceiling is unknown, and says why, when the model has no price, or when
the prompt shows content, an image or a document, whose tokens cannot be
counted before it is sent. Unknown is never free.

# Caps on Spend

A `Budget` caps what the instance spends, and is kept with who set it and
when:

```text
Budget
├── scope        run, day, week or month
├── workflow_id  a budget per run's workflow, or None for every other run
├── agent_id     a budget per day, week or month's agent, or None for the instance
├── limit_usd    0 or more, finite
├── author
└── set_at
```

A budget per run caps everything one run's tree spends: the run, and every
child it starts. One that names a workflow caps that workflow's runs in
place of the one that names none. A budget per day, week or month caps
everything the instance spends in that UTC calendar period, a week starting
on Monday; one that names an agent caps what the runs acting for that agent
spend in it, beside the instance's, and stands after the agent is ended
([ADR 0175](../../../docs/adrs/0175-keep-agents-working.md)). Setting a budget again replaces it.

The `OutputAllowance` is the number of output tokens a call is taken to be
able to cost before it is asked, since a reply's length cannot yet be
capped: `DEFAULT_OUTPUT_ALLOWANCE_TOKENS`, 4,096, until the operator sets it.

A `BudgetRepository` (in memory, SQLite, or the SQL database
`Repositories.budgets` opens) keeps budgets in `budgets` and the allowance
in `budget_settings`, tables of schema version 11. `azathoth budget` and the
service API's `budgets` show and set them.

# Held to a Budget

A call is held to every budget that applies to it, in this order:

```text
per run     a step's call: the budget per run naming its root's workflow,
            else the one naming none, counting the calls of its run's tree
per day     every call: the calls answered in the UTC calendar day now
per week    every call: the ISO week now, from Monday
per month   every call: the calendar month now
per agent   a step's call whose tree acts for an agent: that agent's budgets per
            day, week and month, counting the calls of its trees alone
```

A reservation names the agent its call's tree acts for, so a call held to
an agent's budget counts only what is reserved for that agent's calls.

A call held to no budget is asked whatever it may cost. One held to a
budget is asked only when its ceiling is known, and what the budget's calls
spent, what is reserved for calls being asked, and the ceiling fit within
it together. What a call spent is its cost, or, when that is unknown, its
ceiling. Otherwise the call is refused before its model is asked, with
`BudgetExceededError`, naming the first budget it would cross:

```text
Step <STEP_ID> asked nothing. Model <MODEL> may cost up to $0.0615, which would take spend past the budget per day of $5.00: $4.98 spent and $0.005 reserved today (UTC). Raise it with `azathoth budget set --per-day <USD>`, or wait until tomorrow.
```

The call's ceiling is reserved in `spend_reservations` in one transaction
that takes the table's lock, so two calls, in one process or many, never
both take the last of a budget. A call answered replaces its reservation
with what it cost, in one transaction; a call that fails releases it. A
reservation a process never released, because it died, expires after
`RESERVATION_SECONDS`, an hour.

A step a budget refused is not retried, since it would be refused again. A
judge a budget refused ends judging, and no other judge is asked. A
production caller is told the refusal, and the service API's embed raises
`api.BudgetExceededError`.

# A Run's Own Budget

A run may be started with a budget below the operator's budget per run,
`workflow run --budget-usd` or `runs.run(budget_usd=...)`; one above it is
refused before the run starts (`lowering_refusal`). It is recorded in the
root run's initial context as a `workflow.run.budget` event, and travels
down the tree in each child's lineage, as the run's label does, so a child
in its own process is held to it too. While it is the lower, the tree is
held to it in place of the operator's, and a call past it is told to start
the run again with a larger budget.

`spent_budgets` says each budget per day, week or month already spent;
readiness reports them, since a step that asks a priced model is refused
under one until its period ends.
