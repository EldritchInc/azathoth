"""The prices document: prices for models their provider does not price (ADR 0146).

Many providers do not say what their models cost: Anthropic's, OpenAI's and
Mistral's model listings name no price. An unpriced model can run, but the
optimizer never substitutes it as a cheaper model, and its spend is
unknown. `AZATHOTH_MODEL_PRICES` names a JSON document that prices models by
their full identifier:

```json
{
  "version": 1,
  "models": {
    "anthropic/claude-opus-5-5": {
      "input_usd_per_million_tokens": 5,
      "output_usd_per_million_tokens": 25
    }
  }
}
```

A declared price fills in only where a model's provider gives none. A
provider's own price is the truth about what it charges, and is never
overridden.
"""

import json
from pathlib import Path
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from azathoth.providers.exceptions import ProviderSetupError
from azathoth.providers.models import ModelPricing
from azathoth.providers.provider_directory import ProviderModelDirectory
from azathoth.providers.provider_models import ProviderModel

MODEL_PRICES_VARIABLE: Final = "AZATHOTH_MODEL_PRICES"
"""The variable naming the prices document."""

IDENTIFIER_PATTERN: Final = r"^[^/\s]+/\S+$"
"""A model's full identifier: its provider, a slash, and its model."""


class ModelPricesConfigurationError(ProviderSetupError, ValueError):
    """Raised when the prices document cannot be used."""


class ModelPrices(BaseModel):
    """The prices document."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[1] = 1

    models: dict[Annotated[str, Field(pattern=IDENTIFIER_PATTERN)], ModelPricing] = Field(
        default_factory=dict,
    )

    def price(
        self,
        identifier: str,
    ) -> ModelPricing | None:
        """Return the price the document gives one model, or None when it gives none."""

        return self.models.get(identifier)


class PricedModelDirectory:
    """A provider's directory, with the document's price filled in where the provider gives none."""

    def __init__(
        self,
        directory: ProviderModelDirectory,
        prices: ModelPrices,
    ) -> None:
        self._directory = directory
        self._prices = prices

    @property
    def provider(
        self,
    ) -> str:
        """Return the provider of the directory it fills in."""

        return self._directory.provider

    async def models(
        self,
    ) -> tuple[ProviderModel, ...]:
        """Return the provider's models, each priced by the provider or else by the document."""

        return tuple(self._priced(model) for model in await self._directory.models())

    async def model(
        self,
        identifier: str,
    ) -> ProviderModel | None:
        """Return one of the provider's models, priced as `models` prices it."""

        found = await self._directory.model(identifier)

        return None if found is None else self._priced(found)

    def _priced(
        self,
        model: ProviderModel,
    ) -> ProviderModel:
        """Return the model with the document's price, when the provider gives none."""

        if model.pricing is not None:
            return model

        price = self._prices.price(model.identifier)

        return model if price is None else model.model_copy(update={"pricing": price})


class _NamedTwice(ValueError):
    """Raised when one JSON object names the same key twice."""


def load_model_prices(
    path: Path,
) -> ModelPrices:
    """Read the prices document.

    Raises:
        ModelPricesConfigurationError: The file cannot be read, is not JSON,
            names a key twice in one object, or is not a prices document.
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
        return ModelPrices.model_validate(document)
    except ValidationError as exc:
        first = exc.errors(include_url=False, include_input=False)[0]
        location = ".".join(str(part) for part in first["loc"])
        message = str(first["msg"])

        raise _invalid(path, f"{location}: {message}" if location else message) from exc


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
) -> ModelPricesConfigurationError:
    """Return the error for a document that cannot be used."""

    return ModelPricesConfigurationError(
        f"{MODEL_PRICES_VARIABLE} {path} is not a valid prices document: {reason}."
    )


__all__ = [
    "MODEL_PRICES_VARIABLE",
    "ModelPrices",
    "ModelPricesConfigurationError",
    "PricedModelDirectory",
    "load_model_prices",
]
