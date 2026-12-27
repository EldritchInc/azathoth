"""Which root runs act for an agent, so its runs can be listed (ADR 0178).

A run acts for an agent when its tree's root was started for one (ADR
0174). An agent's runs are listed as its root runs, newest first, each
with its children under it, as a workflow's runs are.
"""

from uuid import UUID

from azathoth.context import lineage_of, run_agent
from azathoth.workflows.execution import WorkflowRun


def root_run_agent(
    run: WorkflowRun,
) -> UUID | None:
    """Return the agent a root run acts for, or None for a child or a run for no agent."""

    if lineage_of(run.initial_context) is not None:
        return None

    return run_agent(run.initial_context)


__all__ = ["root_run_agent"]
