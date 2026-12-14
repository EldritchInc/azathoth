"""How a model provider plugs into Azathoth (ADR 0143).

Every provider Azathoth reaches is one `ProviderIntegration`: the variables
it reads, whether they turn it on, the directory that discovers its models,
and the registry that runs them. The command line and the service API both
walk `provider_integrations()`, in its order, so a provider is added in one
place and every way of reaching models finds it. A provider added since
OpenRouter and Bedrock keeps its variables as secrets beside them.

An integration reads nothing but the environment it is given, and reaches
its provider only when its directory or registry is asked for, so listing
the integrations imports no provider's library. Every hosted provider gives
a model call as long as `AZATHOTH_MODEL_TIMEOUT_SECONDS` says, 600 seconds
when it is not set; a local server keeps its own.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol

from pydantic import SecretStr

from azathoth.providers.ai_gateway import (
    AI_GATEWAY_API_KEY_VARIABLE,
    AI_GATEWAY_PROVIDER,
    AIGatewayModelDirectory,
    AIGatewayModelRegistryLoader,
    ai_gateway_configuration,
)
from azathoth.providers.anthropic import (
    ANTHROPIC_API_KEY_VARIABLE,
    ANTHROPIC_PROVIDER,
    AnthropicConfiguration,
    AnthropicModelDirectory,
    AnthropicModelRegistryLoader,
)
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
from azathoth.providers.google import (
    GEMINI_API_KEY_VARIABLE,
    GOOGLE_PROVIDER,
    GoogleModelDirectory,
    GoogleModelRegistryLoader,
)
from azathoth.providers.local_models import (
    LOCAL_MODELS_VARIABLE,
    LOCAL_PROVIDER,
    LocalModels,
    load_local_models,
)
from azathoth.providers.local_servers import (
    LocalModelDirectory,
    LocalModelRegistryLoader,
    local_key_variables,
    local_models_path,
)
from azathoth.providers.mistral import (
    MISTRAL_API_KEY_VARIABLE,
    MISTRAL_PROVIDER,
    MistralModelDirectory,
    MistralModelRegistryLoader,
)
from azathoth.providers.model_prices import (
    MODEL_PRICES_VARIABLE,
    PricedModelDirectory,
    load_model_prices,
)
from azathoth.providers.model_timeouts import MODEL_TIMEOUT_VARIABLE, model_timeout_seconds
from azathoth.providers.nanogpt import (
    NANOGPT_API_KEY_VARIABLE,
    NANOGPT_PROVIDER,
    NanoGPTModelDirectory,
    NanoGPTModelRegistryLoader,
)
from azathoth.providers.ollama import (
    OLLAMA_ENABLED_VARIABLE,
    OLLAMA_HOST_VARIABLE,
    OLLAMA_PROVIDER,
    OllamaModelDirectory,
    OllamaModelRegistryLoader,
    ollama_base_url,
    ollama_enabled,
)
from azathoth.providers.openai import (
    OPENAI_API_KEY_VARIABLE,
    OPENAI_PROVIDER,
    OpenAIModelDirectory,
    OpenAIModelRegistryLoader,
    openai_configuration,
)
from azathoth.providers.openai_compatible import OpenAICompatibleConfiguration
from azathoth.providers.openrouter_directory import OpenRouterModelDirectory
from azathoth.providers.openrouter_models import OpenRouterConfiguration
from azathoth.providers.openrouter_registry import OpenRouterModelRegistryLoader
from azathoth.providers.provider_directory import ProviderModelDirectory
from azathoth.providers.registry import LanguageModelRegistry
from azathoth.providers.xai import (
    XAI_API_KEY_VARIABLE,
    XAI_PROVIDER,
    XAIModelDirectory,
    XAIModelRegistryLoader,
)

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

PROVIDERS_WITH_FIELDS: Final = frozenset({OPENROUTER_PROVIDER, BEDROCK_PROVIDER})
"""The providers whose variables the settings keep in fields of their own.

