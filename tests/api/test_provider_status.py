"""Contract tests for saying which model providers an instance reaches (ADR 0154).

Each provider Azathoth knows is listed, in order, with whether the
instance's settings turn it on, the names of the variables it reads and
its guide. No provider is reached, and no variable's value is ever told.
"""

from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

import pytest

from azathoth import api
from azathoth.api.provider_status import GUIDES, PROVIDER_GUIDES
from azathoth.persistence.repositories import open_repositories

ROOT = Path(__file__).parents[2]

KNOWN = (
    "openrouter",
    "bedrock",
    "ai-gateway",
    "local",
    "ollama",
    "anthropic",
    "openai",
    "google",
    "mistral",
    "xai",
    "nanogpt",
)

SECRETS = {
    "OPENROUTER_API_KEY": "sk-or-never-told",
    "AI_GATEWAY_API_KEY": "gw-never-told",
    "AZATHOTH_BEDROCK": "1",
    "AWS_REGION": "mars-north-9",
    "AZATHOTH_OLLAMA": "1",
    "OLLAMA_HOST": "http://ollama.example.internal:11434",
}


InstanceOf = Callable[[Mapping[str, str]], api.Azathoth]
"""Make an instance whose settings the environment given makes."""


@pytest.fixture
def instance_of(
    tmp_path: Path,
) -> Iterator[InstanceOf]:
    """Return a maker of instances whose settings the environment given makes."""

    opened: list[api.Azathoth] = []

    def make(environment: Mapping[str, str]) -> api.Azathoth:
        instance = api.Azathoth(
            open_repositories(tmp_path / "azathoth.db"),
            providers=api.ProviderSettings.from_environment(environment),
        )
        opened.append(instance)

        return instance

    yield make

    for instance in opened:
        instance.close()


def listed(
    instance_of: InstanceOf,
    environment: Mapping[str, str],
) -> tuple[api.ProviderStatus, ...]:
    """Return the providers an instance made from the environment lists."""

    return instance_of(environment).providers.list()


def test_every_provider_is_listed_in_order_with_its_variables_and_guide(
    instance_of: InstanceOf,
) -> None:
    providers = listed(instance_of, {})

    assert tuple(provider.name for provider in providers) == KNOWN
    assert providers[0] == api.ProviderStatus(
        name="openrouter",
        enabled=False,
        variables=("OPENROUTER_API_KEY",),
        guide="https://github.com/EldritchInc/azathoth/blob/main/docs/openrouter.md",
    )
    assert {provider.name: provider.variables for provider in providers}["ollama"] == (
        "AZATHOTH_OLLAMA",
        "OLLAMA_HOST",
    )


def test_every_guide_is_a_page_of_the_documentation() -> None:
    assert set(PROVIDER_GUIDES) == set(KNOWN)

    for page in PROVIDER_GUIDES.values():
        assert (ROOT / "docs" / page).is_file(), page

    assert GUIDES == "https://github.com/EldritchInc/azathoth/blob/main/docs/"


def test_an_instance_given_no_settings_reaches_no_provider(
    instance_of: InstanceOf,
) -> None:
    assert not any(provider.enabled for provider in listed(instance_of, {}))


def test_a_provider_is_on_when_the_instances_settings_turn_it_on(
    instance_of: InstanceOf,
) -> None:
    enabled = {provider.name for provider in listed(instance_of, SECRETS) if provider.enabled}

    assert enabled == {"openrouter", "ai-gateway", "bedrock", "ollama"}


def test_an_empty_key_turns_nothing_on(
    instance_of: InstanceOf,
) -> None:
    providers = listed(instance_of, {"OPENROUTER_API_KEY": ""})

    assert not any(provider.enabled for provider in providers)


def test_no_value_a_variable_holds_is_ever_told(
    instance_of: InstanceOf,
) -> None:
    told = "".join(provider.model_dump_json() for provider in listed(instance_of, SECRETS))

    for value in SECRETS.values():
        if value != "1":
            assert value not in told, value


def test_a_closed_instance_says_nothing(
    instance_of: InstanceOf,
) -> None:
    instance = instance_of({})
    instance.close()

    with pytest.raises(api.InstanceClosedError):
        instance.providers.list()
