"""How a model provider plugs into Azathoth (ADR 0143).

Every provider Azathoth reaches is one `ProviderIntegration`: the variables
it reads, whether they turn it on, the directory that discovers its models,
and the registry that runs them. The command line and the service API both
walk `provider_integrations()`, in its order, so a provider is added in one
place and every way of reaching models finds it.

An integration reads nothing but the environment it is given, and reaches
its provider only when its directory or registry is asked for, so listing
the integrations imports no provider's library.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Final, Protocol

from pydantic import SecretStr

from azathoth.providers.bedrock import BedrockModelRegistryLoader
from azathoth.providers.bedrock_client import (
    AWS_DEFAULT_REGION_VARIABLE,
    AWS_REGION_VARIABLE,
    BedrockClient,
    BedrockDriver,
    boto3_driver,
    configure_bedrock,
)
from azathoth.providers.bedrock_configuration import (
    BEDROCK_ENABLED_VARIABLE,
    BEDROCK_PRICING_VARIABLE,
    BEDROCK_PROVIDER,
    BedrockConfiguration,
    bedrock_enabled,
)
from azathoth.providers.bedrock_directory import BedrockModelDirectory
from azathoth.providers.catalog import ModelCatalog
from azathoth.providers.openrouter_directory import OpenRouterModelDirectory
from azathoth.providers.openrouter_models import OpenRouterConfiguration
from azathoth.providers.openrouter_registry import OpenRouterModelRegistryLoader
from azathoth.providers.provider_directory import ProviderModelDirectory
from azathoth.providers.registry import LanguageModelRegistry

OPENROUTER_PROVIDER: Final = "openrouter"
"""The provider of every OpenRouter model, as in `openrouter/<model>`."""

OPENROUTER_API_KEY_VARIABLE: Final = "OPENROUTER_API_KEY"
"""The variable whose value is the OpenRouter API key."""

BEDROCK_VARIABLES: Final = (
    BEDROCK_ENABLED_VARIABLE,
    BEDROCK_PRICING_VARIABLE,
    AWS_REGION_VARIABLE,
    AWS_DEFAULT_REGION_VARIABLE,
)
"""The variables that configure Bedrock (ADR 0103); boto3 finds AWS's credentials itself."""


