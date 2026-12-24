"""Spend as a ledger of model calls, each counted once (ADR 0132).

Each entry is one call: a step of a kept run that called a model, or one
call a judge made judging a run. A step that started child runs records its
own call's cost with every child's added in (ADR 0117); the ledger takes the
children's back out, and enters each child run for itself, so every dollar
is counted once, on the model that spent it. A tool's step calls no model,
so only its children are entered.

Each entry names the agent its run's tree acts for, when it acts for one,
so spend can be read agent by agent (ADR 0175).

Given what each model cost when, a ledger also prices each call that was
not billed again: its recorded tokens at the price in effect when it ran.
What the call recorded is kept as it was, beside the price then; a billed
cost is what the provider charged, and is never priced again.
"""

from collections.abc import Callable, Collection, Iterable, Mapping
from datetime import datetime
from typing import Literal, TypeAlias
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from azathoth.context import lineage_of, run_agent
from azathoth.costs import CostBasis
from azathoth.evaluation import judge_call_usages
from azathoth.providers import PriceInEffect, PriceSource, estimated_cost, with_effort
from azathoth.workflows.execution import WorkflowRun, WorkflowStepRun
from azathoth.workflows.run_children import RunChild
from azathoth.workflows.run_evaluation import WorkflowRunEvaluation

SpendSource = Literal["run", "production", "judging"]
"""Where a call was made: a kept run, a production invocation's run, or a judge."""

PriceAt: TypeAlias = Callable[[str, datetime], PriceInEffect | None]
"""What a model, `provider/model`, cost at a time, or None when nothing priced it then."""


class SpendEntry(BaseModel):
    """One model call: when, for which workflow and run, on what, and what it cost."""

    model_config = ConfigDict(frozen=True)

    at: datetime
    """When the call ended: its step's attempt, or its evaluation."""

    source: SpendSource
    workflow_id: UUID
    workflow_name: str
    run_id: UUID
    agent_id: UUID | None = None
    """The agent the run's tree acts for, or None (ADR 0175)."""

    provider: str | None
    model: str | None
    cost_usd: float | None = Field(ge=0.0)
    """What the call cost, or None when it is unpriced: unknown, never free."""

    cost_basis: CostBasis | None

    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    cached_prompt_tokens: int | None = Field(default=None, ge=0)
    cache_write_prompt_tokens: int | None = Field(default=None, ge=0)
    """The call's own tokens as it recorded them; None for what it did not record."""

    priced_usd: float | None = Field(default=None, ge=0.0)
    """What the call cost at the price in effect when it ran, its tokens priced again.

    None for a billed call, a call whose tokens are unknown, or one nothing
    priced then.
    """

    price_source: PriceSource | None = None
    """Who said the price `priced_usd` is at: the model's provider, or the prices document."""

    @property
    def unpriced(self) -> bool:
        """Return whether nothing is known of what the call cost."""

        return self.cost_usd is None


def run_agent_id(
    run: WorkflowRun,
) -> UUID | None:
    """Return the agent a kept run's tree acts for: its lineage's, else its own, else None."""

    lineage = lineage_of(run.initial_context)

    return lineage.agent_id if lineage is not None else run_agent(run.initial_context)


def run_cost(run: WorkflowRun) -> float | None:
    """Return what a run's executed steps cost, children included, or None if any is unknown.

    It is what the run's journal says it cost (ADR 0117): each executed
    step's recorded cost, summed.
    """

    total = 0.0

    for step in run.steps:
        if step.execution is None:
            continue

        metrics = step.execution.metrics

        if metrics is None or metrics.estimated_cost_usd is None:
            return None

        total += metrics.estimated_cost_usd

    return total


def _own_cost(
    run: WorkflowRun,
    step: WorkflowStepRun,
    cost: float | None,
    *,
    children: tuple[RunChild, ...],
    runs: Mapping[UUID, WorkflowRun],
) -> float | None:
    """Return a step's own cost: what it recorded, less what the children it started cost.

    A child no longer kept, or one whose cost is unknown, leaves the step's
    own cost unknown, since nothing says how much of it was the child's.
    """

    if cost is None:
        return None

    attempt = step.attempts[-1].attempt_number if step.attempts else 1
    started = [
        child
        for child in children
        if child.parent_run_id == run.id
        and child.parent_step_id == step.step_id
        and child.parent_attempt == attempt
    ]
    total = 0.0

    for child in started:
        child_run = runs.get(child.child_run_id)
        child_cost = None if child_run is None else run_cost(child_run)

        if child_cost is None:
            return None

        total += child_cost

    return max(0.0, cost - total)


