"""The contract a call's recorded cost keeps however spend comes to be priced.

Each model call records what its reply said: its provider and model, its
tokens, what it cost and how that cost is known. A prompt step records it
in its metrics, and a judge call in its evaluation's evidence. Spend is the
ledger of those calls, each counted once on the model that spent it, with
billed and estimated dollars kept apart and an unpriced call counted,
never taken for free.

Pricing a call at the price in effect when it ran must leave all of this as
it is: what a call recorded is its evidence, and a billed cost is what its
provider charged.
"""

import asyncio
from datetime import UTC, datetime
from uuid import UUID

from azathoth.context import Context
from azathoth.costs import CostBasis
from azathoth.prompting import ContextPromptStrategy, PromptTemplate
from azathoth.providers import ModelResponse, Prompt
from azathoth.strategies import StrategyExecutionMetrics, StrategyMetadata
from azathoth.workflows import (
    SpendEntry,
    SpendTotals,
    WorkflowRun,
    WorkflowRunner,
    spend_report,
)
from tests.workflows.test_spend_ledger import (
    Calling,
    call,
    judged,
    ledger,
    one_run,
    ran,
    workflow,
)

SINCE = datetime(2026, 1, 1, tzinfo=UTC)

UNTIL = datetime(2027, 1, 1, tzinfo=UTC)


class Priced:
    """A model that replies with set tokens, at a set cost, known as it says."""

    def __init__(
        self,
        cost: float | None,
        basis: CostBasis | None,
    ) -> None:
        self._cost = cost
        self._basis = basis

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Reply."""

        del prompt

        return ModelResponse(
            text="Done.",
            provider="xai",
            model="grok-5",
            prompt_tokens=1_200,
            completion_tokens=300,
            total_tokens=1_500,
            latency_ms=40,
            estimated_cost_usd=self._cost,
            cost_basis=self._basis,
        )


def prompted(
    cost: float | None,
    basis: CostBasis | None,
) -> WorkflowRun:
    """Run one prompt step whose model replies at a cost."""

    strategy = ContextPromptStrategy(
        metadata=StrategyMetadata(
            id=UUID("c1620000-0000-4000-8000-000000000201"),
            name="ask",
            description="Ask.",
            version="1.0.0",
        ),
        template=PromptTemplate(text="Answer."),
        language_model=Priced(cost, basis),
    )

    return asyncio.run(
        WorkflowRunner().run_recording_failures(
            workflow(UUID(int=1), UUID(int=2), strategy, "asked"), Context()
        )
    )


def metrics_of(
    run: WorkflowRun,
) -> StrategyExecutionMetrics:
    """Return what a one-step run's call recorded."""

    execution = run.steps[0].execution

    assert execution is not None
    assert execution.metrics is not None

    return execution.metrics


# What a call records


def test_a_prompt_step_records_its_replys_model_tokens_and_cost() -> None:
    metrics = metrics_of(prompted(0.0042, "estimated"))

    assert (
        metrics.provider,
        metrics.model,
        metrics.prompt_tokens,
        metrics.completion_tokens,
        metrics.total_tokens,
        metrics.estimated_cost_usd,
        metrics.cost_basis,
    ) == ("xai", "grok-5", 1_200, 300, 1_500, 0.0042, "estimated")


def test_an_unpriced_reply_records_its_tokens_and_no_cost() -> None:
    metrics = metrics_of(prompted(None, None))

    assert (metrics.prompt_tokens, metrics.completion_tokens) == (1_200, 300)
    assert metrics.estimated_cost_usd is None
    assert metrics.cost_basis is None


def test_the_ledger_counts_what_each_call_recorded() -> None:
    run = prompted(0.0042, "estimated")

    (entry,) = ledger([run])

    assert (entry.provider, entry.model, entry.cost_usd, entry.cost_basis) == (
        "xai",
        "grok-5",
        0.0042,
        "estimated",
    )


# What spend comes to


def spent() -> tuple[SpendEntry, ...]:
    """Return the ledger of runs that spent every way a call can."""

    billed = one_run(Calling(0.25, provider="openrouter", model="acme/small", basis="billed"))
    estimated = prompted(0.0042, "estimated")
    unpriced = prompted(None, None)
    family, index = ran(Calling(0.5, basis="billed"), own=0.75, model="acme/large")

    return ledger(
        [billed, estimated, unpriced, *family],
        index,
        evaluations=(
            judged(
                billed,
                call("openrouter/acme/judge", 0.01, "billed"),
                call("xai/grok-5", 0.02, "estimated"),
                call("anthropic/claude-opus-5-5", None),
            ),
        ),
    )


def test_every_call_is_counted_once_as_it_recorded() -> None:
    entries = spent()

    assert sorted(
        (
            (entry.source, entry.provider, entry.model, entry.cost_usd, entry.cost_basis)
            for entry in entries
        ),
        key=str,
    ) == sorted(
        [
            ("run", "openrouter", "acme/small", 0.25, "billed"),
            ("run", "xai", "grok-5", 0.0042, "estimated"),
            ("run", "xai", "grok-5", None, None),
            ("run", "openrouter", "acme/small", 0.5, "billed"),
            ("run", "openrouter", "acme/large", 0.75, "billed"),
            ("judging", "openrouter", "acme/judge", 0.01, "billed"),
            ("judging", "xai", "grok-5", 0.02, "estimated"),
            ("judging", "anthropic", "claude-opus-5-5", None, None),
        ],
        key=str,
    )


def test_billed_and_estimated_dollars_are_kept_apart_and_unpriced_calls_counted() -> None:
    report = spend_report(spent(), since=SINCE, until=UNTIL, period="month")

    assert report.totals == SpendTotals(
        billed_usd=1.51,
        estimated_usd=0.0242,
        calls=8,
        unpriced_calls=2,
    )
