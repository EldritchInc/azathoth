"""Tests that every model call is asked through a meter that writes it to the ledger (ADR 0164)."""

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from azathoth.budgets import (
    InMemoryBudgetRepository,
    InMemoryModelSpendRepository,
    MeteredDecisionModel,
    MeteredEmbeddingModel,
    MeteredLanguageModel,
    SpendMeter,
    catalog_pricing,
    completion_ceiling,
    cost_at_most,
    metered_language_model,
    metered_registry,
)
from azathoth.context import LineageRun, LineageStep, StepLineage, running_step
from azathoth.evaluation import JudgeEntry, JudgeRotation
from azathoth.providers import (
    DecisionRequest,
    DeterministicDecisionModel,
    DeterministicEmbeddingModel,
    DeterministicLanguageModel,
    EmbeddingRequest,
    LanguageModelRegistry,
    ModelCatalog,
    ModelEffort,
    ModelExecutionError,
    ModelMetadata,
    ModelPortfolio,
    ModelPricing,
    ModelResponse,
    PredicateQuestion,
    Prompt,
)
from azathoth.runtime import AzathothRuntime
from azathoth.workflows import WorkflowCatalog

AT = datetime(2026, 12, 7, 17, 30, tzinfo=UTC)

ROOT = LineageRun(
    workflow_id=UUID("c1640000-0000-4000-8000-000000000201"),
    run_id=UUID("c1640000-0000-4000-8000-000000000202"),
)

STEP = StepLineage(
    step=LineageStep(
        workflow_id=UUID("c1640000-0000-4000-8000-000000000203"),
        run_id=UUID("c1640000-0000-4000-8000-000000000204"),
        step_id=UUID("c1640000-0000-4000-8000-000000000205"),
        attempt=2,
    ),
    depth=1,
    root=ROOT,
)


class Ticking:
    """A clock that moves a second each time it is read."""

    def __init__(self) -> None:
        self._now = AT

    def __call__(self) -> datetime:
        now = self._now
        self._now += timedelta(seconds=1)

        return now


class Priced:
    """A language model that replies at a cost, or fails."""

    def __init__(
        self,
        *,
        fails: bool = False,
    ) -> None:
        self._fails = fails
        self.asked = 0

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Reply, or fail."""

        del prompt
        self.asked += 1

        if self._fails:
            raise ModelExecutionError("The provider refused the request with status 503.")

        return ModelResponse(
            text="Done.",
            provider="openrouter",
            model="acme/small",
            prompt_tokens=1_200,
            completion_tokens=300,
            total_tokens=1_500,
            latency_ms=40,
            estimated_cost_usd=0.0042,
            cost_basis="billed",
        )


@pytest.fixture
def ledger() -> InMemoryModelSpendRepository:
    """Return an empty spend ledger."""

    return InMemoryModelSpendRepository()


@pytest.fixture
def meter(
    ledger: InMemoryModelSpendRepository,
) -> SpendMeter:
    """Return a meter writing to the ledger, on a clock that ticks a second a reading."""

    return SpendMeter(ledger, clock=Ticking())


@pytest.fixture
def inside_a_step() -> Iterator[None]:
    """Make a child run's step current."""

    with running_step(STEP):
        yield


# What the meter writes


def test_a_completion_is_written_as_it_was_answered(
    meter: SpendMeter,
    ledger: InMemoryModelSpendRepository,
) -> None:
    model = Priced()

    reply = asyncio.run(meter.completion("openrouter/acme/small@low", model, Prompt(text="Hi.")))

    (call,) = ledger.calls()

    assert reply.text == "Done."
    assert (call.kind, call.asked, call.provider, call.model) == (
        "completion",
        "openrouter/acme/small@low",
        "openrouter",
        "acme/small",
    )
    assert (call.asked_at, call.answered_at) == (AT, AT + timedelta(seconds=1))
    assert (call.prompt_tokens, call.completion_tokens) == (1_200, 300)
    assert (call.cost_usd, call.cost_basis) == (0.0042, "billed")
    assert (call.workflow_id, call.run_id, call.step_id, call.attempt, call.root_run_id) == (
        None,
        None,
        None,
        None,
        None,
    )


@pytest.mark.usefixtures("inside_a_step")
def test_a_steps_call_names_the_step_its_run_and_its_root(
    meter: SpendMeter,
    ledger: InMemoryModelSpendRepository,
) -> None:
    asyncio.run(meter.completion("openrouter/acme/small", Priced(), Prompt(text="Hi.")))

    (call,) = ledger.calls()

    assert (call.workflow_id, call.run_id, call.step_id, call.attempt, call.root_run_id) == (
        STEP.step.workflow_id,
        STEP.step.run_id,
        STEP.step.step_id,
        2,
        ROOT.run_id,
    )


