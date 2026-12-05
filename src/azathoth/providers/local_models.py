"""The local models document: models on your own hardware, and their prices (ADR 0145).

`AZATHOTH_LOCAL_MODELS` names a JSON document that declares the servers
Azathoth may reach on your own hardware, such as vLLM, LM Studio or
llama.cpp's server, and the models each serves: what each costs per million
tokens, its limits, its modalities and its capabilities. A server's models
are named `local/<server>/<model>`. A price of zero is free at the margin:
the hardware is already paid for, so a call costs nothing more.

The document also prices Ollama's models, by name and tag, for an operator
who does not count them free at the margin.

A key is never written in the document. A server that takes one names the
variable that holds it.
"""

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from azathoth.providers.exceptions import ProviderSetupError
from azathoth.providers.models import (
    ModelCapability,
    ModelEffort,
    ModelModality,
    ModelPricing,
    SortedFrozenSet,
)

LOCAL_PROVIDER: Final = "local"
"""The provider of every model a local server serves, as in `local/<server>/<model>`."""

LOCAL_MODELS_VARIABLE: Final = "AZATHOTH_LOCAL_MODELS"
"""The variable naming the local models document; setting it turns local servers on."""

DEFAULT_LOCAL_TIMEOUT_SECONDS: Final = 300.0
"""How long a local server is given to answer, unless the document says otherwise.

A model on your own hardware is often slower than one in a provider's cloud.
"""

SERVER_NAME_PATTERN: Final = r"^[a-z0-9][a-z0-9-]*$"
"""A server's name: one lowercase segment of an identifier."""

VARIABLE_NAME_PATTERN: Final = r"^[A-Za-z_][A-Za-z0-9_]*$"
"""The name of an environment variable."""

KEY_IN_DOCUMENT_MESSAGE: Final = (
    "a key is never written in the document; name the variable that holds it in api_key_variable"
)


class LocalModelsConfigurationError(ProviderSetupError, ValueError):
    """Raised when the local models document cannot be used."""


class LocalModel(BaseModel):
    """One model a local server serves, as the document declares it.

    A model declared without a price is unpriced: it can run, but the
    optimizer never substitutes it as a cheaper model. A model whose input
    modalities include `file` is sent PDFs. `efforts` are those its server
    takes as `reasoning_effort` (ADR 0152).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    display_name: str | None = Field(default=None, min_length=1)
    pricing: ModelPricing | None = None
    context_window_tokens: int | None = Field(default=None, gt=0)
    maximum_output_tokens: int | None = Field(default=None, gt=0)
    input_modalities: SortedFrozenSet[ModelModality] = frozenset({ModelModality.TEXT})
    output_modalities: SortedFrozenSet[ModelModality] = frozenset({ModelModality.TEXT})
    capabilities: SortedFrozenSet[ModelCapability] = frozenset()
    efforts: SortedFrozenSet[ModelEffort] = frozenset()

    @property
    def reads_pdfs(
        self,
    ) -> bool:
        """Return whether the model is sent PDFs."""

        return ModelModality.FILE in self.input_modalities


class LocalServer(BaseModel):
    """One server on your own hardware with an OpenAI-shaped API."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    base_url: str = Field(min_length=1)
    api_key_variable: str | None = Field(default=None, pattern=VARIABLE_NAME_PATTERN)
    timeout_seconds: float = Field(default=DEFAULT_LOCAL_TIMEOUT_SECONDS, gt=0.0)
    models: Mapping[Annotated[str, Field(min_length=1)], LocalModel] = Field(
        default_factory=dict,
    )

    @model_validator(mode="before")
    @classmethod
    def refuse_a_key(
        cls,
        data: Any,
    ) -> Any:
        """Refuse a key written in the document, without repeating it."""

        if isinstance(data, Mapping) and "api_key" in data:
            raise ValueError(KEY_IN_DOCUMENT_MESSAGE)

        return data

    @field_validator("base_url")
    @classmethod
    def require_http(
        cls,
        value: str,
    ) -> str:
        """Require an http or https URL."""

        if not value.startswith(("http://", "https://")):
            raise ValueError("base_url must be an http:// or https:// URL")

        return value


class LocalModels(BaseModel):
    """The local models document."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[1] = 1

    servers: Mapping[Annotated[str, Field(pattern=SERVER_NAME_PATTERN)], LocalServer] = Field(
        default_factory=dict,
    )

    ollama: Mapping[Annotated[str, Field(min_length=1)], ModelPricing] = Field(
        default_factory=dict,
    )

    @property
    def key_variables(
        self,
    ) -> tuple[str, ...]:
        """Return the variables the servers' keys are in, once each, in order."""

        return tuple(
            dict.fromkeys(
                server.api_key_variable
                for server in self.servers.values()
                if server.api_key_variable is not None
            )
        )

    def ollama_price(
        self,
        model: str,
    ) -> ModelPricing | None:
        """Return the price the document gives one Ollama model, or None when it gives none."""

        return self.ollama.get(model)


class _NamedTwice(ValueError):
    """Raised when one JSON object names the same key twice."""


def load_local_models(
    path: Path,
) -> LocalModels:
    """Read the local models document.

    Raises:
        LocalModelsConfigurationError: The file cannot be read, is not JSON,
            names a key twice in one object, or is not a local models
            document.
    """

    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise _invalid(path, exc.strerror or str(exc)) from exc

    try:
        document = json.loads(text, object_pairs_hook=_unique)
    except _NamedTwice as exc:
        raise _invalid(path, str(exc)) from exc
    except json.JSONDecodeError as exc:
        raise _invalid(path, f"invalid JSON at line {exc.lineno}") from exc

    try:
        return LocalModels.model_validate(document)
    except ValidationError as exc:
        raise _invalid(path, _first_error(exc)) from exc


def _unique(
    pairs: list[tuple[str, Any]],
) -> dict[str, Any]:
    """Build one JSON object, refusing a key it names twice."""

    built: dict[str, Any] = {}

    for key, value in pairs:
        if key in built:
            raise _NamedTwice(f'an object names "{key}" twice')

        built[key] = value

    return built


def _invalid(
    path: Path,
    reason: str,
) -> LocalModelsConfigurationError:
    """Return the error for a document that cannot be used."""

    return LocalModelsConfigurationError(
        f"{LOCAL_MODELS_VARIABLE} {path} is not a valid local models document: {reason}."
    )


def _first_error(
    error: ValidationError,
) -> str:
    """Return the first validation error, with where it is in the document, never its value."""

    first = error.errors(include_url=False, include_input=False)[0]
    location = ".".join(str(part) for part in first["loc"])
    message = str(first["msg"])

    return f"{location}: {message}" if location else message


__all__ = [
    "DEFAULT_LOCAL_TIMEOUT_SECONDS",
    "LOCAL_MODELS_VARIABLE",
    "LOCAL_PROVIDER",
    "LocalModel",
    "LocalModels",
    "LocalModelsConfigurationError",
    "LocalServer",
    "load_local_models",
]
