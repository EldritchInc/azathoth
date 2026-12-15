"""Language model domain, request and response models."""

from collections.abc import Iterable
from enum import StrEnum
from typing import Annotated, Any, Self, TypeAlias, TypeVar

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from azathoth.costs import CostBasis, require_cost_for_basis
from azathoth.inputs import ContentRef

_Member = TypeVar("_Member")


def sorted_members(
    members: frozenset[Any],
) -> list[Any]:
    """Return a set's members sorted by their text, so the set reads the same in every process."""

    return sorted(members, key=str)


SortedFrozenSet = Annotated[frozenset[_Member], PlainSerializer(sorted_members, when_used="json")]
"""A set written to JSON sorted.

Python orders a set of strings by their hashes, which every process seeds
anew, so a set written as it iterates reads differently in every process, and
so does any fingerprint or digest made from it. In Python it stays a set.
"""


class ModelModality(StrEnum):
    """An input or output modality supported by a model.

    `decision` is the output of a decision model, which answers typed
    questions rather than completing a prompt (ADR 0150), and `embeddings`
    the output of an embedding model, which turns texts into vectors (ADR
    0151). Each is a kind of model of its own: see `model_kind`.
    """

    TEXT = "text"
    IMAGE = "image"
    AUDIO = "audio"
    VIDEO = "video"
    FILE = "file"
    EMBEDDINGS = "embeddings"
    DECISION = "decision"


class ModelEffort(StrEnum):
    """How hard a model thinks before it answers, where its provider lets it be asked (ADR 0152).

    Each provider maps these onto its own setting, and a model takes only
    those its provider says it does.
    """

    MINIMAL = "minimal"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


EVERY_EFFORT: frozenset[ModelEffort] = frozenset(ModelEffort)
"""Every effort, as a provider that maps each one onto its own setting takes them all."""


def efforts_named(
    names: Iterable[str],
) -> frozenset[ModelEffort]:
    """Return the efforts among a provider's names for its levels, leaving out any other."""

    known = {effort.value for effort in ModelEffort}

    return frozenset(ModelEffort(name) for name in names if name in known)


EFFORT_SEPARATOR = "@"
"""What separates a model's identifier from the effort a variant of it names."""


def split_effort(
    identifier: str,
) -> tuple[str, ModelEffort | None]:
    """Return a model's identifier and the effort its variant names, if it names one (ADR 0152).

    `provider/model@low` names the variant of `provider/model` asked for low
    effort. A suffix after the last `@` that is not an effort is part of the
    model's own name, as a version such as `model@20240620` is.
    """

    base, separator, suffix = identifier.rpartition(EFFORT_SEPARATOR)

    if not separator or not base or suffix not in {effort.value for effort in ModelEffort}:
        return identifier, None

    return base, ModelEffort(suffix)


def with_effort(
    identifier: str,
    effort: ModelEffort | None,
) -> str:
    """Return the identifier of a model's variant at an effort, or the model's own without one."""

    return identifier if effort is None else f"{identifier}{EFFORT_SEPARATOR}{effort.value}"


def same_model(
    first: str,
    second: str,
) -> bool:
    """Return whether two identifiers name the same model, whatever effort each asks (ADR 0171).

    `provider/model@low` and `provider/model` are the same model. The same
    model served by two providers is two models: the catalog knows no
    identity across providers.
    """

    return split_effort(first)[0] == split_effort(second)[0]


KIND_MODALITIES: frozenset[ModelModality] = frozenset(
    {ModelModality.DECISION, ModelModality.EMBEDDINGS}
)
"""The output modalities that make a model a kind of its own, not a language model."""


def model_kind(
    output_modalities: frozenset[ModelModality],
) -> ModelModality | None:
    """Return the kind a model's outputs make it, or None for a language model (ADR 0151).

    A model that answers decisions is a decision model, and one that gives
    embeddings an embedding model; any other model is a language model.
    """

    kinds = sorted(output_modalities & KIND_MODALITIES)

    return kinds[0] if kinds else None


class ModelCapability(StrEnum):
    """A discrete capability advertised by a language model."""

    STRUCTURED_OUTPUT = "structured_output"
    TOOL_USE = "tool_use"
    VISION = "vision"
    STREAMING = "streaming"


