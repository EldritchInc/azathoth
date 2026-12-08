"""The wiki Azathoth's environment configures, as wiki tools reach it (ADR 0165)."""

from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.persistence import local_repositories
from azathoth.wiki import WikiAccess


def environment_wiki() -> WikiAccess:
    """Return the wiki this process's environment configures, read afresh for each call."""

    stores = local_repositories(CliRuntimeConfiguration.from_environment())

    return WikiAccess(stores.wiki, stores.run_memory, stores.wiki_grants)


__all__ = ["environment_wiki"]
