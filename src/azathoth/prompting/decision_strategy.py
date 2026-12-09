"""Decision strategies: typed questions about a rendered input (ADR 0150)."""

from azathoth.context import Context, active_step_lineage
from azathoth.prompting.allowance import require_allowed_model
from azathoth.prompting.exceptions import RestrictedInputRefusedError
from azathoth.prompting.models import ModelBinding, PromptTemplate
from azathoth.prompting.replay import decision_replay_key
from azathoth.providers import (
    DecisionModel,
    DecisionQuestion,
    DecisionRequest,
    ModelRequirements,
    PromptContentError,
    split_effort,
)
from azathoth.sensitivity import (
    RESTRICTED_REFUSAL_HINT,
    DataPolicy,
    may_receive,
    restricted_refusal,
)
from azathoth.strategies import (
    StrategyExecutionMetrics,
    StrategyMetadata,
    StrategyOutcome,
    StrategyResourceBinding,
)


class ContextDecisionStrategy:
    """Render an input from context and ask a decision model typed questions about it.

    The output is the answers, one JSON object keyed by question name; a
    refused question is answered `refused: true`, its other fields null, so
    the step's outputs still bind. `data_policy` is what the
    bound model's portfolio entry declares, or None for a model outside the
    portfolio; a step of a restricted run asks only a model declared to
    neither retain nor train on data (ADR 0123).
    """

    def __init__(
        self,
        *,
        metadata: StrategyMetadata,
        template: PromptTemplate,
        questions: tuple[DecisionQuestion, ...],
        decision_model: DecisionModel,
        model_requirements: ModelRequirements | None = None,
        model_binding: ModelBinding | None = None,
        data_policy: DataPolicy | None = None,
    ) -> None:
        self._metadata = metadata
        self._template = template
        self._questions = questions
        self._decision_model = decision_model
        self._model_requirements = model_requirements
        self._model_binding = model_binding
        self._data_policy = data_policy

    @property
    def metadata(self) -> StrategyMetadata:
        """Return stable identifying metadata for this strategy."""

        return self._metadata

    @property
    def template(self) -> PromptTemplate:
        """Return the template that renders the input."""

        return self._template

    @property
    def context_reads(self) -> frozenset[str]:
        """Return the event types the template reads from the run's context by name."""

        return self._template.context_reads

    @property
    def questions(self) -> tuple[DecisionQuestion, ...]:
        """Return the questions asked of the input."""

        return self._questions

    @property
    def model_requirements(self) -> ModelRequirements | None:
        """Return the requirements declared for the backing model."""

        return self._model_requirements

    @property
    def model_binding(self) -> ModelBinding | None:
        """Return the catalog model bound to this strategy."""

        return self._model_binding

    @property
    def data_policy(self) -> DataPolicy | None:
        """Return the bound model's declared data policy, or None outside the portfolio."""

        return self._data_policy

    async def run(self, context: Context) -> StrategyOutcome:
        """Render the input, ask every question of it, and return the answers.

        Raises:
            RestrictedInputRefusedError: The step's run is restricted, and the
                bound model may not receive restricted input; nothing is sent.
            ModelNotAllowedError: The step's run may not use the bound model
                (ADR 0168); nothing is sent.
            PromptContentError: The input shows content, which a decision
                step does not send; nothing is sent.
            ModelBindingMismatchError: The answers came from another model.
            ModelExecutionError: The decision model failed.
        """

        self._require_receivable_run()
        require_allowed_model(
            self._model_binding.identifier
            if self._model_binding is not None
            else self._metadata.name,
            decides=True,
        )

        request = self._request(context)
        response = await self._decision_model.decide(request)

        if self._model_binding is not None:
            self._model_binding.validate_response(response)

        return StrategyOutcome(
            output=response.answered(self._questions),
            resources=(
                (StrategyResourceBinding(kind="model", identifier=self._model_binding.identifier),)
                if self._model_binding is not None
                else ()
            ),
            metrics=StrategyExecutionMetrics(
                provider=response.provider,
                model=response.model,
                prompt_tokens=response.prompt_tokens,
                completion_tokens=response.completion_tokens,
                total_tokens=response.total_tokens,
                latency_ms=response.latency_ms,
                estimated_cost_usd=response.estimated_cost_usd,
                cost_basis=response.cost_basis,
                effort=(
                    None
                    if self._model_binding is None
                    else split_effort(self._model_binding.identifier)[1]
                ),
                replay_key=(
                    None
                    if self._model_binding is None
                    else decision_replay_key(model=self._model_binding.identifier, request=request)
                ),
            ),
        )

    def replay_key(self, context: Context) -> str | None:
        """Return the key the model's answers are kept under, or None with no model bound.

        See ADR 0153. It is the key of the questions the step would ask, of
        the input it would render.
        """

        if self._model_binding is None:
            return None

        return decision_replay_key(
            model=self._model_binding.identifier, request=self._request(context)
        )

    def _request(
        self,
        context: Context,
    ) -> DecisionRequest:
        """Render the input, and return the questions asked of it.

        Raises:
            PromptContentError: The input shows content, which a decision
                step does not send.
        """

        prompt = self._template.render(context, strategy_name=self._metadata.name)

        if prompt.parts:
            raise PromptContentError(
                f"Decision strategy {self._metadata.name!r} renders content into its input; "
                "a decision step asks its questions of text alone."
            )

        return DecisionRequest(text=prompt.text, questions=self._questions)

    def _require_receivable_run(
        self,
    ) -> None:
        """Refuse to send a restricted run's input to a model that may not receive it (ADR 0123)."""

        step = active_step_lineage()

        if step is None or may_receive(self._data_policy, step.sensitivity):
            return

        model = (
            self._model_binding.identifier
            if self._model_binding is not None
            else self._metadata.name
        )

        raise RestrictedInputRefusedError(
            f"Step {step.step.step_id} sent nothing. "
            f"{restricted_refusal(model, self._data_policy)} "
            f"{RESTRICTED_REFUSAL_HINT.format(model=model)}"
        )


__all__ = ["ContextDecisionStrategy"]
