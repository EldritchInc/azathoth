"""Domain models for rendering prompts from structured context."""

import json
import re
import secrets
import string

from pydantic import BaseModel, ConfigDict, Field

from azathoth.citations import SegmentedText, extraction_handle_from_value
from azathoth.context import Context
from azathoth.inputs import ContentRef, content_ref_from_value
from azathoth.prompting.content import extraction_source, kept_extraction
from azathoth.prompting.exceptions import (
    ModelBindingMismatchError,
    PromptBindingEventNotFoundError,
    PromptBindingFieldNotFoundError,
    PromptBindingInputNotFoundError,
)
from azathoth.providers import (
    ContentPart,
    DecisionResponse,
    ModelResponse,
    Prompt,
    PromptPart,
    TextPart,
    split_effort,
)


class ModelBinding(BaseModel):
    """Identify the catalog model bound to an executable prompt strategy."""

    model_config = ConfigDict(frozen=True)

    identifier: str = Field(min_length=1)

    def validate_response(
        self,
        response: ModelResponse | DecisionResponse,
    ) -> None:
        """Ensure a model's response, or a decision model's, came from the configured model.

        A provider answers as the model, whatever effort it was asked for,
        so a variant's response is the model's (ADR 0152).
        """

        reported_identifier = f"{response.provider}/{response.model}"

        if reported_identifier not in {self.identifier, split_effort(self.identifier)[0]}:
            raise ModelBindingMismatchError(
                "Model response identifier "
                f"{reported_identifier!r} does not match configured "
                f"binding {self.identifier!r}."
            )


WORKFLOW_INPUT_BOUND_EVENT_TYPE = "workflow.input.bound"
"""The event a workflow runner records for each value bound to a step input."""

MEMORY_READ_EVENT_TYPE = "memory.read"
"""The event a workflow runner records for each read of memory a step declares (ADR 0172).

Its payload names the `variable` the read fills and holds the `text` it
fills it with.
"""


def template_variables(
    text: str,
) -> frozenset[str]:
    """Return the names of the variables a template's text uses, as `str.format_map` reads them."""

    return frozenset(
        re.split(r"[.\[]", field, maxsplit=1)[0]
        for _, field, _, _ in string.Formatter().parse(text)
        if field
    )


def _read_into(
    context: Context,
    variable: str,
) -> str | None:
    """Return the text the latest memory read into a variable filled it with, if one did."""

    for event in reversed(context.by_type(MEMORY_READ_EVENT_TYPE)):
        if event.payload.get("variable") == variable:
            text = event.payload.get("text")

            return text if isinstance(text, str) else None

    return None


class PromptBinding(BaseModel):
    """Bind one prompt variable to a field in the latest matching event."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    variable_name: str = Field(min_length=1)
    event_type: str = Field(min_length=1)
    field_name: str = Field(min_length=1)


class PromptInputBinding(BaseModel):
    """Bind one prompt variable to a workflow step input by the input's name.

    The variable takes the value of the latest bound input with that name.
    The workflow runner binds a step's own inputs last, so an earlier step's
    input of the same name never wins.
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    variable_name: str = Field(min_length=1)
    input_name: str = Field(min_length=1)


def render_prompt_value(
    value: object,
) -> str:
    """Return the text one bound value contributes to a prompt.

    Strings are inserted unchanged. Every other value is rendered as compact
    JSON with non-ASCII characters kept, so structured values reach the model
    as JSON rather than as Python representations.
    """

    if isinstance(value, str):
        return value

    return json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
    )


