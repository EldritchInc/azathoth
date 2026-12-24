"""Every model call goes through one meter, which writes it to the spend ledger (ADR 0164).

A runtime given a spend ledger wraps each model of its registry in a
metered model. Prompt steps, decision steps and judges are given those
models, and the service API's embeddings are asked of one, so every call
the instance makes is asked by its `SpendMeter`, which writes the call the
moment it is answered. A call that fails is written nowhere: no reply came,
so none says what it cost.

A step's call is written with the step current when it was asked (ADR
0104), so the ledger knows each call's run and the root run of its tree,
whether the run is a child in its parent's process or in its own.

Before it asks, the meter works out what the call may cost, its ceiling,
from the price `pricing` gives for the model asked, at the price in effect
now, and the output allowance `budgets` keeps (see `ceilings`). Each call is
written with its ceiling, so what calls cost can be told beside what they
were taken to be able to cost.

A call held to a budget is reserved at its ceiling before it is asked, and
refused with `BudgetExceededError` when its ceiling is unknown or would take
spend past the budget (see `enforcement`). The reservation is replaced by
the call when it is answered, and released when it fails.

Wrapping is idempotent: a model already metered is kept as it is, so a
registry handed from one runtime to another is metered once.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

from azathoth.budgets.caps import DEFAULT_OUTPUT_ALLOWANCE_TOKENS, BudgetRepository
from azathoth.budgets.ceilings import (
    CallCeiling,
    completion_ceiling,
    decision_ceiling,
    embedding_ceiling,
)
from azathoth.budgets.enforcement import (
    BudgetExceededError,
    crossing_refusal,
    holds,
    unknown_refusal,
)
from azathoth.budgets.spend import ModelSpendRepository, Reservation, SpendKind, SpentCall
from azathoth.context import active_step_lineage
from azathoth.costs import CostBasis
from azathoth.providers import (
    DecisionModel,
    DecisionRequest,
    DecisionResponse,
    EffortLanguageModel,
    EmbeddingModel,
    EmbeddingRequest,
    EmbeddingResponse,
    LanguageModel,
    LanguageModelRegistry,
    ModelCatalog,
    ModelEffort,
    ModelPricing,
    ModelResponse,
    Prompt,
    with_effort,
)

Pricing = Callable[[str], ModelPricing | None]
"""Returns the price in effect now of a model as it is asked for, or None when it has none."""


def _now() -> datetime:
    """Return the time now, in UTC."""

    return datetime.now(UTC)


def _unpriced(
    asked: str,
) -> ModelPricing | None:
    """Return no price for any model."""

    del asked

    return None


def catalog_pricing(
    catalog: ModelCatalog,
) -> Pricing:
    """Return the price a catalog gives each model, a variant at an effort its model's."""

    def pricing(
        asked: str,
    ) -> ModelPricing | None:
        model = catalog.get(asked)

        return None if model is None else model.pricing

    return pricing


