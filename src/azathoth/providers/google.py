"""Google's Gemini API, reached directly (ADR 0148).

`GEMINI_API_KEY` turns Google on. Its own listing, `GET /v1beta/models`,
every page of it, says what each model supports and its input and output
limits. A model that supports `generateContent`, and is not of a family
that speaks, draws, streams audio or runs live, is listed as
`google/<id>`: a text model, since the listing says nothing of what else a
model takes.

A model that supports `embedContent` and does not chat is listed as an
embedding model, `google/<id>`, text in and embeddings out, with its input
limit; it embeds through Google's OpenAI-compatible embeddings, at most
`GOOGLE_EMBEDDING_BATCH_SIZE` texts a request (ADR 0151).

Its models run through Google's OpenAI-compatible chat completions, priced
by the prices document (ADR 0146).
"""

from collections.abc import Sequence
from typing import Final

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from azathoth.providers.catalog import ModelCatalog
from azathoth.providers.exceptions import ModelDiscoveryError
from azathoth.providers.model_timeouts import HOSTED_MODEL_TIMEOUT_SECONDS
from azathoth.providers.models import ModelModality, model_kind
from azathoth.providers.openai_compatible import (
    OpenAICompatibleConfiguration,
    OpenAICompatibleLanguageModel,
)
from azathoth.providers.openai_compatible_embeddings import catalog_embedding_models
from azathoth.providers.provider_models import ProviderModel
from azathoth.providers.refusals import discovery_failure
from azathoth.providers.registry import LanguageModelRegistry

GOOGLE_PROVIDER: Final = "google"
"""The provider of every Gemini API model reached directly, as in `google/<id>`."""

GEMINI_API_KEY_VARIABLE: Final = "GEMINI_API_KEY"
"""The variable whose value is a Gemini API key; setting it turns Google on."""

GOOGLE_BASE_URL: Final = "https://generativelanguage.googleapis.com/v1beta"
"""Where Google's own API is."""

GOOGLE_OPENAI_BASE_URL: Final = f"{GOOGLE_BASE_URL}/openai"
"""Where Google's OpenAI-compatible API is."""

GOOGLE_TIMEOUT_SECONDS: Final = HOSTED_MODEL_TIMEOUT_SECONDS
"""How long a call is given: long, since a thinking model may think for minutes."""

DISCOVERY_TIMEOUT_SECONDS: Final = 30.0
"""How long one page of the listing is given."""

PAGE_SIZE: Final = 1000
"""The most models one page of the listing holds."""

GENERATE_CONTENT: Final = "generateContent"
"""The method of a model that completes prompts."""

EMBED_CONTENT: Final = "embedContent"
"""The method a Gemini API model supports when it embeds."""

GOOGLE_EMBEDDING_BATCH_SIZE: Final = 100
"""The most texts the Gemini API embeds in one request."""

NOT_CHAT_MARKERS: Final = ("-tts", "-image", "-native-audio", "-live")
"""Parts of the names of Google's models that do not chat in text."""


class _Listed(BaseModel):
    """One model of Google's listing."""

    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1)
    display_name: str | None = Field(default=None, alias="displayName")
    input_token_limit: int | None = Field(default=None, alias="inputTokenLimit")
    output_token_limit: int | None = Field(default=None, alias="outputTokenLimit")
    supported_generation_methods: tuple[str, ...] = Field(
        default=(),
        alias="supportedGenerationMethods",
    )

    @property
    def id(
        self,
    ) -> str:
        """Return the model's identifier, without the `models/` its name begins with."""

        return self.name.removeprefix("models/")


class _Page(BaseModel):
    """One page of Google's listing."""

    model_config = ConfigDict(frozen=True)

    models: tuple[_Listed, ...] = ()
    next_page_token: str | None = Field(default=None, alias="nextPageToken")


def google_chats(
    model: str,
    methods: Sequence[str],
) -> bool:
    """Return whether a Gemini API model chats in text."""

    return GENERATE_CONTENT in methods and not any(marker in model for marker in NOT_CHAT_MARKERS)


def google_embeds(
    model: str,
    methods: Sequence[str],
) -> bool:
    """Return whether a Gemini API model embeds and does not chat."""

    return EMBED_CONTENT in methods and not google_chats(model, methods)


