"""Context-aware language-model-backed strategies."""

import asyncio
from typing import cast

from pydantic import JsonValue

from azathoth.citations import SegmentedText
from azathoth.context import Context, active_step_lineage
from azathoth.inputs import PDF_MEDIA_TYPE
from azathoth.prompting.allowance import require_allowed_model
from azathoth.prompting.citations import (
    CitationPolicy,
    CitedSource,
    check_citations,
    check_native_citations,
)
from azathoth.prompting.exceptions import RestrictedInputRefusedError
from azathoth.prompting.execution import execute_prompt_response
from azathoth.prompting.models import ModelBinding, PromptTemplate
from azathoth.prompting.output_format import PromptOutputFormat
from azathoth.prompting.replay import prompt_replay_key
from azathoth.providers import (
    CONTENT_MODALITIES,
    LanguageModel,
    ModelModality,
    ModelRequirements,
    Prompt,
    PromptContentError,
)
from azathoth.sensitivity import (
    RESTRICTED_REFUSAL_HINT,
    DataPolicy,
    may_receive,
    restricted_refusal,
)
from azathoth.strategies import (
    StrategyMetadata,
    StrategyOutcome,
)
from azathoth.tools.content import active_tool_content, received_origin


class ContextPromptStrategy:
    """Render a prompt from context and execute it with a language model.

    `data_policy` is what the bound model's portfolio entry declares its
    provider does with data, or None for a model outside the portfolio. A
    step of a restricted run sends its prompt only to a model declared to
    neither retain nor train on data (ADR 0123).
    """

    def __init__(
        self,
        *,
        metadata: StrategyMetadata,
        template: PromptTemplate,
        language_model: LanguageModel,
        model_requirements: ModelRequirements | None = None,
        model_binding: ModelBinding | None = None,
        output_format: PromptOutputFormat = PromptOutputFormat.TEXT,
        model_input_modalities: frozenset[ModelModality] | None = None,
        citations: CitationPolicy | None = None,
        data_policy: DataPolicy | None = None,
    ) -> None:
        self._metadata = metadata
        self._template = template
        self._language_model = language_model
        self._model_requirements = model_requirements
        self._model_binding = model_binding
        self._output_format = output_format
        self._model_input_modalities = model_input_modalities
        self._citations = citations
        self._data_policy = data_policy

    @property
    def metadata(self) -> StrategyMetadata:
        """Return stable identifying metadata for this strategy."""

        return self._metadata

    @property
    def template(self) -> PromptTemplate:
        """Return the context-aware prompt template."""

        return self._template

    @property
    def context_reads(self) -> frozenset[str]:
        """Return the event types the template reads from the run's context by name."""

        return self._template.context_reads

    @property
    def model_requirements(self) -> ModelRequirements | None:
        """Return the requirements declared for the backing model."""

        return self._model_requirements

    @property
    def model_binding(self) -> ModelBinding | None:
        """Return the catalog model bound to this strategy."""

        return self._model_binding

    @property
    def output_format(self) -> PromptOutputFormat:
        """Return how the model's reply becomes this strategy's output."""

        return self._output_format

    @property
    def model_input_modalities(self) -> frozenset[ModelModality] | None:
        """Return the input modalities the bound model's catalog entry says it takes."""

        return self._model_input_modalities

    @property
    def citations(self) -> CitationPolicy | None:
        """Return how the step treats what its reply cites, when it is a cited step."""

        return self._citations

    @property
    def data_policy(self) -> DataPolicy | None:
        """Return the bound model's declared data policy, or None outside the portfolio."""

        return self._data_policy

    async def run(self, context: Context) -> StrategyOutcome:
        """Render and execute the prompt against the supplied context.

        A cited step's reply has every citation checked and replaced by its
        check, and the checks kept and recorded as a resource (ADR 0116).

        Raises:
            RestrictedInputRefusedError: The step's run is restricted, and the
                bound model may not receive restricted input; nothing is sent.
            ModelNotAllowedError: The step's run may not use the bound model
                (ADR 0168); nothing is sent.
            PromptContentError: The prompt shows content of a modality the
                bound model does not take; the model is not called. Or a cited
                step's run has no content store to keep its checks in.
            CitationCheckError: A cited step's reply cites a source its prompt
                did not show, or, under `fail`, what the source does not hold.
        """

        self._require_receivable_run()
        require_allowed_model(self._model_name(), decides=False)

        prompt, shown = self._rendered(context)
        self._require_readable_content(prompt)
        native = self._citations is not None and self._citations.native
        documents: list[str] = []

        if native:
            documents = self._require_extractions_of_documents(prompt, shown)

        outcome, response = await execute_prompt_response(
            prompt=prompt,
            language_model=self._language_model,
            model_binding=self._model_binding,
            output_format=self._output_format,
            strategy_name=self._metadata.name,
        )

        if self._citations is None:
            return outcome

        access = active_tool_content()
        step = active_step_lineage()

        if access is None or step is None:
            raise PromptContentError(
                f"Prompt strategy {self._metadata.name!r} checks citations, which this run "
                "cannot keep: it has no content store."
            )

        sources = {
            variable: CitedSource(
                segmented=segmented,
                origin=received_origin(
                    segmented.source_digest,
                    step.step.run_id,
                    initial_context=access.initial_context,
                ),
            )
            for variable, segmented in shown.items()
        }
        output: JsonValue

        if native:
            checks, record = await asyncio.to_thread(
                check_native_citations,
                response.citations,
                documents=documents,
                sources=sources,
                policy=self._citations,
                store=access.store,
                strategy_name=self._metadata.name,
            )
            output = {"text": outcome.output, "citations": cast(list[JsonValue], checks)}
        else:
            output, record = await asyncio.to_thread(
                check_citations,
                outcome.output,
                sources=sources,
                policy=self._citations,
                store=access.store,
                strategy_name=self._metadata.name,
            )

        return outcome.model_copy(
            update={"output": output, "resources": (*outcome.resources, record)},
        )

    def replay_key(self, context: Context) -> str | None:
        """Return the key the model's answer is kept under, or None with no model bound.

        It is the key of the prompt the step would send, as it would send it
        (ADR 0153).
        """

        if self._model_binding is None:
            return None

        prompt, _ = self._rendered(context)

        return prompt_replay_key(
            model=self._model_binding.identifier,
            prompt=prompt,
            output_format=self._output_format,
        )

    def _rendered(
        self,
        context: Context,
    ) -> tuple[Prompt, dict[str, SegmentedText]]:
        """Return the prompt the step sends, and the extractions it shows by variable.

        A step that asks for the provider's own citations says so in its prompt.
        """

        prompt, shown = self._template.render_with_sources(
            context,
            strategy_name=self._metadata.name,
        )

        if self._citations is not None and self._citations.native:
            prompt = prompt.model_copy(update={"native_citations": True})

        return prompt, shown

    def _model_name(
        self,
    ) -> str:
        """Return the model this step asks, or the strategy's name when it is bound to none."""

        return (
            self._model_binding.identifier
            if self._model_binding is not None
            else self._metadata.name
        )

    def _require_receivable_run(
        self,
    ) -> None:
        """Refuse to send a restricted run's prompt to a model that may not receive it (ADR 0123).

        The label is the running step's, from its lineage: the most sensitive
        of its run's input and its parent run's.
        """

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

    def _require_extractions_of_documents(
        self,
        prompt: Prompt,
        shown: dict[str, SegmentedText],
    ) -> list[str]:
        """Return the digests of the documents a natively cited prompt shows, in order.

        Raises:
            PromptContentError: A document the prompt shows has no extraction
                the prompt also shows, to check its citations against.
        """

        documents = [
            content.digest for content in prompt.contents() if content.media_type == PDF_MEDIA_TYPE
        ]
        extracted = {segmented.source_digest for segmented in shown.values()}

        for digest in documents:
            if digest not in extracted:
                raise PromptContentError(
                    f"Prompt strategy {self._metadata.name!r} asks for native citations of "
                    f"content {digest}, but shows no extraction of it to check them against."
                )

        return documents

    def _require_readable_content(
        self,
        prompt: Prompt,
    ) -> None:
        """Refuse content the bound model's catalog entry says it cannot read (ADR 0115)."""

        if self._model_input_modalities is None or self._model_binding is None:
            return

        for content in prompt.contents():
            modality = CONTENT_MODALITIES[content.media_type]

            if modality not in self._model_input_modalities:
                raise PromptContentError(
                    f"Prompt strategy {self._metadata.name!r} shows content {content.digest} "
                    f"as {content.media_type}, but model {self._model_binding.identifier} "
                    f"does not take {modality} input."
                )
