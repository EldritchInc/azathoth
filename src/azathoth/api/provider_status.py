"""Which model providers an instance reaches, and how each is turned on (ADR 0154).

Each provider is named as model identifiers name it, with whether the
instance's settings turn it on, the names of the environment variables it
reads, and its guide. A variable's value is never read here, so nothing
held in one, a key, a region or a URL, can be told.
"""

from collections.abc import Mapping
from typing import Final

from azathoth.api.browsing import RepositoriesAccess
from azathoth.api.models import ProviderStatus
from azathoth.api.providers import ProviderSettings
from azathoth.providers import provider_integrations

GUIDES: Final = "https://github.com/EldritchInc/azathoth/blob/main/docs/"
"""Where every provider's guide is."""

PROVIDER_GUIDES: Final[Mapping[str, str]] = {
    "openrouter": "openrouter.md",
    "bedrock": "bedrock.md",
    "ai-gateway": "ai-gateway.md",
    "local": "local-models.md",
    "ollama": "local-models.md",
    "anthropic": "anthropic.md",
    "openai": "openai.md",
    "google": "google.md",
    "mistral": "mistral.md",
    "xai": "xai.md",
    "nanogpt": "nanogpt.md",
}
"""The guide of each provider, in the repository's `docs`."""


def provider_statuses(
    settings: ProviderSettings,
) -> tuple[ProviderStatus, ...]:
    """Return every provider Azathoth knows, in order, with whether the settings turn it on.

    No provider is reached, and no variable's value is returned. Bedrock's
    driver is looked up only as Bedrock is reached, so boto3 is not needed.
    """

    environment = settings.provider_environment()

    return tuple(
        ProviderStatus(
            name=integration.name,
            enabled=integration.enabled(environment),
            variables=tuple(integration.variables),
            guide=(
                f"{GUIDES}{PROVIDER_GUIDES[integration.name]}"
                if integration.name in PROVIDER_GUIDES
                else None
            ),
        )
        for integration in provider_integrations()
    )


class Providers:
    """The model providers an instance knows, and which of them it reaches."""

    def __init__(
        self,
        repositories: RepositoriesAccess,
        settings: ProviderSettings,
    ) -> None:
        """Say which providers `settings` turn on, while the instance is open."""

        self._repositories = repositories
        self._settings = settings

    def list(
        self,
    ) -> tuple[ProviderStatus, ...]:
        """Return every provider Azathoth knows, in order, and whether this instance reaches it.

        Each names the environment variables that turn it on and configure
        it, and its guide. No provider is reached, and no variable's value
        is returned: a key, a region or a URL is never told. An instance
        made with its own model directories, as tests make one, reaches
        only those, and says every provider is off.

        It is the `read_portfolio` action (ADR 0134).

        Raises:
            InstanceClosedError: The instance was closed.
        """

        self._repositories()

        return provider_statuses(self._settings)


__all__ = [
    "GUIDES",
    "PROVIDER_GUIDES",
    "Providers",
    "provider_statuses",
]