class SpendMeter:
    """Ask every model this instance calls, and write each call to the spend ledger."""

    def __init__(
        self,
        spend: ModelSpendRepository,
        *,
        pricing: Pricing = _unpriced,
        budgets: BudgetRepository | None = None,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        """Write to `spend`, pricing each call by `pricing`, held to what `budgets` keeps.

        Without `budgets`, the output allowance is the default and no call is
        held to a budget.
        """

        self._spend = spend
        self._pricing = pricing
        self._budgets = budgets
        self._clock = clock

    @property
    def spend(
        self,
    ) -> ModelSpendRepository:
        """Return the ledger the meter writes to."""

        return self._spend

    def output_allowance(
        self,
    ) -> int:
        """Return the output tokens a call is taken to be able to cost, as they stand now."""

        if self._budgets is None:
            return DEFAULT_OUTPUT_ALLOWANCE_TOKENS

        return self._budgets.output_allowance().tokens

    def completion_ceiling(
        self,
        asked: str,
        prompt: Prompt,
    ) -> CallCeiling:
        """Return what completing a prompt on a model may cost, at its price now."""

        return completion_ceiling(prompt, self._pricing(asked), self.output_allowance())

    def decision_ceiling(
        self,
        asked: str,
        request: DecisionRequest,
    ) -> CallCeiling:
        """Return what a decision model answering a request may cost, at its price now."""

        return decision_ceiling(request, self._pricing(asked), self.output_allowance())

    def embedding_ceiling(
        self,
        asked: str,
        request: EmbeddingRequest,
    ) -> CallCeiling:
        """Return what embedding a request's texts may cost, at the model's price now."""

        return embedding_ceiling(request, self._pricing(asked))

    async def completion(
        self,
        asked: str,
        model: LanguageModel,
        prompt: Prompt,
    ) -> ModelResponse:
        """Ask a language model to complete a prompt, and write the call."""

        ceiling = self.completion_ceiling(asked, prompt)
        reservation = self._reserve(asked, ceiling)
        asked_at = self._clock()

        try:
            response = await model.complete(prompt)
        except BaseException:
            self._release(reservation)
            raise

        self._record(
            "completion",
            asked,
            asked_at,
            provider=response.provider,
            model=response.model,
            prompt_tokens=response.prompt_tokens,
            completion_tokens=response.completion_tokens,
            cost_usd=response.estimated_cost_usd,
            cost_basis=response.cost_basis,
            ceiling=ceiling,
            reservation=reservation,
        )

        return response

    async def decision(
        self,
        asked: str,
        model: DecisionModel,
        request: DecisionRequest,
    ) -> DecisionResponse:
        """Ask a decision model to answer its questions, and write the call."""

        ceiling = self.decision_ceiling(asked, request)
        reservation = self._reserve(asked, ceiling)
        asked_at = self._clock()

        try:
            response = await model.decide(request)
        except BaseException:
            self._release(reservation)
            raise

        self._record(
            "decision",
            asked,
            asked_at,
            provider=response.provider,
            model=response.model,
            prompt_tokens=response.prompt_tokens,
            completion_tokens=response.completion_tokens,
            cost_usd=response.estimated_cost_usd,
            cost_basis=response.cost_basis,
            ceiling=ceiling,
            reservation=reservation,
        )

        return response

    async def embedding(
        self,
        asked: str,
        model: EmbeddingModel,
        request: EmbeddingRequest,
    ) -> EmbeddingResponse:
        """Ask an embedding model to embed texts, and write the call."""

        ceiling = self.embedding_ceiling(asked, request)
        reservation = self._reserve(asked, ceiling)
        asked_at = self._clock()

        try:
            response = await model.embed(request)
        except BaseException:
            self._release(reservation)
            raise

        self._record(
            "embedding",
            asked,
            asked_at,
            provider=response.provider,
            model=response.model,
            prompt_tokens=response.prompt_tokens,
            completion_tokens=None,
            cost_usd=response.estimated_cost_usd,
            cost_basis=response.cost_basis,
            ceiling=ceiling,
            reservation=reservation,
        )

        return response

    def _reserve(
        self,
        asked: str,
        ceiling: CallCeiling,
    ) -> UUID | None:
        """Reserve a call's ceiling under every budget it is held to; None when none holds it.

        Raises:
            BudgetExceededError: The ceiling is unknown, or would take spend
                past a budget; nothing is reserved.
        """

        if self._budgets is None:
            return None

        budgets = self._budgets.budgets()

        if not budgets:
            return None

        step = active_step_lineage()
        now = self._clock()
        held = holds(budgets, step, now)

        if not held:
            return None

        if ceiling.cost_usd is None:
            raise BudgetExceededError(
                unknown_refusal(asked, ceiling, held[0], step), budget=held[0].budget
            )

        root = None if step is None else step.root.run_id
        reservation = Reservation.at(
            uuid4(),
            ceiling.cost_usd,
            root_run_id=root,
            now=now,
            agent_id=None if step is None else step.agent_id,
        )
        crossing = self._spend.reserve(reservation, held)

        if crossing is not None:
            raise BudgetExceededError(
                crossing_refusal(asked, ceiling, crossing, step, root),
                budget=crossing.budget,
            )

        return reservation.id

    def _release(
        self,
        reservation: UUID | None,
    ) -> None:
        """Release the reservation of a call that failed, if it had one."""

        if reservation is not None:
            self._spend.release(reservation)

    def _record(
        self,
        kind: SpendKind,
        asked: str,
        asked_at: datetime,
        *,
        provider: str,
        model: str,
        prompt_tokens: int | None,
        completion_tokens: int | None,
        cost_usd: float | None,
        cost_basis: CostBasis | None,
        ceiling: CallCeiling,
        reservation: UUID | None,
    ) -> None:
        """Write one answered call, its step and its ceiling, releasing its reservation."""

        step = active_step_lineage()

        self._spend.record(
            SpentCall(
                id=uuid4(),
                kind=kind,
                asked=asked,
                provider=provider,
                model=model,
                asked_at=asked_at,
                answered_at=max(self._clock(), asked_at),
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost_usd,
                cost_basis=cost_basis,
                workflow_id=None if step is None else step.step.workflow_id,
                run_id=None if step is None else step.step.run_id,
                step_id=None if step is None else step.step.step_id,
                attempt=None if step is None else step.step.attempt,
                root_run_id=None if step is None else step.root.run_id,
                agent_id=None if step is None else step.agent_id,
                ceiling_usd=ceiling.cost_usd,
            ),
            releasing=reservation,
        )


class MeteredLanguageModel:
    """A language model whose every completion is asked by a meter."""

    def __init__(
        self,
        model: LanguageModel,
        *,
        asked: str,
        meter: SpendMeter,
    ) -> None:
        self._model = model
        self._asked = asked
        self._meter = meter

    @property
    def asked(
        self,
    ) -> str:
        """Return the model as it is asked for."""

        return self._asked

    @property
    def model(
        self,
    ) -> LanguageModel:
        """Return the model the meter asks."""

        return self._model

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Complete a prompt through the meter."""

        return await self._meter.completion(self._asked, self._model, prompt)


class MeteredEffortLanguageModel(MeteredLanguageModel):
    """A metered language model that can be asked for an effort (ADR 0152)."""

    def __init__(
        self,
        model: EffortLanguageModel,
        *,
        asked: str,
        meter: SpendMeter,
    ) -> None:
        super().__init__(model, asked=asked, meter=meter)
        self._effort_model = model

    def at_effort(
        self,
        effort: ModelEffort,
    ) -> LanguageModel:
        """Return the model asked for an effort, metered as asked for it."""

        return MeteredLanguageModel(
            self._effort_model.at_effort(effort),
            asked=with_effort(self._asked, effort),
            meter=self._meter,
        )


class MeteredDecisionModel:
    """A decision model whose every decision is asked by a meter."""

    def __init__(
        self,
        model: DecisionModel,
        *,
        asked: str,
        meter: SpendMeter,
    ) -> None:
        self._model = model
        self._asked = asked
        self._meter = meter

    async def decide(
        self,
        request: DecisionRequest,
    ) -> DecisionResponse:
        """Answer the request's questions through the meter."""

        return await self._meter.decision(self._asked, self._model, request)


class MeteredEmbeddingModel:
    """An embedding model whose every embedding is asked by a meter."""

    def __init__(
        self,
        model: EmbeddingModel,
        *,
        asked: str,
        meter: SpendMeter,
    ) -> None:
        self._model = model
        self._asked = asked
        self._meter = meter

    async def embed(
        self,
        request: EmbeddingRequest,
    ) -> EmbeddingResponse:
        """Embed the request's texts through the meter."""

        return await self._meter.embedding(self._asked, self._model, request)


def metered_language_model(
    model: LanguageModel,
    *,
    asked: str,
    meter: SpendMeter,
) -> LanguageModel:
    """Return a language model asked through a meter, keeping one already metered."""

    if isinstance(model, MeteredLanguageModel):
        return model

    if isinstance(model, EffortLanguageModel):
        return MeteredEffortLanguageModel(model, asked=asked, meter=meter)

    return MeteredLanguageModel(model, asked=asked, meter=meter)


def metered_decision_model(
    model: DecisionModel,
    *,
    asked: str,
    meter: SpendMeter,
) -> DecisionModel:
    """Return a decision model asked through a meter, keeping one already metered."""

    if isinstance(model, MeteredDecisionModel):
        return model

    return MeteredDecisionModel(model, asked=asked, meter=meter)


def metered_embedding_model(
    model: EmbeddingModel,
    *,
    asked: str,
    meter: SpendMeter,
) -> EmbeddingModel:
    """Return an embedding model asked through a meter, keeping one already metered."""

    if isinstance(model, MeteredEmbeddingModel):
        return model

    return MeteredEmbeddingModel(model, asked=asked, meter=meter)


def metered_registry(
    registry: LanguageModelRegistry,
    meter: SpendMeter,
) -> LanguageModelRegistry:
    """Return a registry whose every model is asked through a meter, in the same order."""

    models: dict[str, LanguageModel] = {}
    decision_models: dict[str, DecisionModel] = {}
    embedding_models: dict[str, EmbeddingModel] = {}

    for identifier in registry.identifiers:
        model = registry.get(identifier)

        assert model is not None

        models[identifier] = metered_language_model(model, asked=identifier, meter=meter)

    for identifier in registry.decision_identifiers:
        decision_model = registry.get_decision(identifier)

        assert decision_model is not None

        decision_models[identifier] = metered_decision_model(
            decision_model, asked=identifier, meter=meter
        )

    for identifier in registry.embedding_identifiers:
        embedding_model = registry.get_embedding(identifier)

        assert embedding_model is not None

        embedding_models[identifier] = metered_embedding_model(
            embedding_model, asked=identifier, meter=meter
        )

    return LanguageModelRegistry(
        models,
        decision_models=decision_models,
        embedding_models=embedding_models,
    )


__all__ = [
    "MeteredDecisionModel",
    "MeteredEffortLanguageModel",
    "MeteredEmbeddingModel",
    "MeteredLanguageModel",
    "Pricing",
    "SpendMeter",
    "catalog_pricing",
    "metered_decision_model",
    "metered_embedding_model",
    "metered_language_model",
    "metered_registry",
]