Every other provider's variables are kept together, each as a secret, so
none is ever printed; `provider_secrets` collects them.
"""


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

        return OpenRouterConfiguration(
            api_key=SecretStr(environment[OPENROUTER_API_KEY_VARIABLE]),
            timeout_seconds=model_timeout_seconds(environment),
        )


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


@dataclass(
    frozen=True,
    slots=True,
)
class AIGatewayIntegration:
    """The Vercel AI Gateway, on when `AI_GATEWAY_API_KEY` holds a key (ADR 0144)."""

    name: str = AI_GATEWAY_PROVIDER
    variables: tuple[str, ...] = (AI_GATEWAY_API_KEY_VARIABLE,)

    def enabled(
        self,
        environment: Mapping[str, str],
    ) -> bool:
        """Return whether the environment holds a Gateway key; an empty one is none."""

        return bool(environment.get(AI_GATEWAY_API_KEY_VARIABLE))

    def directory(
        self,
        environment: Mapping[str, str],
    ) -> ProviderModelDirectory:
        """Return the directory that lists the Gateway's language models.

        Raises:
            ValueError: The environment holds no Gateway key.
        """

        return AIGatewayModelDirectory(self._configuration(environment))

    def registry(
        self,
        environment: Mapping[str, str],
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Return an executable model for each Gateway model in the catalog.

        Raises:
            ValueError: The environment holds no Gateway key.
        """

        return AIGatewayModelRegistryLoader(self._configuration(environment)).load_registry(catalog)

    def _configuration(
        self,
        environment: Mapping[str, str],
    ) -> OpenAICompatibleConfiguration:
        """Return the Gateway's configuration, or refuse when it is off."""

        if not self.enabled(environment):
            raise ValueError(f"{AI_GATEWAY_API_KEY_VARIABLE} is not set, so the AI Gateway is off.")

        return ai_gateway_configuration(
            environment[AI_GATEWAY_API_KEY_VARIABLE],
            timeout_seconds=model_timeout_seconds(environment),
        )