class ProviderIntegration(Protocol):
    """One model provider: how it is turned on, discovered and run."""

    @property
    def name(
        self,
    ) -> str:
        """Return the provider, as model identifiers name it: `<name>/<model>`."""

        ...

    @property
    def variables(
        self,
    ) -> tuple[str, ...]:
        """Return the environment variables the integration reads, in documented order."""

        ...

    def enabled(
        self,
        environment: Mapping[str, str],
    ) -> bool:
        """Return whether the environment turns the provider on."""

        ...

    def directory(
        self,
        environment: Mapping[str, str],
    ) -> ProviderModelDirectory:
        """Return the directory that discovers the provider's models.

        Raises:
            ProviderSetupError: The provider is on in a way that cannot be
                used.
            ValueError: The environment does not turn the provider on.
        """

        ...

    def registry(
        self,
        environment: Mapping[str, str],
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Return an executable model for each of the provider's models in the catalog.

        Raises:
            ProviderSetupError: The provider is on in a way that cannot be
                used.
            ValueError: The environment does not turn the provider on.
        """

        ...


@dataclass(
    frozen=True,
    slots=True,
)
class OpenRouterIntegration:
    """OpenRouter, on when `OPENROUTER_API_KEY` holds a key."""

    name: str = OPENROUTER_PROVIDER
    variables: tuple[str, ...] = (OPENROUTER_API_KEY_VARIABLE,)

    def enabled(
        self,
        environment: Mapping[str, str],
    ) -> bool:
        """Return whether the environment holds an OpenRouter key; an empty one is none."""

        return bool(environment.get(OPENROUTER_API_KEY_VARIABLE))

    def directory(
        self,
        environment: Mapping[str, str],
    ) -> ProviderModelDirectory:
        """Return the directory that lists OpenRouter's models.

        Raises:
            ValueError: The environment holds no OpenRouter key.
        """

        return OpenRouterModelDirectory(self._configuration(environment))

    def registry(
        self,
        environment: Mapping[str, str],
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Return an executable model for each OpenRouter model in the catalog.

        Raises:
            ValueError: The environment holds no OpenRouter key.
        """

        return OpenRouterModelRegistryLoader(self._configuration(environment)).load_registry(
            catalog
        )

    def _configuration(
        self,
        environment: Mapping[str, str],
    ) -> OpenRouterConfiguration:
        """Return OpenRouter's configuration, or refuse when it is off."""

        if not self.enabled(environment):
            raise ValueError(f"{OPENROUTER_API_KEY_VARIABLE} is not set, so OpenRouter is off.")

        return OpenRouterConfiguration(api_key=SecretStr(environment[OPENROUTER_API_KEY_VARIABLE]))


@dataclass(
    frozen=True,
    slots=True,
)
class BedrockIntegration:
    """Amazon Bedrock, on when `AZATHOTH_BEDROCK` turns it on (ADR 0103).

    `driver` finds AWS's region and makes Bedrock clients. It is boto3's
    unless a caller gives another, and is called only as Bedrock is reached,
    so an instance that never reaches Bedrock never imports boto3.
    """

    driver: Callable[[], BedrockDriver] = boto3_driver
    name: str = BEDROCK_PROVIDER
    variables: tuple[str, ...] = BEDROCK_VARIABLES

    def enabled(
        self,
        environment: Mapping[str, str],
    ) -> bool:
        """Return whether `AZATHOTH_BEDROCK` turns Bedrock on."""

        return bedrock_enabled(environment)

    def directory(
        self,
        environment: Mapping[str, str],
    ) -> ProviderModelDirectory:
        """Return the directory that lists the models of Bedrock's region.

        Raises:
            BedrockUnavailableError: The `bedrock` extra is not installed.
            BedrockConfigurationError: No region is configured, or the
                pricing document cannot be used.
            ValueError: The environment does not turn Bedrock on.
        """

        configuration, client = self._reach(environment)

        return BedrockModelDirectory(configuration, client)

    def registry(
        self,
        environment: Mapping[str, str],
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Return an executable model for each Bedrock model in the catalog, at its price.

        Raises:
            BedrockUnavailableError: The `bedrock` extra is not installed.
            BedrockConfigurationError: No region is configured, or the
                pricing document cannot be used.
            ValueError: The environment does not turn Bedrock on.
        """

        _, client = self._reach(environment)

        return BedrockModelRegistryLoader(client).load_registry(catalog)

    def _reach(
        self,
        environment: Mapping[str, str],
    ) -> tuple[BedrockConfiguration, BedrockClient]:
        """Return Bedrock's configuration and a client for it, or refuse when it is off."""

        if not self.enabled(environment):
            raise ValueError(f"{BEDROCK_ENABLED_VARIABLE} is not set, so Bedrock is off.")

        driver = self.driver()
        configuration = configure_bedrock(environment, driver=driver)

        assert configuration is not None

        return configuration, driver.client(configuration)


def provider_integrations(
    *,
    bedrock_driver: Callable[[], BedrockDriver] = boto3_driver,
) -> tuple[ProviderIntegration, ...]:
    """Return every provider Azathoth can reach, in the order their models are listed.

    `bedrock_driver` is how Bedrock is reached; the command line and the
    service API each pass their own, so a test can put a fake in its place.
    """

    return (
        OpenRouterIntegration(),
        BedrockIntegration(driver=bedrock_driver),
    )


def provider_environment(
    openrouter_api_key: SecretStr | None,
    variables: Iterable[tuple[str, str]] = (),
) -> dict[str, str]:
    """Return the environment the integrations read: the variables given, and OpenRouter's key."""

    environment = dict(variables)

    if openrouter_api_key is not None:
        environment[OPENROUTER_API_KEY_VARIABLE] = openrouter_api_key.get_secret_value()

    return environment


__all__ = [
    "BEDROCK_VARIABLES",
    "OPENROUTER_API_KEY_VARIABLE",
    "OPENROUTER_PROVIDER",
    "BedrockIntegration",
    "OpenRouterIntegration",
    "ProviderIntegration",
    "provider_environment",
    "provider_integrations",
]
