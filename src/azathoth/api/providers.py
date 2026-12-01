"""Which model providers an instance reaches (ADR 0120, ADR 0143).

An instance reaches no provider unless it is given `ProviderSettings`, and
reaches those only when a call needs to know what they serve: opening never
imports boto3 or calls a provider. The providers are the integrations
`provider_integrations()` lists, the same ones the command line reaches.
"""

import os
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, SecretStr

from azathoth.api.errors import ProviderConfigurationError
from azathoth.providers import (
    BEDROCK_VARIABLES,
    OPENROUTER_API_KEY_VARIABLE,
    BedrockDriver,
    LanguageModelRegistry,
    ModelCatalog,
    ProviderIntegration,
    ProviderModelDirectory,
    ProviderSetupError,
    bedrock_enabled,
    boto3_driver,
    provider_directories,
    provider_environment,
    provider_integrations,
    provider_secrets,
)


class ProviderSettings(BaseModel):
    """The providers an instance may ask for models, and how to reach them.

    OpenRouter is on when it has a key. Bedrock is on when its environment
    turns it on, as `AZATHOTH_BEDROCK` does for the command line. Every
    other provider's variables, such as the AI Gateway's key, are kept in
    `provider_secrets`, never printed (ADR 0144). With none on, an instance
    serves no models.
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    openrouter_api_key: SecretStr | None = None

    bedrock_environment: tuple[tuple[str, str], ...] = ()

    provider_secrets: tuple[tuple[str, SecretStr], ...] = ()

    @classmethod
    def from_environment(
        cls,
        environment: Mapping[str, str] | None = None,
    ) -> "ProviderSettings":
        """Return the settings the environment gives, as the command line reads them.

        An empty `OPENROUTER_API_KEY` leaves OpenRouter off. The Bedrock
        variables are kept only while `AZATHOTH_BEDROCK` turns Bedrock on.
        """

        values = os.environ if environment is None else environment

        key = values.get(OPENROUTER_API_KEY_VARIABLE)

        return cls(
            openrouter_api_key=SecretStr(key) if key else None,
            bedrock_environment=(
                tuple((name, values[name]) for name in BEDROCK_VARIABLES if name in values)
                if bedrock_enabled(values)
                else ()
            ),
            provider_secrets=provider_secrets(values),
        )

    def provider_environment(
        self,
    ) -> dict[str, str]:
        """Return the variables the settings hold, as the integrations read them (ADR 0143)."""

        return provider_environment(
            self.openrouter_api_key,
            self.bedrock_environment,
            secrets=self.provider_secrets,
        )


def model_directories(
    settings: ProviderSettings,
) -> tuple[ProviderModelDirectory, ...]:
    """Return the directory of each provider the settings turn on, in the integrations' order.

    Raises:
        ProviderConfigurationError: A provider is on in a way that cannot be
            used, such as Bedrock without the `bedrock` extra, without a
            region, or with a pricing document that cannot be used; or the
            prices document cannot be used (ADR 0146).
    """

    environment = settings.provider_environment()

    try:
        return provider_directories(
            environment,
            provider_integrations(bedrock_driver=_bedrock_driver),
        )
    except ProviderSetupError as exc:
        raise ProviderConfigurationError(str(exc)) from exc


def language_models(
    settings: ProviderSettings,
    models: ModelCatalog,
) -> LanguageModelRegistry:
    """Return the executable models the settings' providers serve, for the models discovered.

    Raises:
        ProviderConfigurationError: A provider is on in a way that cannot be
            used.
    """

    environment = settings.provider_environment()

    try:
        registries = [
            integration.registry(environment, models) for integration in _enabled(environment)
        ]
    except ProviderSetupError as exc:
        raise ProviderConfigurationError(str(exc)) from exc

    return LanguageModelRegistry.compose(registries)


def _enabled(
    environment: Mapping[str, str],
) -> tuple[ProviderIntegration, ...]:
    """Return the integrations the environment turns on, in order."""

    return tuple(
        integration
        for integration in provider_integrations(bedrock_driver=_bedrock_driver)
        if integration.enabled(environment)
    )


def _bedrock_driver() -> BedrockDriver:
    """Return boto3's driver, looked up only as Bedrock is reached.

    Raises:
        BedrockUnavailableError: The `bedrock` extra is not installed.
    """

    return boto3_driver()


__all__ = [
    "BEDROCK_VARIABLES",
    "OPENROUTER_API_KEY_VARIABLE",
    "ProviderSettings",
    "language_models",
    "model_directories",
]