@dataclass(
    frozen=True,
    slots=True,
)
class LocalIntegration:
    """Servers on your own hardware, on when `AZATHOTH_LOCAL_MODELS` names a document (ADR 0145).

    The document is read each time a directory or registry is asked for, so
    a change to it is seen by the next command.
    """

    name: str = LOCAL_PROVIDER
    variables: tuple[str, ...] = (LOCAL_MODELS_VARIABLE,)

    def enabled(
        self,
        environment: Mapping[str, str],
    ) -> bool:
        """Return whether the environment names a local models document."""

        return local_models_path(environment) is not None

    def directory(
        self,
        environment: Mapping[str, str],
    ) -> ProviderModelDirectory:
        """Return the directory that lists what the declared servers have loaded.

        Raises:
            LocalModelsConfigurationError: The document cannot be used, or a
                server's key variable is not set.
            ValueError: The environment names no document.
        """

        return LocalModelDirectory(self._document(environment), environment)

    def registry(
        self,
        environment: Mapping[str, str],
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Return an executable model for each local model in the catalog.

        Raises:
            LocalModelsConfigurationError: The document cannot be used, or a
                server's key variable is not set.
            ValueError: The environment names no document.
        """

        return LocalModelRegistryLoader(self._document(environment), environment).load_registry(
            catalog
        )

    def _document(
        self,
        environment: Mapping[str, str],
    ) -> LocalModels:
        """Read the document, or refuse when none is named."""

        path = local_models_path(environment)

        if path is None:
            raise ValueError(f"{LOCAL_MODELS_VARIABLE} is not set, so local servers are off.")

        return load_local_models(path)


@dataclass(
    frozen=True,
    slots=True,
)
class OllamaIntegration:
    """Ollama, on when `AZATHOTH_OLLAMA` turns it on (ADR 0145).

    Its models are free at the margin unless the local models document, when
    `AZATHOTH_LOCAL_MODELS` names one, prices them.
    """

    name: str = OLLAMA_PROVIDER
    variables: tuple[str, ...] = (OLLAMA_ENABLED_VARIABLE, OLLAMA_HOST_VARIABLE)

    def enabled(
        self,
        environment: Mapping[str, str],
    ) -> bool:
        """Return whether `AZATHOTH_OLLAMA` turns Ollama on."""

        return ollama_enabled(environment)

    def directory(
        self,
        environment: Mapping[str, str],
    ) -> ProviderModelDirectory:
        """Return the directory that lists Ollama's models, priced.

        Raises:
            LocalModelsConfigurationError: A local models document is named
                and cannot be used.
            ValueError: The environment does not turn Ollama on.
        """

        self._require_on(environment)
        path = local_models_path(environment)

        return OllamaModelDirectory(
            ollama_base_url(environment),
            prices=load_local_models(path) if path is not None else None,
        )

    def registry(
        self,
        environment: Mapping[str, str],
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Return an executable model for each Ollama model in the catalog.

        Raises:
            ValueError: The environment does not turn Ollama on.
        """

        self._require_on(environment)

        return OllamaModelRegistryLoader(ollama_base_url(environment)).load_registry(catalog)

    def _require_on(
        self,
        environment: Mapping[str, str],
    ) -> None:
        """Refuse when Ollama is off."""

        if not self.enabled(environment):
            raise ValueError(f"{OLLAMA_ENABLED_VARIABLE} is not set, so Ollama is off.")


@dataclass(
    frozen=True,
    slots=True,
)
class AnthropicIntegration:
    """Anthropic, reached directly, on when `ANTHROPIC_API_KEY` holds a key (ADR 0147)."""

    name: str = ANTHROPIC_PROVIDER
    variables: tuple[str, ...] = (ANTHROPIC_API_KEY_VARIABLE,)

    def enabled(
        self,
        environment: Mapping[str, str],
    ) -> bool:
        """Return whether the environment holds an Anthropic key; an empty one is none."""

        return bool(environment.get(ANTHROPIC_API_KEY_VARIABLE))

    def directory(
        self,
        environment: Mapping[str, str],
    ) -> ProviderModelDirectory:
        """Return the directory that lists Anthropic's models.

        Raises:
            ValueError: The environment holds no Anthropic key.
        """

        return AnthropicModelDirectory(self._configuration(environment))

    def registry(
        self,
        environment: Mapping[str, str],
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Return an executable model for each Anthropic model in the catalog.

        Raises:
            ValueError: The environment holds no Anthropic key.
        """

        return AnthropicModelRegistryLoader(self._configuration(environment)).load_registry(catalog)

    def _configuration(
        self,
        environment: Mapping[str, str],
    ) -> AnthropicConfiguration:
        """Return Anthropic's configuration, or refuse when it is off."""

        if not self.enabled(environment):
            raise ValueError(f"{ANTHROPIC_API_KEY_VARIABLE} is not set, so Anthropic is off.")

        return AnthropicConfiguration(
            api_key=SecretStr(environment[ANTHROPIC_API_KEY_VARIABLE]),
            timeout_seconds=model_timeout_seconds(environment),
        )


@dataclass(
    frozen=True,
    slots=True,
)
class OpenAIIntegration:
    """OpenAI, reached directly, on when `OPENAI_API_KEY` holds a key (ADR 0148)."""

    name: str = OPENAI_PROVIDER
    variables: tuple[str, ...] = (OPENAI_API_KEY_VARIABLE,)

    def enabled(
        self,
        environment: Mapping[str, str],
    ) -> bool:
        """Return whether the environment holds an OpenAI key; an empty one is none."""

        return bool(environment.get(OPENAI_API_KEY_VARIABLE))

    def directory(
        self,
        environment: Mapping[str, str],
    ) -> ProviderModelDirectory:
        """Return the directory that lists OpenAI's models that chat.

        Raises:
            ValueError: The environment holds no OpenAI key.
        """

        return OpenAIModelDirectory(self._configuration(environment))

    def registry(
        self,
        environment: Mapping[str, str],
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Return an executable model for each OpenAI model in the catalog.

        Raises:
            ValueError: The environment holds no OpenAI key.
        """

        return OpenAIModelRegistryLoader(self._configuration(environment)).load_registry(catalog)

    def _configuration(
        self,
        environment: Mapping[str, str],
    ) -> OpenAICompatibleConfiguration:
        """Return OpenAI's configuration, or refuse when it is off."""

        if not self.enabled(environment):
            raise ValueError(f"{OPENAI_API_KEY_VARIABLE} is not set, so OpenAI is off.")

        return openai_configuration(
            environment[OPENAI_API_KEY_VARIABLE],
            timeout_seconds=model_timeout_seconds(environment),
        )


@dataclass(
    frozen=True,
    slots=True,
)
class GoogleIntegration:
    """Google's Gemini API, reached directly, on when `GEMINI_API_KEY` holds a key (ADR 0148)."""

    name: str = GOOGLE_PROVIDER
    variables: tuple[str, ...] = (GEMINI_API_KEY_VARIABLE,)

    def enabled(
        self,
        environment: Mapping[str, str],
    ) -> bool:
        """Return whether the environment holds a Gemini key; an empty one is none."""

        return bool(environment.get(GEMINI_API_KEY_VARIABLE))

    def directory(
        self,
        environment: Mapping[str, str],
    ) -> ProviderModelDirectory:
        """Return the directory that lists Google's models that chat.

        Raises:
            ValueError: The environment holds no Gemini key.
        """

        return GoogleModelDirectory(self._key(environment))

    def registry(
        self,
        environment: Mapping[str, str],
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Return an executable model for each Google model in the catalog.

        Raises:
            ValueError: The environment holds no Gemini key.
        """

        return GoogleModelRegistryLoader(
            self._key(environment),
            timeout_seconds=model_timeout_seconds(environment),
        ).load_registry(catalog)

    def _key(
        self,
        environment: Mapping[str, str],
    ) -> SecretStr:
        """Return the Gemini key, or refuse when Google is off."""

        if not self.enabled(environment):
            raise ValueError(f"{GEMINI_API_KEY_VARIABLE} is not set, so Google is off.")

        return SecretStr(environment[GEMINI_API_KEY_VARIABLE])


@dataclass(
    frozen=True,
    slots=True,
)
class MistralIntegration:
    """Mistral, reached directly, on when `MISTRAL_API_KEY` holds a key (ADR 0148)."""

    name: str = MISTRAL_PROVIDER
    variables: tuple[str, ...] = (MISTRAL_API_KEY_VARIABLE,)

    def enabled(
        self,
        environment: Mapping[str, str],
    ) -> bool:
        """Return whether the environment holds a Mistral key; an empty one is none."""

        return bool(environment.get(MISTRAL_API_KEY_VARIABLE))

    def directory(
        self,
        environment: Mapping[str, str],
    ) -> ProviderModelDirectory:
        """Return the directory that lists Mistral's models that chat.

        Raises:
            ValueError: The environment holds no Mistral key.
        """

        return MistralModelDirectory(self._key(environment))

    def registry(
        self,
        environment: Mapping[str, str],
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Return an executable model for each Mistral model in the catalog.

        Raises:
            ValueError: The environment holds no Mistral key.
        """

        return MistralModelRegistryLoader(
            self._key(environment),
            timeout_seconds=model_timeout_seconds(environment),
        ).load_registry(catalog)

    def _key(
        self,
        environment: Mapping[str, str],
    ) -> SecretStr:
        """Return the Mistral key, or refuse when Mistral is off."""

        if not self.enabled(environment):
            raise ValueError(f"{MISTRAL_API_KEY_VARIABLE} is not set, so Mistral is off.")

        return SecretStr(environment[MISTRAL_API_KEY_VARIABLE])


@dataclass(
    frozen=True,
    slots=True,
)
class XAIIntegration:
    """xAI, reached directly, on when `XAI_API_KEY` holds a key (ADR 0148)."""

    name: str = XAI_PROVIDER
    variables: tuple[str, ...] = (XAI_API_KEY_VARIABLE,)

    def enabled(
        self,
        environment: Mapping[str, str],
    ) -> bool:
        """Return whether the environment holds an xAI key; an empty one is none."""

        return bool(environment.get(XAI_API_KEY_VARIABLE))

    def directory(
        self,
        environment: Mapping[str, str],
    ) -> ProviderModelDirectory:
        """Return the directory that lists xAI's models that chat.

        Raises:
            ValueError: The environment holds no xAI key.
        """

        return XAIModelDirectory(self._key(environment))

    def registry(
        self,
        environment: Mapping[str, str],
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Return an executable model for each xAI model in the catalog.

        Raises:
            ValueError: The environment holds no xAI key.
        """

        return XAIModelRegistryLoader(
            self._key(environment),
            timeout_seconds=model_timeout_seconds(environment),
        ).load_registry(catalog)

    def _key(
        self,
        environment: Mapping[str, str],
    ) -> SecretStr:
        """Return the xAI key, or refuse when xAI is off."""

        if not self.enabled(environment):
            raise ValueError(f"{XAI_API_KEY_VARIABLE} is not set, so xAI is off.")

        return SecretStr(environment[XAI_API_KEY_VARIABLE])


@dataclass(
    frozen=True,
    slots=True,
)
class NanoGPTIntegration:
    """NanoGPT, on when `NANOGPT_API_KEY` holds a key (ADR 0148)."""

    name: str = NANOGPT_PROVIDER
    variables: tuple[str, ...] = (NANOGPT_API_KEY_VARIABLE,)

    def enabled(
        self,
        environment: Mapping[str, str],
    ) -> bool:
        """Return whether the environment holds a NanoGPT key; an empty one is none."""

        return bool(environment.get(NANOGPT_API_KEY_VARIABLE))

    def directory(
        self,
        environment: Mapping[str, str],
    ) -> ProviderModelDirectory:
        """Return the directory that lists NanoGPT's available models.

        Raises:
            ValueError: The environment holds no NanoGPT key.
        """

        return NanoGPTModelDirectory(self._key(environment))

    def registry(
        self,
        environment: Mapping[str, str],
        catalog: ModelCatalog,
    ) -> LanguageModelRegistry:
        """Return an executable model for each NanoGPT model in the catalog.

        Raises:
            ValueError: The environment holds no NanoGPT key.
        """

        return NanoGPTModelRegistryLoader(
            self._key(environment),
            timeout_seconds=model_timeout_seconds(environment),
        ).load_registry(catalog)

    def _key(
        self,
        environment: Mapping[str, str],
    ) -> SecretStr:
        """Return the NanoGPT key, or refuse when NanoGPT is off."""

        if not self.enabled(environment):
            raise ValueError(f"{NANOGPT_API_KEY_VARIABLE} is not set, so NanoGPT is off.")

        return SecretStr(environment[NANOGPT_API_KEY_VARIABLE])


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
        AIGatewayIntegration(),
        LocalIntegration(),
        OllamaIntegration(),
        AnthropicIntegration(),
        OpenAIIntegration(),
        GoogleIntegration(),
        MistralIntegration(),
        XAIIntegration(),
        NanoGPTIntegration(),
    )


def provider_environment(
    openrouter_api_key: SecretStr | None,
    variables: Iterable[tuple[str, str]] = (),
    *,
    secrets: Iterable[tuple[str, SecretStr]] = (),
) -> dict[str, str]:
    """Return the environment the integrations read.

    It holds the variables given, the secrets given, and OpenRouter's key.
    """

    environment = dict(variables)

    for name, value in secrets:
        environment[name] = value.get_secret_value()

    if openrouter_api_key is not None:
        environment[OPENROUTER_API_KEY_VARIABLE] = openrouter_api_key.get_secret_value()

    return environment


def provider_directories(
    environment: Mapping[str, str],
    integrations: Sequence[ProviderIntegration],
) -> tuple[ProviderModelDirectory, ...]:
    """Return the directory of each integration the environment turns on, in order.

    When `AZATHOTH_MODEL_PRICES` names a prices document, each directory
    fills in the document's price for a model its provider gives none
    (ADR 0146). The document is read only when some provider is on.

    Raises:
        ProviderSetupError: A provider is on in a way that cannot be used,
            or the prices document cannot be used.
    """

    directories = tuple(
        integration.directory(environment)
        for integration in integrations
        if integration.enabled(environment)
    )
    named = environment.get(MODEL_PRICES_VARIABLE, "").strip()

    if not directories or not named:
        return directories

    prices = load_model_prices(Path(named).expanduser())

    return tuple(PricedModelDirectory(directory, prices) for directory in directories)


def provider_secrets(
    environment: Mapping[str, str],
) -> tuple[tuple[str, SecretStr], ...]:
    """Return the set variables of every provider without fields of its own, as secrets.

    They are each integration's variables, `AZATHOTH_MODEL_PRICES`,
    `AZATHOTH_MODEL_TIMEOUT_SECONDS`, and the variables the local models
    document names for its servers' keys (ADR 0145). An empty variable is
    not kept, as an empty key turns no provider on.
    """

    names = [
        name
        for integration in provider_integrations()
        if integration.name not in PROVIDERS_WITH_FIELDS
        for name in integration.variables
    ]
    names.append(MODEL_PRICES_VARIABLE)
    names.append(MODEL_TIMEOUT_VARIABLE)
    names.extend(local_key_variables(environment))

    return tuple(
        (name, SecretStr(environment[name]))
        for name in dict.fromkeys(names)
        if environment.get(name)
    )


__all__ = [
    "BEDROCK_VARIABLES",
    "OPENROUTER_API_KEY_VARIABLE",
    "OPENROUTER_PROVIDER",
    "PROVIDERS_WITH_FIELDS",
    "AIGatewayIntegration",
    "AnthropicIntegration",
    "BedrockIntegration",
    "GoogleIntegration",
    "LocalIntegration",
    "MistralIntegration",
    "NanoGPTIntegration",
    "OllamaIntegration",
    "OpenAIIntegration",
    "OpenRouterIntegration",
    "XAIIntegration",
    "ProviderIntegration",
    "provider_directories",
    "provider_environment",
    "provider_integrations",
    "provider_secrets",
]