class GoogleModelDirectory:
    """Discover the Gemini API models that chat, and those that embed."""

    def __init__(
        self,
        api_key: SecretStr,
        *,
        base_url: str = GOOGLE_BASE_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url
        self._transport = transport

    @property
    def provider(
        self,
    ) -> str:
        """Return Google's provider identifier."""

        return GOOGLE_PROVIDER

    async def models(
        self,
    ) -> tuple[ProviderModel, ...]:
        """Return every model Google lists that chats, every page of them.

        Raises:
            ModelDiscoveryError: A page could not be read, or the listing
                pages without end.
        """

        models: list[ProviderModel] = []
        token: str | None = None

        async with httpx.AsyncClient(
            base_url=f"{self._base_url.rstrip('/')}/",
            timeout=DISCOVERY_TIMEOUT_SECONDS,
            transport=self._transport,
            headers={"x-goog-api-key": self._api_key.get_secret_value()},
        ) as client:
            while True:
                page = await _page(client, token)

                models.extend(
                    _normalize(listed)
                    for listed in page.models
                    if google_chats(listed.id, listed.supported_generation_methods)
                )
                models.extend(
                    _embedding(listed)
                    for listed in page.models
                    if google_embeds(listed.id, listed.supported_generation_methods)
                )

                if not page.next_page_token:
                    return tuple(models)

                if page.next_page_token == token:
                    raise ModelDiscoveryError(
                        "Google's model listing pages without end; its models were not read."
                    )

                token = page.next_page_token

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        """Return one model Google lists that chats, or None when it lists none by that name.

        Raises:
            ModelDiscoveryError: The listing could not be read.
        """

        if not identifier:
            raise ValueError("Google model identifier must not be empty.")

        return next((model for model in await self.models() if model.model == identifier), None)


class GoogleModelRegistryLoader:
    """Build executable Gemini API models from catalog metadata."""

    def __init__(
        self,
        api_key: SecretStr,
        *,
        timeout_seconds: float = GOOGLE_TIMEOUT_SECONDS,
        base_url: str = GOOGLE_OPENAI_BASE_URL,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._configuration = OpenAICompatibleConfiguration(
            base_url=base_url,
            api_key=api_key,
            timeout_seconds=timeout_seconds,
        )
        self._transport = transport

    def load_registry(
        self,
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Build one model for every Google model in the catalog, at its catalog price."""

        language_models = {
            metadata.identifier: OpenAICompatibleLanguageModel(
                self._configuration,
                provider=GOOGLE_PROVIDER,
                model=metadata.model,
                pricing=metadata.pricing,
                reads_pdfs=ModelModality.FILE in metadata.input_modalities,
                transport=self._transport,
            )
            for metadata in catalog.models_for_provider(GOOGLE_PROVIDER)
            if model_kind(metadata.output_modalities) is None
        }

        return LanguageModelRegistry(
            models=language_models,
            embedding_models=catalog_embedding_models(
                catalog,
                provider=GOOGLE_PROVIDER,
                configuration=self._configuration,
                batch_size=GOOGLE_EMBEDDING_BATCH_SIZE,
                transport=self._transport,
            ),
        )


async def _page(
    client: httpx.AsyncClient,
    token: str | None,
) -> _Page:
    """Read one page of the listing, the one `token` names when it names one."""

    params: dict[str, str | int] = {"pageSize": PAGE_SIZE}

    if token is not None:
        params["pageToken"] = token

    try:
        response = await client.get("models", params=params)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        raise ModelDiscoveryError(discovery_failure("Google", exc)) from exc

    try:
        return _Page.model_validate(response.json())
    except (ValueError, ValidationError) as exc:
        raise ModelDiscoveryError("Google returned invalid model listing data.") from exc


def _normalize(
    listed: _Listed,
) -> ProviderModel:
    """Translate one listed model into provider-neutral model state."""

    return ProviderModel(
        provider=GOOGLE_PROVIDER,
        model=listed.id,
        display_name=listed.display_name or listed.id,
        context_window_tokens=_positive_or_none(listed.input_token_limit),
        maximum_output_tokens=_positive_or_none(listed.output_token_limit),
    )


def _embedding(
    listed: _Listed,
) -> ProviderModel:
    """Translate one listed embedding model: text in, embeddings out, with its input limit."""

    return ProviderModel(
        provider=GOOGLE_PROVIDER,
        model=listed.id,
        display_name=listed.display_name or listed.id,
        output_modalities=frozenset({ModelModality.EMBEDDINGS}),
        context_window_tokens=_positive_or_none(listed.input_token_limit),
    )


def _positive_or_none(
    value: int | None,
) -> int | None:
    """Normalize a missing or non-positive limit to unknown."""

    if value is None or value <= 0:
        return None

    return value


__all__ = [
    "GEMINI_API_KEY_VARIABLE",
    "GOOGLE_BASE_URL",
    "GOOGLE_OPENAI_BASE_URL",
    "GOOGLE_PROVIDER",
    "GoogleModelDirectory",
    "GoogleModelRegistryLoader",
    "google_chats",
    "google_embeds",
    "GOOGLE_EMBEDDING_BATCH_SIZE",
]
