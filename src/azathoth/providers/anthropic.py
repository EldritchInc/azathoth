"""Anthropic, reached directly (ADR 0147).

`ANTHROPIC_API_KEY` turns Anthropic on. Its models are listed from
`GET /v1/models`, every page of it, as `anthropic/<id>`. What each can take
comes from its listing: `image_input` is vision and image input, `pdf_input`
is file input, and `structured_outputs` is structured output; every model
uses tools. Its limits are `max_input_tokens` and `max_tokens`. Retired
models are not listed.

Anthropic's listing names no price, so its models are priced by the prices
document (ADR 0146), or not at all.
"""

from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from azathoth.providers.exceptions import ModelDiscoveryError
from azathoth.providers.models import ModelCapability, ModelModality
from azathoth.providers.provider_models import ProviderModel

ANTHROPIC_PROVIDER: Final = "anthropic"
"""The provider of every Anthropic model reached directly, as in `anthropic/<id>`."""

ANTHROPIC_API_KEY_VARIABLE: Final = "ANTHROPIC_API_KEY"
"""The variable whose value is an Anthropic API key; setting it turns Anthropic on."""

ANTHROPIC_BASE_URL: Final = "https://api.anthropic.com/v1"
"""Where Anthropic's API is."""

ANTHROPIC_VERSION: Final = "2023-06-01"
"""The version of Anthropic's API every request names, in `anthropic-version`."""

PAGE_SIZE: Final = 1000
"""The most models one page of the listing holds."""

RETIRED: Final = "retired"
"""The lifecycle of a model no longer available for use."""


class AnthropicConfiguration(BaseModel):
    """What Azathoth needs to call Anthropic."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    api_key: SecretStr
    base_url: str = Field(default=ANTHROPIC_BASE_URL, min_length=1)
    timeout_seconds: float = Field(default=120.0, gt=0.0)

    def headers(
        self,
    ) -> dict[str, str]:
        """Return the headers every request to Anthropic carries."""

        return {
            "x-api-key": self.api_key.get_secret_value(),
            "anthropic-version": ANTHROPIC_VERSION,
        }


class _Support(BaseModel):
    """Whether a model supports one capability."""

    model_config = ConfigDict(frozen=True)

    supported: bool = False


class _Capabilities(BaseModel):
    """The part of a model's capabilities Azathoth reads."""

    model_config = ConfigDict(frozen=True)

    image_input: _Support = _Support()
    pdf_input: _Support = _Support()
    structured_outputs: _Support = _Support()


class _Model(BaseModel):
    """One model of Anthropic's listing."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    display_name: str | None = None
    lifecycle: str | None = None
    max_input_tokens: int | None = None
    max_tokens: int | None = None
    capabilities: _Capabilities | None = None


class _Page(BaseModel):
    """One page of Anthropic's listing."""

    model_config = ConfigDict(frozen=True)

    data: tuple[_Model, ...]
    has_more: bool = False
    last_id: str | None = None


class AnthropicModelDirectory:
    """Discover the models Anthropic serves."""

    def __init__(
        self,
        configuration: AnthropicConfiguration,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._configuration = configuration
        self._transport = transport

    @property
    def provider(
        self,
    ) -> str:
        """Return Anthropic's provider identifier."""

        return ANTHROPIC_PROVIDER

    async def models(
        self,
    ) -> tuple[ProviderModel, ...]:
        """Return every model Anthropic lists that is not retired, every page of them.

        Raises:
            ModelDiscoveryError: A page could not be read, or the listing
                pages without end.
        """

        models: list[ProviderModel] = []
        after: str | None = None

        async with httpx.AsyncClient(
            base_url=f"{self._configuration.base_url.rstrip('/')}/",
            timeout=self._configuration.timeout_seconds,
            transport=self._transport,
            headers=self._configuration.headers(),
        ) as client:
            while True:
                page = await _page(client, after)

                models.extend(
                    _normalize(model) for model in page.data if model.lifecycle != RETIRED
                )

                if not page.has_more:
                    return tuple(models)

                if page.last_id is None or page.last_id == after:
                    raise ModelDiscoveryError(
                        "Anthropic's model listing pages without end; its models were not read."
                    )

                after = page.last_id

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        """Return one model Anthropic lists, or None when it lists none by that identifier.

        Raises:
            ModelDiscoveryError: The listing could not be read.
        """

        if not identifier:
            raise ValueError("Anthropic model identifier must not be empty.")

        return next((model for model in await self.models() if model.model == identifier), None)


async def _page(
    client: httpx.AsyncClient,
    after: str | None,
) -> _Page:
    """Read one page of the listing, after the model `after` names when it names one."""

    params: dict[str, str | int] = {"limit": PAGE_SIZE}

    if after is not None:
        params["after_id"] = after

    try:
        response = await client.get("models", params=params)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ModelDiscoveryError("Anthropic model discovery request failed.") from exc

    try:
        return _Page.model_validate(response.json())
    except (ValueError, ValidationError) as exc:
        raise ModelDiscoveryError("Anthropic returned invalid model listing data.") from exc


def _normalize(
    model: _Model,
) -> ProviderModel:
    """Translate one listed model into provider-neutral model state."""

    inputs = {ModelModality.TEXT}
    capabilities = {ModelCapability.TOOL_USE}
    listed = model.capabilities

    if listed is not None:
        if listed.image_input.supported:
            inputs.add(ModelModality.IMAGE)
            capabilities.add(ModelCapability.VISION)

        if listed.pdf_input.supported:
            inputs.add(ModelModality.FILE)

        if listed.structured_outputs.supported:
            capabilities.add(ModelCapability.STRUCTURED_OUTPUT)

    return ProviderModel(
        provider=ANTHROPIC_PROVIDER,
        model=model.id,
        display_name=model.display_name or model.id,
        input_modalities=frozenset(inputs),
        capabilities=frozenset(capabilities),
        context_window_tokens=_positive_or_none(model.max_input_tokens),
        maximum_output_tokens=_positive_or_none(model.max_tokens),
    )


def _positive_or_none(
    value: int | None,
) -> int | None:
    """Normalize a missing or non-positive limit to unknown."""

    if value is None or value <= 0:
        return None

    return value


__all__ = [
    "ANTHROPIC_API_KEY_VARIABLE",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_PROVIDER",
    "ANTHROPIC_VERSION",
    "AnthropicConfiguration",
    "AnthropicModelDirectory",
]