class ModelPricing(BaseModel):
    """Configured model pricing per million tokens.

    `cached_input_usd_per_million_tokens` is what a prompt token costs when
    the provider reads it from its own prompt cache, and
    `cache_write_input_usd_per_million_tokens` what one costs when the
    provider writes it there, when the provider says (ADR 0146). A price
    without them serializes as prices always did, so the fingerprint of a
    model priced without them does not change.
    """

    model_config = ConfigDict(frozen=True)

    input_usd_per_million_tokens: float = Field(ge=0.0)
    output_usd_per_million_tokens: float = Field(ge=0.0)
    cached_input_usd_per_million_tokens: float | None = Field(default=None, ge=0.0)
    cache_write_input_usd_per_million_tokens: float | None = Field(default=None, ge=0.0)

    @model_serializer(mode="wrap")
    def serialize_without_an_unknown_cached_rate(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, Any]:
        """Serialize the price, leaving out a cached or write rate that is not known."""

        serialized: dict[str, Any] = handler(self)

        if self.cached_input_usd_per_million_tokens is None:
            serialized.pop("cached_input_usd_per_million_tokens", None)

        if self.cache_write_input_usd_per_million_tokens is None:
            serialized.pop("cache_write_input_usd_per_million_tokens", None)

        return serialized


class ModelMetadata(BaseModel):
    """Configured identity and capabilities for an available model.

    `efforts` are the efforts the model can be asked for (ADR 0152). A
    variant of it at one of them has that `effort`, and an identifier that
    names it: `provider/model@low`. A model that takes none, and is no
    variant, serializes as models always did, so its fingerprint does not
    change.
    """

    model_config = ConfigDict(frozen=True)

    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    display_name: str = Field(min_length=1)

    input_modalities: SortedFrozenSet[ModelModality] = frozenset({ModelModality.TEXT})
    output_modalities: SortedFrozenSet[ModelModality] = frozenset({ModelModality.TEXT})
    capabilities: SortedFrozenSet[ModelCapability] = frozenset()
    context_window_tokens: int | None = Field(
        default=None,
        gt=0,
    )
    maximum_output_tokens: int | None = Field(default=None, gt=0)
    pricing: ModelPricing | None = None
    efforts: SortedFrozenSet[ModelEffort] = frozenset()
    effort: ModelEffort | None = None

    @model_validator(mode="after")
    def validate_effort_is_one_it_takes(self) -> Self:
        """Ensure a variant's effort is one the model takes.

        Raises:
            ValueError: The variant's effort is not one of the model's efforts.
        """

        if self.effort is not None and self.effort not in self.efforts:
            raise ValueError(
                f"Model {self.provider}/{self.model} takes no {self.effort.value} effort."
            )

        return self

    @model_serializer(mode="wrap")
    def serialize_without_efforts_it_does_not_take(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, Any]:
        """Serialize the model, leaving out efforts it takes none of, and an effort it is not at."""

        serialized: dict[str, Any] = handler(self)

        if not self.efforts:
            serialized.pop("efforts", None)

        if self.effort is None:
            serialized.pop("effort", None)

        return serialized

    @property
    def base_identifier(self) -> str:
        """Return the provider-qualified identifier of the model, whatever its effort."""

        return f"{self.provider}/{self.model}"

    @property
    def identifier(self) -> str:
        """Return the provider-qualified identifier, naming the effort of a variant."""

        return with_effort(self.base_identifier, self.effort)

    def at_effort(
        self,
        effort: ModelEffort,
    ) -> "ModelMetadata":
        """Return the model's variant at an effort it takes.

        Raises:
            ValueError: The model takes no such effort.
        """

        return ModelMetadata.model_validate({**self.model_dump(), "effort": effort})


class TextPart(BaseModel):
    """Text, as one part of a prompt that also shows content (ADR 0115)."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    text: str = Field(min_length=1)


class ContentPart(BaseModel):
    """Content a prompt shows a model, by its handle: `{"content": {...}}` (ADR 0115).

    A part names content and never holds its bytes, so a prompt can be kept
    and recorded wherever it goes; the bytes are read from the content store
    only as the prompt is sent.
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    content: ContentRef


PromptPart: TypeAlias = TextPart | ContentPart
"""One part of a prompt that shows content: text, or content by its handle."""


