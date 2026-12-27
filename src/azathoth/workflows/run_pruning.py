"""Removing the runs nothing still needs (ADR 0160).

Every run is kept until it is pruned. Pruning removes the runs that finished
before a cutoff, each with what was kept for it alone: its journal, its
lease, its place among its parent's children, its judges' evaluations, the
replay answers it recorded and, for a root, what its tree submitted to its
own memory, and the evidence it kept there (ADR 0165, ADR 0166), and its
tree's slice of the mutable context with every write to it (ADR 0176).

A run is kept, however old, when something names it:

- production, which records the run each invocation made;
- a benchmark's execution, or an experiment, whose results are its runs;
- a benchmark case made from it, in any revision of its benchmark;
- a person's feedback on it;
- replay, while one of its answers is among the latest an answer could be
  replayed from: `MAXIMUM_REPLAY_SLOTS` under each key, for each source,
  step definition and sensitivity, not counting evicted runs. No step keeps
  more slots than that, so pruning never changes what replay can give.

A run is removed or kept with every run in its tree, the run that started
it and the runs it started, so no tree is left in part: a tree goes only
when its root finished before the cutoff and nothing names any run in it.
The runs of a tree that never saved their records, stopped part way, go
with it. A run that never saved its record and is no tree's part is left,
so it can still be resumed.

Planning reads, and changes nothing. Removing takes a batch of whole trees
at a time, each batch in one transaction.
"""

import json
from collections import defaultdict
from collections.abc import Iterator, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from typing import Final
from uuid import UUID

from pydantic import JsonValue

from azathoth.mutable_context import RUN_SLICE_PREFIX, TREE_AGENT_SEPARATOR
from azathoth.persistence import Database, require_integer, require_text
from azathoth.prompting import MAXIMUM_REPLAY_SLOTS
from azathoth.workflows.benchmark_case_source import SOURCE_RUN_METADATA_KEY

DEFAULT_PRUNE_BATCH_SIZE: Final = 100
"""How many runs one batch removes at least, by whole trees."""

SCAN_BATCH_SIZE: Final = 500
"""How many run records are read at a time while planning."""

_TEXT: Final = "A persisted run value was not text."

NAMING_TABLES: Final = (
    "production_invocation_runs",
    "workflow_benchmark_execution_cases",
    "workflow_experiment_observations",
    "workflow_run_feedback",
)
"""The tables whose rows name a run that must be kept."""

REMOVED_WITH_A_RUN: Final = (
    ("workflow_runs", "run_id"),
    ("run_agents", "run_id"),
    ("run_journal", "run_id"),
    ("run_leases", "run_id"),
    ("run_children", "child_run_id"),
    ("workflow_run_evaluations", "run_id"),
    ("replay_answers", "run_id"),
    ("replay_evicted_runs", "run_id"),
    ("wiki_run_memory", "root_run_id"),
    ("wiki_evidence", "root_run_id"),
    ("wiki_submission_keys", "root_run_id"),
)
"""What is kept for a run alone, by table and the column naming the run."""

REMOVED_WITH_A_TREE: Final = ("context_values", "context_writes")
"""What is kept for a tree alone by its root's slice: `run:` and its ID, and its agents' under it.

A tree not started for production writes its own slice of the context,
read by that tree alone, and it goes with the tree (ADR 0176).
"""


@dataclass(frozen=True)
class PruningPlan:
    """What a pruning removes, and how many runs that finished before its cutoff it keeps.

    `trees` holds every run removed, by tree, its root first; `runs` holds
    those that saved their records, in the order they were saved.
    """

    before: datetime
    trees: tuple[tuple[UUID, ...], ...]
    kept: int
    runs: tuple[UUID, ...] = ()


def _finished_runs(
    database: Database,
) -> Iterator[tuple[UUID, datetime]]:
    """Yield every saved run and when it finished, in the order they were saved."""

    after = 0

    while True:
        with database.transaction() as session:
            rows = session.fetchall(
                """
                SELECT sequence, run_id, payload
                FROM workflow_runs
                WHERE sequence > ?
                ORDER BY sequence
                LIMIT ?
                """,
                (after, SCAN_BATCH_SIZE),
            )

        for row in rows:
            stored = json.loads(require_text(row[2], _TEXT))
            completed = stored.get("completed_at") if isinstance(stored, dict) else None

            yield (
                UUID(require_text(row[1], _TEXT)),
                datetime.fromisoformat(require_text(completed, "A run's finish was not text.")),
            )

        if len(rows) < SCAN_BATCH_SIZE:
            return

        after = require_integer(rows[-1][0], "A run's sequence was not an integer.")