def test_a_decision_is_written_as_a_decision(
    meter: SpendMeter,
    ledger: InMemoryModelSpendRepository,
) -> None:
    request = DecisionRequest(
        text="The screen arrived broken.",
        questions=(PredicateQuestion(name="damaged", instructions="Is it damaged?"),),
    )

    asyncio.run(
        meter.decision(
            "ai-gateway/typesafe-ai/jev",
            DeterministicDecisionModel(provider="ai-gateway", model="typesafe-ai/jev"),
            request,
        )
    )

    (call,) = ledger.calls()

    assert (call.kind, call.asked, call.model, call.cost_usd, call.cost_basis) == (
        "decision",
        "ai-gateway/typesafe-ai/jev",
        "typesafe-ai/jev",
        0.0,
        "billed",
    )


def test_an_embedding_is_written_with_its_prompt_tokens_alone(
    meter: SpendMeter,
    ledger: InMemoryModelSpendRepository,
) -> None:
    asyncio.run(
        meter.embedding(
            "provider-a/example/embedder",
            DeterministicEmbeddingModel(provider="provider-a", model="example/embedder"),
            EmbeddingRequest(texts=("Earth is round.",)),
        )
    )

    (call,) = ledger.calls()

    assert (call.kind, call.prompt_tokens, call.completion_tokens) == ("embedding", 3, None)


def test_a_call_that_fails_is_written_nowhere(
    meter: SpendMeter,
    ledger: InMemoryModelSpendRepository,
) -> None:
    with pytest.raises(ModelExecutionError):
        asyncio.run(meter.completion("openrouter/acme/small", Priced(fails=True), Prompt(text="")))

    assert ledger.calls() == ()


def test_each_call_is_written_once_however_often_a_model_is_asked(
    meter: SpendMeter,
    ledger: InMemoryModelSpendRepository,
) -> None:
    model = metered_language_model(Priced(), asked="openrouter/acme/small", meter=meter)

    for _ in range(3):
        asyncio.run(model.complete(Prompt(text="Hi.")))

    assert len({call.id for call in ledger.calls()}) == 3


# What a registry metered holds


def registry() -> LanguageModelRegistry:
    """Return a registry of a language, a decision and an embedding model."""

    return LanguageModelRegistry(
        {
            "provider-a/alpha": DeterministicLanguageModel(),
            "provider-a/beta": DeterministicLanguageModel(),
        },
        decision_models={"ai-gateway/typesafe-ai/jev": DeterministicDecisionModel()},
        embedding_models={"provider-a/example/embedder": DeterministicEmbeddingModel()},
    )


def test_a_metered_registry_holds_every_model_metered_in_its_order(
    meter: SpendMeter,
) -> None:
    metered = metered_registry(registry(), meter)

    assert metered.identifiers == ("provider-a/alpha", "provider-a/beta")
    assert all(
        isinstance(metered.get(model), MeteredLanguageModel) for model in metered.identifiers
    )
    assert isinstance(metered.get_decision("ai-gateway/typesafe-ai/jev"), MeteredDecisionModel)
    assert isinstance(metered.get_embedding("provider-a/example/embedder"), MeteredEmbeddingModel)


def test_a_model_is_metered_once_however_often_its_registry_is(
    meter: SpendMeter,
    ledger: InMemoryModelSpendRepository,
) -> None:
    once = metered_registry(registry(), meter)
    twice = metered_registry(once, SpendMeter(InMemoryModelSpendRepository()))

    assert twice.get("provider-a/alpha") is once.get("provider-a/alpha")
    assert twice.get_decision("ai-gateway/typesafe-ai/jev") is once.get_decision(
        "ai-gateway/typesafe-ai/jev"
    )

    model = twice.get("provider-a/alpha")

    assert model is not None

    asyncio.run(model.complete(Prompt(text="Hi.")))

    assert len(ledger.calls()) == 1


def test_a_variant_at_an_effort_is_written_as_asked_for(
    meter: SpendMeter,
    ledger: InMemoryModelSpendRepository,
) -> None:
    model = metered_registry(registry(), meter).get("provider-a/alpha@low")

    assert model is not None

    asyncio.run(model.complete(Prompt(text="Hi.")))

    (call,) = ledger.calls()

    assert call.asked == "provider-a/alpha@low"


# A runtime that keeps spend