class Prompt(BaseModel):
    """A rendered prompt sent to a language model.

    A prompt is its `text`, or, when it shows a model content, its `parts`:
    text and content in order, as many of each as it needs (ADR 0115). Never
    both, so a prompt says what it holds once. A prompt of text serializes
    without parts, and a prompt of parts without text, so a text prompt's
    documents and digests are what they were.

    `native_citations` asks the provider to cite the documents the prompt
    shows in its own way, beside the reply (ADR 0116); a prompt that does not
    ask serializes without it.
    """

    model_config = ConfigDict(frozen=True)

    text: str = ""
    parts: tuple[PromptPart, ...] = ()
    native_citations: bool = False

    @model_validator(mode="after")
    def require_text_or_content(
        self,
    ) -> Self:
        """Require text alone, or parts that show content, with no text beside them.

        Raises:
            ValueError: The prompt has neither, both, or parts that show no
                content.
        """

        if not self.parts:
            if "text" not in self.model_fields_set:
                raise ValueError("A prompt holds its text, or parts that show content.")

            return self

        if "text" in self.model_fields_set:
            raise ValueError("A prompt holds its text or its parts, not both.")

        if not self.contents():
            raise ValueError(
                "A prompt's parts show content; a prompt of text alone holds it as its text."
            )

        return self

    @model_serializer(mode="wrap")
    def serialize_text_or_parts(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, Any]:
        """Serialize the prompt's text, or its parts, and never the other."""

        serialized: dict[str, Any] = handler(self)

        if self.parts:
            serialized.pop("text", None)
        else:
            serialized.pop("parts", None)

        if not self.native_citations:
            serialized.pop("native_citations", None)

        return serialized

    def contents(
        self,
    ) -> tuple[ContentRef, ...]:
        """Return the content the prompt shows, in order, once for each time it shows it."""

        return tuple(part.content for part in self.parts if isinstance(part, ContentPart))

    def text_parts(
        self,
    ) -> tuple[str, ...]:
        """Return the prompt's text: its text alone, or each of its text parts in order."""

        if not self.parts:
            return (self.text,)

        return tuple(part.text for part in self.parts if isinstance(part, TextPart))


class ModelRequest(BaseModel):
    """A provider-neutral request for a language model completion."""

    model_config = ConfigDict(frozen=True)

    prompt: Prompt
    temperature: float | None = Field(default=None, ge=0.0)
    max_output_tokens: int | None = Field(default=None, gt=0)


class NativeCitation(BaseModel):
    """A citation a provider returned of a document its prompt showed (ADR 0116).

    `document` counts the documents the prompt showed, in order, from 0.
    `quote` is the text the provider says the document holds; `pages`, when
    the provider says, the first and last pages it lies on, as the provider
    numbers them. `supports` is the part of the reply the citation supports.
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    document: int = Field(ge=0)
    quote: str = Field(min_length=1)
    pages: tuple[int, int] | None = None
    supports: str = ""


class ModelResponse(BaseModel):
    """The response returned by a language model.

    `estimated_cost_usd` is None when the cost is unknown, such as for a
    Bedrock model its operator has not priced (ADR 0103). Unknown is never
    free. `cost_basis` says how a known cost is known: `billed` when the
    provider reported its charge, `estimated` when Azathoth priced it, and
    None for a reply recorded before 1.5 or one with no cost (ADR 0132).
    `citations` are the provider's own, when the prompt asked for them (ADR
    0116). `cached_prompt_tokens` counts the prompt tokens the provider read
    from its own prompt cache, and `cache_write_prompt_tokens` those it wrote
    there (ADR 0146); `prompt_tokens` includes both. A response with none of
    either serializes without it, as responses always did.
    """

    model_config = ConfigDict(frozen=True)

    text: str

    provider: str
    model: str
    resolved_model: str | None = None

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cached_prompt_tokens: int = Field(default=0, ge=0)
    cache_write_prompt_tokens: int = Field(default=0, ge=0)

    latency_ms: int

    estimated_cost_usd: float | None
    cost_basis: CostBasis | None = None

    citations: tuple[NativeCitation, ...] = ()

    @model_validator(mode="after")
    def validate_cost_basis(self) -> Self:
        """Refuse a basis for a reply with no cost."""

        require_cost_for_basis(self.estimated_cost_usd, self.cost_basis)

        return self

    @model_validator(mode="after")
    def validate_cached_prompt_tokens(self) -> Self:
        """Refuse more cached and written prompt tokens than prompt tokens."""

        if self.cached_prompt_tokens + self.cache_write_prompt_tokens > self.prompt_tokens:
            raise ValueError(
                "Cached and written prompt tokens are some of the prompt's tokens, never more."
            )

        return self

    @model_serializer(mode="wrap")
    def serialize_without_uncached_tokens(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, Any]:
        """Serialize the response, leaving out a count of cached or written tokens that is zero."""

        serialized: dict[str, Any] = handler(self)

        if not self.cached_prompt_tokens:
            serialized.pop("cached_prompt_tokens", None)

        if not self.cache_write_prompt_tokens:
            serialized.pop("cache_write_prompt_tokens", None)

        return serialized