def _source_runs(
    value: JsonValue,
) -> Iterator[UUID]:
    """Yield every run a benchmark revision's cases say they were made from."""

    if isinstance(value, dict):
        for key, item in value.items():
            if key == SOURCE_RUN_METADATA_KEY and isinstance(item, str):
                with suppress(ValueError):
                    yield UUID(item)
            else:
                yield from _source_runs(item)
    elif isinstance(value, list):
        for item in value:
            yield from _source_runs(item)


def _named_runs(
    database: Database,
    replay_slots: int,
) -> set[UUID]:
    """Return every run something names: production, benchmarks, experiments, feedback, replay."""

    named: set[UUID] = set()

    with database.transaction() as session:
        for table in NAMING_TABLES:
            named.update(
                UUID(require_text(row[0], _TEXT))
                for row in session.fetchall(f"SELECT DISTINCT run_id FROM {table}")
            )

        named.update(
            UUID(require_text(row[0], _TEXT))
            for row in session.fetchall(
                """
                SELECT DISTINCT run_id
                FROM (
                    SELECT
                        run_id,
                        ROW_NUMBER() OVER (
                            PARTITION BY replay_key, source, step_digest, sensitivity_rank
                            ORDER BY sequence DESC
                        ) AS place
                    FROM replay_answers
                    WHERE run_id NOT IN (SELECT run_id FROM replay_evicted_runs)
                ) AS ranked
                WHERE place <= ?
                """,
                (replay_slots,),
            )
        )

        revisions = session.fetchall("SELECT payload FROM benchmark_dataset_revisions")

    for row in revisions:
        named.update(_source_runs(json.loads(require_text(row[0], _TEXT))))

    return named


def _trees(
    database: Database,
) -> dict[UUID, list[UUID]]:
    """Return the runs each run that started others started, at any depth, by root."""

    with database.transaction() as session:
        rows = session.fetchall(
            "SELECT child_run_id, root_run_id FROM run_children ORDER BY sequence"
        )

    trees: dict[UUID, list[UUID]] = defaultdict(list)

    for row in rows:
        trees[UUID(require_text(row[1], _TEXT))].append(UUID(require_text(row[0], _TEXT)))

    return trees


def plan_pruning(
    database: Database,
    before: datetime,
    *,
    replay_slots: int = MAXIMUM_REPLAY_SLOTS,
) -> PruningPlan:
    """Return what pruning the runs that finished before a moment would remove and keep.

    Nothing is changed.
    """

    finished = dict(_finished_runs(database))
    named = _named_runs(database, replay_slots)
    descendants = _trees(database)
    roots = {child: root for root, children in descendants.items() for child in children}
    early = [run_id for run_id, completed in finished.items() if completed < before]

    trees: list[tuple[UUID, ...]] = []
    removed: set[UUID] = set()

    for root in dict.fromkeys(roots.get(run_id, run_id) for run_id in early):
        members = (root, *descendants.get(root, ()))
        saved = [member for member in members if member in finished]

        if (
            root in finished
            and not any(member in named for member in members)
            and all(finished[member] < before for member in saved)
        ):
            trees.append(members)
            removed.update(saved)

    return PruningPlan(
        before=before,
        trees=tuple(trees),
        kept=len(early) - len(removed),
        runs=tuple(run_id for run_id in finished if run_id in removed),
    )


def _remove(
    database: Database,
    run_ids: Sequence[UUID],
) -> None:
    """Remove runs, and what was kept for each alone, in one transaction."""

    places = ", ".join("?" for _ in run_ids)
    named = tuple(str(run_id) for run_id in run_ids)

    with database.transaction() as session:
        for table, column in REMOVED_WITH_A_RUN:
            session.execute(f"DELETE FROM {table} WHERE {column} IN ({places})", named)

        for run_id in named:
            for table in REMOVED_WITH_A_TREE:
                tree = f"{RUN_SLICE_PREFIX}{run_id}"
                session.execute(
                    f"DELETE FROM {table} WHERE slice = ? OR slice LIKE ?",
                    (tree, f"{tree}{TREE_AGENT_SEPARATOR}%"),
                )


def prune(
    database: Database,
    plan: PruningPlan,
    *,
    batch_size: int = DEFAULT_PRUNE_BATCH_SIZE,
) -> int:
    """Remove what a plan names, whole trees a batch at a time; return how many runs went.

    Raises:
        ValueError: The batch size is not positive.
    """

    if batch_size < 1:
        raise ValueError(f"A batch holds at least one run, not {batch_size}.")

    batch: list[UUID] = []

    for tree in plan.trees:
        batch.extend(tree)

        if len(batch) >= batch_size:
            _remove(database, batch)
            batch = []

    if batch:
        _remove(database, batch)

    return len(plan.runs)


__all__ = [
    "DEFAULT_PRUNE_BATCH_SIZE",
    "REMOVED_WITH_A_TREE",
    "NAMING_TABLES",
    "REMOVED_WITH_A_RUN",
    "PruningPlan",
    "plan_pruning",
    "prune",
]
