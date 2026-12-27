"""Which runs act for an agent, indexed so an agent's runs can be listed (ADR 0178).

A run acts for an agent when its tree's root was started for one (ADR
0174). An agent's runs are listed as its root runs, newest first, each
with its children under it, as a workflow's runs are.

`run_agents` holds one row for every kept run: the agent its tree acts
for, or NULL, and its tree's root run. A run is indexed as it is saved,
in the same transaction. Its backfill indexes every run kept before the
table existed, a batch at a time, and finds nothing to do once every run
has its row, so preparing the table again costs one query.
"""

from typing import Final
from uuid import UUID

from azathoth.context import lineage_of, run_agent
from azathoth.persistence import Session, Table
from azathoth.workflows.execution import WorkflowRun
from azathoth.workflows.run_storage import read_run

RUN_AGENTS: Final = "run_agents"
"""The table that says which agent each kept run acts for."""

BACKFILL_BATCH_SIZE: Final = 500
"""How many runs the backfill reads at a time."""

INDEX_RUN: Final = "INSERT INTO run_agents (run_id, agent_id, root_run_id) VALUES (?, ?, ?)"
"""Index one run: its ID, the agent it acts for or NULL, and its tree's root run."""


def root_run_agent(
    run: WorkflowRun,
) -> UUID | None:
    """Return the agent a root run acts for, or None for a child or a run for no agent."""

    if lineage_of(run.initial_context) is not None:
        return None

    return run_agent(run.initial_context)


def run_agent_row(
    run: WorkflowRun,
) -> tuple[str, str | None, str]:
    """Return the row that indexes one run: its ID, its tree's agent or None, and its root."""

    lineage = lineage_of(run.initial_context)

    if lineage is None:
        agent_id = run_agent(run.initial_context)
        root_run_id = run.id
    else:
        agent_id = lineage.agent_id
        root_run_id = lineage.root.run_id

    return str(run.id), None if agent_id is None else str(agent_id), str(root_run_id)


def index_run(
    session: Session,
    run: WorkflowRun,
) -> None:
    """Index one run as it is saved, in the transaction that saves it."""

    session.execute(INDEX_RUN, run_agent_row(run))


def _fill_run_agents(
    session: Session,
    present: frozenset[str],
) -> None:
    """Index every kept run that has no row yet, a batch at a time."""

    if "workflow_runs" not in present:
        return

    while True:
        rows = session.fetchall(
            f"""
            SELECT workflow_runs.payload
            FROM workflow_runs
            LEFT JOIN run_agents ON run_agents.run_id = workflow_runs.run_id
            WHERE run_agents.run_id IS NULL
            ORDER BY workflow_runs.sequence
            LIMIT {BACKFILL_BATCH_SIZE}
            """
        )

        for (payload,) in rows:
            if not isinstance(payload, str):
                raise TypeError("Persisted workflow run payload was not text.")

            index_run(session, read_run(payload))

        if len(rows) < BACKFILL_BATCH_SIZE:
            return


RUN_AGENT_TABLES: Final = (
    Table(
        name=RUN_AGENTS,
        statements=(
            """
            CREATE TABLE IF NOT EXISTS run_agents (
                run_id TEXT PRIMARY KEY,
                agent_id TEXT,
                root_run_id TEXT NOT NULL
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS
                run_agents_agent_id
            ON run_agents (
                agent_id
            )
            """,
        ),
        backfill=_fill_run_agents,
    ),
)
"""The table that indexes the agent each kept run acts for (ADR 0178)."""


__all__ = [
    "BACKFILL_BATCH_SIZE",
    "RUN_AGENTS",
    "RUN_AGENT_TABLES",
    "index_run",
    "root_run_agent",
    "run_agent_row",
]
