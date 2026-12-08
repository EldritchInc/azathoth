"""Bootstrap Azathoth runtime composition for the command-line application."""

import asyncio
from collections.abc import Mapping

from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.persistence import repositories
from azathoth.providers import (
    BedrockDriver,
    LanguageModelRegistry,
    ModelCatalog,
    ModelPortfolioLoader,
    ProviderIntegration,
    ProviderModelCatalogSynchronizer,
    ProviderModelObserver,
    boto3_driver,
    provider_directories,
    provider_integrations,
)
from azathoth.runtime import AzathothRuntime
from azathoth.tools import (
    ToolCatalogLoader,
    declared_tool_data_labels,
    refused_tool_side_effects,
)
from azathoth.workflows import (
    WorkflowCatalogLoader,
)


def load_runtime(
    configuration: CliRuntimeConfiguration,
) -> AzathothRuntime:
    """Reconstruct durable configuration and compose an executable runtime.

    The semantic judge rotation is loaded but not resolved: judges are checked
    only when a command asks the runtime for semantic judging, so an unusable
    judge never blocks commands that do not judge semantically.
    """

    models, language_models = discover_providers(configuration)

    return compose_runtime(
        configuration,
        models=models,
        language_models=language_models,
    )


def discover_providers(
    configuration: CliRuntimeConfiguration,
) -> tuple[ModelCatalog, LanguageModelRegistry]:
    """Return the models the configured providers serve now, and what runs them.

    Raises:
        ModelDiscoveryError: A provider that is on could not be discovered.
        ProviderSetupError: A provider is on in a way that cannot be used.
    """

    models = _load_current_models(configuration)

    language_models = _load_language_models(
        configuration=configuration,
        models=models,
    )

    return models, language_models


def compose_runtime(
    configuration: CliRuntimeConfiguration,
    *,
    models: ModelCatalog,
    language_models: LanguageModelRegistry,
) -> AzathothRuntime:
    """Compose a runtime from the database and the providers' models already found.

    Workflows, production states, the portfolio, tools and judges are read
    from the database now; nothing asks a provider. Every model call the
    runtime makes is written to the database's spend ledger (ADR 0164). A child workflow run in
    its parent's process is composed this way, from the models its root run
    found (ADR 0159).
    """

    workflows = WorkflowCatalogLoader(repositories(configuration).workflows).load_catalog()

    production_states = repositories(configuration).production_states.states()

    portfolio = ModelPortfolioLoader(repositories(configuration).portfolio).load_portfolio()

    tool_loader = ToolCatalogLoader(repositories(configuration).tools)

    tools = tool_loader.load_catalog()

    tool_implementations = tool_loader.load_implementation_catalog()

    return AzathothRuntime(
        workflows=workflows,
        production_states=production_states,
        models=models,
        portfolio=portfolio,
        language_models=language_models,
        tools=tools,
        tool_implementations=tool_implementations,
        judges=repositories(configuration).judges.rotation(),
        tool_data_labels=declared_tool_data_labels(repositories(configuration).tool_policies),
        refused_tool_side_effects=refused_tool_side_effects(
            repositories(configuration).tool_policies
        ),
        model_spend=repositories(configuration).model_spend,
        budgets=repositories(configuration).budgets,
    )


def current_models(
    configuration: CliRuntimeConfiguration,
) -> ModelCatalog:
    """Return the models the configured providers serve now, as every command discovers them.

    The service API the command line calls asks this same discovery
    (ADR 0129), so a command sees the same models whichever way it asks.

    Raises:
        ModelDiscoveryError: A provider that is on could not be discovered.
        ProviderSetupError: A provider is on in a way that cannot be used,
            such as Bedrock without the `bedrock` extra, without a region,
            or with a pricing document that cannot be used.
    """

    return _load_current_models(configuration)


def _load_current_models(
    configuration: CliRuntimeConfiguration,
) -> ModelCatalog:
    """Return current provider model state for runtime composition.

    Every provider that is on contributes its models, in the order
    `provider_integrations()` lists them (ADR 0143), each priced by its
    provider or else by the prices document (ADR 0146). With none on, the
    catalog is empty.

    Raises:
        ModelDiscoveryError: A provider that is on could not be discovered.
        ProviderSetupError: A provider is on in a way that cannot be used.
    """

    environment = configuration.provider_environment()

    observers = [
        ProviderModelObserver(
            directory=directory,
            repository=repositories(configuration).provider_observations,
        )
        for directory in provider_directories(
            environment,
            provider_integrations(bedrock_driver=_bedrock_driver),
        )
    ]

    if not observers:
        return ModelCatalog()

    synchronizer = ProviderModelCatalogSynchronizer(observers=observers)

    return asyncio.run(synchronizer.synchronize())


def _load_language_models(
    *,
    configuration: CliRuntimeConfiguration,
    models: ModelCatalog,
) -> LanguageModelRegistry:
    """Construct executable provider implementations for current models.

    Raises:
        ProviderSetupError: A provider is on in a way that cannot be used.
    """

    environment = configuration.provider_environment()

    return LanguageModelRegistry.compose(
        [integration.registry(environment, models) for integration in _enabled(environment)]
    )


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
    """Return the driver that reaches Bedrock: boto3's.

    Raises:
        BedrockUnavailableError: The `bedrock` extra is not installed.
    """

    return boto3_driver()
