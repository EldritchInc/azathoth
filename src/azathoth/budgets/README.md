# Budgets

`azathoth.budgets` keeps what this instance spends on models, call by call
(ADR 0164).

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
└── workflow_id, run_id, step_id, attempt, root_run_id
                     a step's call names them all; any other call none
```

A `ModelSpendRepository` (in memory, SQLite, or the SQL database
`Repositories.model_spend` opens) keeps the calls in `model_spend`, a table
of schema version 11. `calls(since=..., until=..., root_run_id=...)` reads
those answered from `since` until `until`, oldest first, of one run's tree
when given its root. Nothing in the ledger is changed or removed.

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
