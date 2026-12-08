"""Contract tests that budgets refuse model calls before they are asked (ADR 0164)."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest

from azathoth import api
from azathoth.budgets import Budget, BudgetExceededError
from azathoth.context import Context
from azathoth.persistence.repositories import open_repositories
from azathoth.providers import (
    DeterministicLanguageModel,
    LanguageModelRegistry,
    ModelPricing,
    ProviderModel,
)
from azathoth.strategies import StrategyOutcome
from azathoth.workflows import (
    WorkflowCandidate,
    WorkflowCandidateStep,
    WorkflowRetryPolicy,
    WorkflowRunner,
)
from tests.api.test_check import WORKFLOW_ID, StaticDirectory, document, fixed_to, identifier
from tests.api.test_embeddings import CLAIMS, EMBEDDER, instance_of
from tests.api.test_invoke import promote
from tests.api.test_restricted_runs import context_step
from tests.workflows.test_retry_runner import StubStrategy, create_candidate

PRICED = ProviderModel(
    provider="provider-a",
    model="example/priced",
    display_name="Priced",
    pricing=ModelPricing(input_usd_per_million_tokens=3.0, output_usd_per_million_tokens=15.0),
)
"""A model priced at $3 and $15 a million tokens: a call with the default allowance may cost
about six cents."""

SPENT = Budget(scope="day", limit_usd=0.0, set_at=datetime(2026, 12, 7, tzinfo=UTC))
"""A budget per day of nothing."""


@pytest.fixture
def served(
    location: str,
) -> Iterator[api.Azathoth]:
    """Return an instance asking a priced model, holding a workflow that asks it."""

    with api.Azathoth(
        open_repositories(location),
        directories=(StaticDirectory((PRICED,)),),
        language_models=LanguageModelRegistry(
            {
                identifier(PRICED): DeterministicLanguageModel(
                    provider=PRICED.provider, model=PRICED.model, response_text="Answered."
                )
            }
        ),
    ) as instance:
        instance.portfolio.add(identifier(PRICED))
        instance.workflows.import_document(document(context_step()))

        yield instance


def test_a_run_within_its_budget_asks_its_model_and_leaves_nothing_reserved(
    served: api.Azathoth,
    location: str,
) -> None:
    served.budgets.set("day", 1.0)
    served.budgets.set("run", 0.1)

    run = served.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 412"))

    assert run.result == "Answered."

    (call,) = open_repositories(location).model_spend.calls()

    assert call.ceiling_usd is not None and call.ceiling_usd < 0.1
    assert open_repositories(location).model_spend.reservations() == ()


def test_a_run_whose_call_would_cross_a_budget_fails_its_step_before_asking(
    served: api.Azathoth,
    location: str,
) -> None:
    served.budgets.set("run", 0.01)

    run = served.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 412"))
    detail = served.runs.get(run.run_id) if run.run_id is not None else None

    assert run.result is None
    assert detail is not None

    (step,) = detail.steps
    (failure,) = step.failures

    assert failure.exception_type == "BudgetExceededError"
    assert "would take spend past the budget per run of $0.01" in failure.message
    assert "Raise it with `azathoth budget set --per-run <USD>`" in failure.message
    assert open_repositories(location).model_spend.calls() == ()


def test_a_production_caller_is_told_which_budget_refused_it(
    served: api.Azathoth,
    location: str,
) -> None:
    served.workflows.import_document(document(context_step(fixed_to(identifier(PRICED)))))
    promote(location, WORKFLOW_ID)
    served.budgets.set("day", 0.01)

    refused = served.runs.invoke(WORKFLOW_ID, input="claim 412")

    assert refused.status == "failed"
    assert refused.error is not None
    assert "past the budget per day of $0.01" in refused.error.message

    served.budgets.clear("day")

    assert served.runs.invoke(WORKFLOW_ID, input="claim 412").status == "succeeded"


def test_an_embedding_past_a_budget_is_a_budget_exceeded_error(
    location: str,
) -> None:
    with instance_of(location) as instance:
        instance.budgets.set("day", 0.0)

        with pytest.raises(api.BudgetExceededError, match="per day of \\$0.00") as refused:
            instance.models.embed(EMBEDDER.identifier, CLAIMS)

    assert isinstance(refused.value, api.ConflictError)
    assert refused.value.code == "budget_exceeded"
    assert open_repositories(location).model_spend.calls() == ()


# A refused step is not retried


class Refused(StubStrategy):
    """A step whose every call a budget refuses."""

    def __init__(self) -> None:
        super().__init__()
        self.attempts = 0

    async def run(
        self,
        context: Context,
    ) -> StrategyOutcome:
        """Be refused."""

        self.attempts += 1

        raise BudgetExceededError("Refused.", budget=SPENT)


def test_a_step_a_budget_refused_is_not_retried() -> None:
    strategy = Refused()
    retried = create_candidate(retry_policy=WorkflowRetryPolicy(max_attempts=3))
    candidate = WorkflowCandidate(
        metadata=retried.metadata,
        steps=(
            WorkflowCandidateStep(
                id=retried.steps[0].id,
                strategy=strategy,
                retry_policy=WorkflowRetryPolicy(max_attempts=3),
            ),
        ),
    )

    run = asyncio.run(WorkflowRunner().run_recording_failures(candidate, Context()))

    (step,) = run.steps

    assert strategy.attempts == 1
    assert [attempt.failure.exception_type for attempt in step.attempts if attempt.failure] == [
        "BudgetExceededError"
    ]


# A run given a budget


def test_a_run_given_a_lower_budget_is_held_to_it(
    served: api.Azathoth,
    location: str,
) -> None:
    served.budgets.set("run", 1.0)

    within = served.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 412"), budget_usd=0.5)
    refused = served.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 413"), budget_usd=0.01)

    assert within.result == "Answered."
    assert refused.result is None
    assert refused.error is not None
    assert "past the budget this run was given of $0.01" in refused.error.message
    assert "Start the run again with a larger `--budget-usd`." in refused.error.message
    assert [call.run_id for call in open_repositories(location).model_spend.calls()] == [
        within.run_id
    ]


def test_a_run_may_not_be_given_more_than_the_budget_per_run(
    served: api.Azathoth,
    location: str,
) -> None:
    served.budgets.set("run", 0.1)

    with pytest.raises(api.InvalidArgumentError, match="may lower the budget per run of \\$0.10"):
        served.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 412"), budget_usd=0.2)

    with pytest.raises(api.InvalidArgumentError, match="0 or more"):
        served.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 412"), budget_usd=-1)

    assert open_repositories(location).runs.runs_for_workflow(WORKFLOW_ID) == ()


def test_readiness_says_which_budgets_are_spent(
    served: api.Azathoth,
) -> None:
    served.budgets.set("day", 0.0)
    served.budgets.set("month", 100.0)

    readiness = served.runs.readiness(document(context_step()))

    (spent,) = readiness.spent_budgets

    assert spent.startswith("The budget per day of $0.00 is spent: $0.00 spent")
    assert readiness.ready