def _run_entries(
    run: WorkflowRun,
    *,
    source: SpendSource,
    children: tuple[RunChild, ...],
    runs: Mapping[UUID, WorkflowRun],
) -> list[SpendEntry]:
    """Return one entry for each of a run's steps that called a model."""

    entries: list[SpendEntry] = []
    agent_id = run_agent_id(run)

    for step in run.steps:
        execution = step.execution

        if execution is None or execution.metrics is None:
            continue

        metrics = execution.metrics

        if metrics.provider is None and metrics.model is None:
            continue

        cost = _own_cost(run, step, metrics.estimated_cost_usd, children=children, runs=runs)

        entries.append(
            SpendEntry(
                at=execution.completed_at,
                source=source,
                workflow_id=run.workflow.id,
                workflow_name=run.workflow.name,
                run_id=run.id,
                agent_id=agent_id,
                provider=metrics.provider,
                model=(
                    None if metrics.model is None else with_effort(metrics.model, metrics.effort)
                ),
                cost_usd=cost,
                cost_basis=None if cost is None else metrics.known_cost_basis,
                prompt_tokens=metrics.prompt_tokens,
                completion_tokens=metrics.completion_tokens,
                cached_prompt_tokens=metrics.cached_prompt_tokens,
                cache_write_prompt_tokens=metrics.cache_write_prompt_tokens,
            )
        )

    return entries


def _judging_entries(
    evaluation: WorkflowRunEvaluation,
    run: WorkflowRun,
) -> list[SpendEntry]:
    """Return one entry for each judge call that replied, judging one run."""

    return [
        SpendEntry(
            at=evaluation.evaluated_at,
            source="judging",
            workflow_id=run.workflow.id,
            workflow_name=run.workflow.name,
            run_id=run.id,
            agent_id=run_agent_id(run),
            provider=usage.provider,
            model=usage.model,
            cost_usd=usage.cost_usd,
            cost_basis=usage.known_cost_basis,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            cached_prompt_tokens=usage.cached_prompt_tokens,
            cache_write_prompt_tokens=usage.cache_write_prompt_tokens,
        )
        for usage in judge_call_usages(evaluation.evaluation)
    ]


def priced_then(
    entry: SpendEntry,
    price_at: PriceAt,
) -> SpendEntry:
    """Return a call with its tokens priced at the price in effect when it ran.

    A billed call, a call whose model or tokens are unknown, and one nothing
    priced then are returned as they are.
    """

    if (
        entry.cost_basis == "billed"
        or entry.provider is None
        or entry.model is None
        or entry.prompt_tokens is None
        or entry.completion_tokens is None
    ):
        return entry

    price = price_at(f"{entry.provider}/{entry.model}", entry.at)

    if price is None:
        return entry

    try:
        cost = estimated_cost(
            price.pricing,
            prompt_tokens=entry.prompt_tokens,
            completion_tokens=entry.completion_tokens,
            cached_prompt_tokens=entry.cached_prompt_tokens or 0,
            cache_write_prompt_tokens=entry.cache_write_prompt_tokens or 0,
        )
    except ValueError:
        return entry

    return entry.model_copy(update={"priced_usd": cost, "price_source": price.source})


def spend_ledger(
    *,
    runs: Iterable[WorkflowRun],
    children_of: Callable[[UUID], tuple[RunChild, ...]],
    production_run_ids: Collection[UUID],
    evaluations: Iterable[WorkflowRunEvaluation],
    price_at: PriceAt | None = None,
) -> tuple[SpendEntry, ...]:
    """Return every model call the kept runs and their judges made, in the order they ended.

    A production invocation's run is `production`, any other kept run
    `run`, and a judge's call `judging`, on the workflow of the run it
    judged. A judge's call on a run no longer kept is left out, since
    nothing says whose it was. Calls that end in the same instant, as a
    coarse clock can read a child's and its parent's, are ordered deepest
    first, since a child ends before the step that started it.

    With `price_at`, each call not billed is priced again at the price in
    effect when it ran, as `priced_then` prices it.
    """

    kept = {run.id: run for run in runs}
    children = {run_id: children_of(run_id) for run_id in kept}
    depths = {child.child_run_id: child.depth for each in children.values() for child in each}
    entries: list[SpendEntry] = []

    for run in kept.values():
        entries.extend(
            _run_entries(
                run,
                source="production" if run.id in production_run_ids else "run",
                children=children[run.id],
                runs=kept,
            )
        )

    for evaluation in evaluations:
        judged = kept.get(evaluation.run_id)

        if judged is not None:
            entries.extend(_judging_entries(evaluation, judged))

    if price_at is not None:
        entries = [priced_then(entry, price_at) for entry in entries]

    return tuple(sorted(entries, key=lambda entry: (entry.at, -depths.get(entry.run_id, 0))))


__all__ = [
    "PriceAt",
    "SpendEntry",
    "SpendSource",
    "priced_then",
    "run_agent_id",
    "run_cost",
    "spend_ledger",
]