def runtime(
    ledger: InMemoryModelSpendRepository | None,
) -> AzathothRuntime:
    """Return a runtime over the registry, keeping spend in the ledger if one is given."""

    return AzathothRuntime(
        workflows=WorkflowCatalog(),
        models=ModelCatalog(),
        portfolio=ModelPortfolio(),
        language_models=registry(),
        judges=JudgeRotation(entries=(JudgeEntry(provider="provider-a", model="alpha"),)),
        model_spend=ledger,
    )


def test_a_runtime_that_keeps_spend_asks_every_model_through_its_meter(
    ledger: InMemoryModelSpendRepository,
) -> None:
    metered = runtime(ledger).language_models

    assert all(
        isinstance(metered.get(model), MeteredLanguageModel) for model in metered.identifiers
    )

    model = metered.get("provider-a/beta")

    assert model is not None

    asyncio.run(model.complete(Prompt(text="Hi.")))

    assert [call.asked for call in ledger.calls()] == ["provider-a/beta"]


def test_a_runtime_that_keeps_no_spend_asks_its_models_as_given() -> None:
    plain = runtime(None).language_models

    assert isinstance(plain.get("provider-a/alpha"), DeterministicLanguageModel)


# What a call may cost


PRICE = ModelPricing(input_usd_per_million_tokens=3.0, output_usd_per_million_tokens=15.0)

PRICED = ModelMetadata(
    provider="provider-a",
    model="alpha",
    display_name="Alpha",
    pricing=PRICE,
    efforts=frozenset({ModelEffort.LOW}),
)


def test_a_call_is_written_with_what_it_may_cost_at_its_price(
    ledger: InMemoryModelSpendRepository,
) -> None:
    meter = SpendMeter(ledger, pricing=lambda asked: PRICE)

    asyncio.run(meter.completion("openrouter/acme/small", Priced(), Prompt(text="x" * 300)))

    (call,) = ledger.calls()

    assert call.ceiling_usd == pytest.approx(cost_at_most(100, 4_096, PRICE))
    assert meter.completion_ceiling("openrouter/acme/small", Prompt(text="x" * 300)) == (
        completion_ceiling(Prompt(text="x" * 300), PRICE, 4_096)
    )


def test_a_call_to_a_model_with_no_price_is_written_with_no_ceiling(
    meter: SpendMeter,
    ledger: InMemoryModelSpendRepository,
) -> None:
    asyncio.run(meter.completion("openrouter/acme/small", Priced(), Prompt(text="Hi.")))

    (call,) = ledger.calls()

    assert call.ceiling_usd is None
    assert call.cost_usd == 0.0042


def test_the_output_allowance_the_operator_sets_is_the_one_a_ceiling_takes(
    ledger: InMemoryModelSpendRepository,
) -> None:
    caps = InMemoryBudgetRepository()
    meter = SpendMeter(ledger, pricing=lambda asked: PRICE, budgets=caps)

    assert meter.output_allowance() == 4_096

    caps.set_output_allowance(1_000)

    assert meter.output_allowance() == 1_000
    assert meter.completion_ceiling("x", Prompt(text="Hi.")).output_tokens == 1_000
    assert meter.embedding_ceiling("x", EmbeddingRequest(texts=("Hi.",))).output_tokens == 0


def test_a_catalog_prices_each_model_and_its_variants_at_an_effort() -> None:
    pricing = catalog_pricing(ModelCatalog(models=(PRICED,)))

    assert pricing("provider-a/alpha") == PRICE
    assert pricing("provider-a/alpha@low") == PRICE
    assert pricing("provider-a/alpha@high") is None
    assert pricing("provider-a/unknown") is None


def test_a_runtime_meters_calls_at_its_catalogs_prices_and_its_allowance(
    ledger: InMemoryModelSpendRepository,
) -> None:
    caps = InMemoryBudgetRepository()
    caps.set_output_allowance(2_000)
    metered = AzathothRuntime(
        workflows=WorkflowCatalog(),
        models=ModelCatalog(models=(PRICED,)),
        portfolio=ModelPortfolio(),
        language_models=registry(),
        model_spend=ledger,
        budgets=caps,
    ).language_models

    for asked in ("provider-a/alpha@low", "provider-a/beta"):
        model = metered.get(asked)

        assert model is not None

        asyncio.run(model.complete(Prompt(text="x" * 30)))

    priced, unpriced = ledger.calls()

    assert priced.ceiling_usd == pytest.approx(cost_at_most(10, 2_000, PRICE))
    assert unpriced.ceiling_usd is None