class PromptTemplate(BaseModel):
    """A prompt template rendered from structured context events.

    Template text is formatted with `str.format_map`, so literal braces, such
    as an example JSON reply, must be doubled: `{{"verdict": "pass"}}`.

    A variable whose value is exactly one content handle shows the model that
    content where the variable stands: the prompt is rendered as parts, its
    text around the content (ADR 0115). A template that shows no content is
    rendered as text, as it always was.
    """

    model_config = ConfigDict(frozen=True)

    text: str = Field(min_length=1)
    bindings: tuple[PromptBinding | PromptInputBinding, ...] = ()

    @property
    def context_reads(self) -> frozenset[str]:
        """Return the event types this template's event-field bindings read by name (ADR 0162)."""

        return frozenset(
            binding.event_type for binding in self.bindings if isinstance(binding, PromptBinding)
        )

    def render(
        self,
        context: Context,
        *,
        strategy_name: str | None = None,
    ) -> Prompt:
        """Render this template using values resolved from context.

        A variable bound to an extraction handle renders the extraction's
        segments, by their IDs, for a model to cite (ADR 0116); its refusals
        name the strategy, when one is given.

        Raises:
            PromptContentError: A variable is bound to an extraction this run
                cannot give.
            PromptBindingEventNotFoundError: An event-field binding has no
                matching context event.
            PromptBindingFieldNotFoundError: The matching event lacks the
                bound field.
            PromptBindingInputNotFoundError: An input binding has no bound
                workflow input with its name.
        """

        return self.render_with_sources(context, strategy_name=strategy_name)[0]

    def render_with_sources(
        self,
        context: Context,
        *,
        strategy_name: str | None = None,
    ) -> tuple[Prompt, dict[str, SegmentedText]]:
        """Render this template, and return the extractions it showed by variable (ADR 0116).

        A variable no binding fills takes the text the latest memory read
        into it filled it with, if one did (ADR 0172).

        Raises:
            PromptContentError: A variable is bound to an extraction this run
                cannot give.
            PromptBindingEventNotFoundError: An event-field binding has no
                matching context event.
            PromptBindingFieldNotFoundError: The matching event lacks the
                bound field.
            PromptBindingInputNotFoundError: An input binding has no bound
                workflow input with its name.
        """

        values: dict[str, str] = {}
        contents = _ContentMarkers(strategy_name=strategy_name)

        for binding in self.bindings:
            if isinstance(binding, PromptInputBinding):
                values[binding.variable_name] = contents.render(
                    binding.variable_name,
                    _bound_input_value(context, binding),
                )

                continue

            event = context.latest(binding.event_type)

            if event is None:
                raise PromptBindingEventNotFoundError(
                    f"No context event found with type "
                    f"{binding.event_type!r} for prompt variable "
                    f"{binding.variable_name!r}."
                )

            if binding.field_name not in event.payload:
                raise PromptBindingFieldNotFoundError(
                    f"Context event {binding.event_type!r} does not "
                    f"contain field {binding.field_name!r} required by "
                    f"prompt variable {binding.variable_name!r}."
                )

            values[binding.variable_name] = contents.render(
                binding.variable_name,
                event.payload[binding.field_name],
            )

        #
        # A variable no binding fills takes what the step's memory read into
        # it: the runner reads a step's memory last, just before it renders
        # (ADR 0172). A template that names no such variable renders as it
        # always did.
        #
        for variable in sorted(template_variables(self.text) - values.keys()):
            read = _read_into(context, variable)

            if read is not None:
                values[variable] = read

        return contents.prompt(self.text.format_map(values)), dict(contents.sources)


class _ContentMarkers:
    """Stand markers in for content handles while a template is formatted, then split it.

    Each marker holds a random token drawn for this one rendering, so no
    text a bound value carries can stand for content.
    """

    def __init__(
        self,
        *,
        strategy_name: str | None = None,
    ) -> None:
        self._strategy_name = strategy_name
        self.sources: dict[str, SegmentedText] = {}
        self._token = secrets.token_hex(16)
        self._contents: list[ContentRef] = []
        self._pattern = re.compile(f"\x00{self._token}:([0-9]+)\x00")

    def render(
        self,
        variable: str,
        value: object,
    ) -> str:
        """Return the text a bound value contributes, or the marker of the content it is.

        An extraction handle contributes the extraction's segments.
        """

        content = content_ref_from_value(value) if isinstance(value, dict) else None

        if content is None:
            extraction = extraction_handle_from_value(value) if isinstance(value, dict) else None

            if extraction is not None:
                segmented = kept_extraction(extraction, strategy_name=self._strategy_name)
                self.sources[variable] = segmented

                return extraction_source(variable, segmented)

            return render_prompt_value(value)

        self._contents.append(content)

        return f"\x00{self._token}:{len(self._contents) - 1}\x00"

    def prompt(
        self,
        text: str,
    ) -> Prompt:
        """Return the formatted text as a prompt: of parts, if any marker survived in it."""

        parts: list[PromptPart] = []
        position = 0

        for match in self._pattern.finditer(text):
            if match.start() > position:
                parts.append(TextPart(text=text[position : match.start()]))

            parts.append(ContentPart(content=self._contents[int(match.group(1))]))
            position = match.end()

        if not parts:
            return Prompt(text=text)

        if position < len(text):
            parts.append(TextPart(text=text[position:]))

        return Prompt(parts=tuple(parts))


def _bound_input_value(
    context: Context,
    binding: PromptInputBinding,
) -> object:
    """Return the value of the latest bound workflow input with the binding's name.

    Raises:
        PromptBindingInputNotFoundError: No input with that name was bound.
    """

    for event in reversed(context.by_type(WORKFLOW_INPUT_BOUND_EVENT_TYPE)):
        if event.payload.get("name") == binding.input_name:
            return event.payload.get("value")

    raise PromptBindingInputNotFoundError(
        f"No bound workflow input named {binding.input_name!r} "
        f"for prompt variable {binding.variable_name!r}."
    )
