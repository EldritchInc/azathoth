"""Domain models shared by executable Azathoth strategies."""

from typing import Any
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from azathoth.context import ContextEvent
from azathoth.costs import CostBasis, cost_basis_of, require_cost_for_basis
from azathoth.providers.models import ModelEffort, with_effort
from azathoth.revisions.digest import CONTENT_DIGEST_PATTERN


class StrategyMetadata(BaseModel):
    """Stable identifying information for an executable strategy."""

    model_config = ConfigDict(frozen=True)

    id: UUID = Field(default_factory=uuid4)
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    version: str = Field(default="1.0.0", min_length=1)


class StrategyResourceBinding(BaseModel):
    """Describe one durable resource bound to strategy execution."""

    model_config = ConfigDict(frozen=True)

    kind: str = Field(min_length=1)
    identifier: str = Field(min_length=1)
    attributes: dict[str, JsonValue] = Field(
        default_factory=dict,
    )


class ReplayOrigin(BaseModel):
    """Where a replayed answer came from: the step of the run whose evidence holds it (ADR 0153)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    run_id: UUID
    step_id: UUID


class StrategyExecutionMetrics(BaseModel):
    """Provider-neutral measurements produced during strategy execution.

    `cost_basis` says how `estimated_cost_usd` is known, as the model's
    reply said; metrics stored before 1.5 have none, and
    `known_cost_basis` reads it from their provider (ADR 0132). `effort` is
    the effort the model was asked for, so a variant is measured apart from
    its model (ADR 0152). `replay_key` is the key the model's answer is
    kept under for replaying, and `replayed_from` the step whose recorded
    answer was given again instead of asking the model, which cost nothing
    and took no tokens (ADR 0153). `cached_prompt_tokens` and
    `cache_write_prompt_tokens` count the prompt tokens the provider read
    from its own prompt cache and wrote there, when the reply named any,
    so the call can be priced again from what it recorded (ADR 0146).
    Metrics without them serialize as they always did.
    """

    model_config = ConfigDict(frozen=True)

    provider: str | None = None
    model: str | None = None
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    cached_prompt_tokens: int | None = Field(default=None, ge=0)
    cache_write_prompt_tokens: int | None = Field(default=None, ge=0)
    latency_ms: int | None = Field(default=None, ge=0)
    estimated_cost_usd: float | None = Field(default=None, ge=0.0)
    cost_basis: CostBasis | None = None
    effort: ModelEffort | None = None
    replay_key: str | None = Field(default=None, pattern=CONTENT_DIGEST_PATTERN)
    replayed_from: ReplayOrigin | None = None

    @model_serializer(mode="wrap")
    def serialize_without_an_effort_not_asked_for(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, Any]:
        """Serialize the metrics, leaving out an effort, cached counts and replay fields unknown."""

        serialized: dict[str, Any] = handler(self)

        if self.cached_prompt_tokens is None:
            serialized.pop("cached_prompt_tokens", None)

        if self.cache_write_prompt_tokens is None:
            serialized.pop("cache_write_prompt_tokens", None)

        if self.effort is None:
            serialized.pop("effort", None)

        if self.replay_key is None:
            serialized.pop("replay_key", None)

        if self.replayed_from is None:
            serialized.pop("replayed_from", None)

        return serialized

    @property
    def model_identifier(self) -> str | None:
        """Return the identifier of the model that ran, naming its effort, or None unknown."""

        if self.provider is None or self.model is None:
            return None

        return with_effort(f"{self.provider}/{self.model}", self.effort)

    @property
    def known_cost_basis(self) -> CostBasis | None:
        """Return how the cost is known: its own basis, or else its provider's."""

        return cost_basis_of(self.provider, self.estimated_cost_usd, self.cost_basis)

    @model_validator(mode="after")
    def validate_cost_basis(self) -> "StrategyExecutionMetrics":
        """Refuse a basis for metrics with no cost."""

        require_cost_for_basis(self.estimated_cost_usd, self.cost_basis)

        return self

    @model_validator(mode="after")
    def validate_total_tokens(self) -> "StrategyExecutionMetrics":
        """Ensure total tokens agree with known prompt and completion usage."""

        if (
            self.prompt_tokens is not None
            and self.completion_tokens is not None
            and self.total_tokens is not None
            and self.total_tokens != self.prompt_tokens + self.completion_tokens
        ):
            raise ValueError("Total tokens must equal prompt tokens plus completion tokens.")

        return self

    @model_validator(mode="after")
    def validate_cached_prompt_tokens(self) -> "StrategyExecutionMetrics":
        """Refuse more cached and written prompt tokens than the prompt had."""

        if (
            self.prompt_tokens is not None
            and (self.cached_prompt_tokens or 0) + (self.cache_write_prompt_tokens or 0)
            > self.prompt_tokens
        ):
            raise ValueError(
                "A call cannot have more cached or written prompt tokens than prompt tokens."
            )

        return self


class StrategyOutcome(BaseModel):
    """The direct output produced by a strategy implementation."""

    model_config = ConfigDict(frozen=True)

    output: JsonValue
    events: tuple[ContextEvent, ...] = ()
    resources: tuple[StrategyResourceBinding, ...] = ()
    metrics: StrategyExecutionMetrics | None = None
