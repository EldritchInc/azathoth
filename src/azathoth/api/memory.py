"""What a step of an instance's repositories reads and writes: its wiki and mutable context.

Kept apart from the wiki's calls so that the runners the service API makes
can be given their repositories' memory without importing the calls
themselves (ADR 0172).
"""

from azathoth.persistence.repositories import Repositories
from azathoth.wiki import WikiAccess, WikiRole, WorkflowRevision
from azathoth.workflows import MemoryAccess


def role_in_production(
    repositories: Repositories,
    role: WikiRole,
) -> WorkflowRevision | None:
    """Return the revision of a role's workflow in production, or None when there is none."""

    setting = repositories.wiki_workflows.current(role)

    if setting is None or setting.workflow_id is None:
        return None

    state = repositories.production_states.get(setting.workflow_id)

    if state is None or state.specification_revision is None:
        return None

    return WorkflowRevision(workflow_id=setting.workflow_id, revision=state.specification_revision)


def access_of(
    repositories: Repositories,
) -> WikiAccess:
    """Return what reaches the wiki of these repositories, its weigher the one in production."""

    return WikiAccess(
        repositories.wiki,
        repositories.run_memory,
        repositories.wiki_grants,
        weigher=lambda: role_in_production(repositories, WikiRole.WEIGHER),
    )


def memory_of(
    repositories: Repositories,
) -> MemoryAccess:
    """Return the memory a step of these repositories reads: their wiki and mutable context.

    It reaches their agents too, so a run checks the agent its tree acts for
    (ADR 0174).
    """

    return MemoryAccess(access_of(repositories), repositories.context, repositories.agents)


__all__ = [
    "access_of",
    "memory_of",
    "role_in_production",
]
