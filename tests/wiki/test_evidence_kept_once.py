"""Tests that evidence seen again is kept once, and counted (ADR 0166).

The wiki keeps each item of evidence once, with how often it was seen;
each submission keeps only which items it gave, and when each was given to
it. A tree's own memory counts its evidence apart from the wiki's, and
from every other tree's.
"""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from azathoth.persistence import SQLiteDatabase
from azathoth.persistence.repositories import SCHEMA_TABLES
from azathoth.sensitivity import Sensitivity
from azathoth.wiki import (
    InMemoryRunMemory,
    InMemoryWikiRepository,
    RunMemory,
    SQLiteRunMemory,
    SQLiteWikiRepository,
    SqlRunMemory,
    SqlWikiRepository,
    Submission,
    SubmissionRecord,
    WikiAccess,
    WikiRepository,
)
from azathoth.workflows.run_pruning import plan_pruning, prune
from tests.persistence.test_run_pruning import finished
from tests.wiki.test_wiki_access import step
from tests.wiki.test_wiki_shapes import GIVEN, SUBJECT, claim, evidence
from tests.wiki.test_wiki_storage import ROUTE

LATER = GIVEN + timedelta(hours=1)

FIRST_RUN = UUID("c1660000-0000-4000-8000-000000000201")

SECOND_RUN = UUID("c1660000-0000-4000-8000-000000000202")

OTHER_TREE = UUID("c1660000-0000-4000-8000-000000000203")

SAID = "Take Neptune Ave."


@pytest.fixture(params=["memory", "sqlite"])
def stores(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[tuple[WikiRepository, RunMemory]]:
    """Return a wiki that knows the route, and the trees' memory, in memory and in SQLite."""

    if request.param == "memory":
        wiki: WikiRepository = InMemoryWikiRepository()
        memory: RunMemory = InMemoryRunMemory()
    else:
        wiki = SQLiteWikiRepository(tmp_path / "azathoth.db")
        memory = SQLiteRunMemory(tmp_path / "azathoth.db")

    wiki.add_subject(ROUTE)

    yield wiki, memory


def scoped(
    scope: str,
    *,
    given_at: datetime = GIVEN,
) -> Submission:
    """Return a claim of the route in a scope, on the same evidence given at a time."""

    return Submission(claims=(claim(scope=scope),), evidence=(evidence(given_at=given_at),))


def submit(
    stores: tuple[WikiRepository, RunMemory],
    submission: Submission,
    *,
    root: UUID | None = None,
    production: bool = True,
    attempt: int = 1,
    at: datetime = GIVEN,
    sensitivity: Sensitivity | None = None,
) -> UUID:
    """Submit as an attempt of a step of a tree's root, or outside any run; return its id."""

    attempted = None if root is None else step(production=production, root=root, attempt=attempt)

    return (
        WikiAccess(*stores)
        .submit(submission, step=attempted, sensitivity=sensitivity, now=at)
        .submission_id
    )


def kept(
    wiki: WikiRepository,
    submission_id: UUID,
) -> SubmissionRecord:
    record = wiki.submission(submission_id)

    assert record is not None

    return record


# Counting


def test_the_same_evidence_given_again_is_kept_once_and_counted(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    first = submit(stores, scoped("summer"), root=FIRST_RUN, at=GIVEN)
    second = submit(stores, scoped("winter", given_at=LATER), root=SECOND_RUN, at=LATER)

    (seen_first,) = kept(wiki, first).evidence
    (seen_second,) = kept(wiki, second).evidence

    assert seen_first.id == seen_second.id
    assert seen_first.seen == seen_second.seen
    assert seen_second.seen.times == 2
    assert (seen_second.seen.first_given_at, seen_second.seen.last_given_at) == (GIVEN, LATER)
    assert (seen_second.seen.first_run_id, seen_second.seen.last_run_id) == (
        FIRST_RUN,
        SECOND_RUN,
    )


def test_each_submission_keeps_when_the_evidence_was_given_to_it(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    first = submit(stores, scoped("summer"))
    second = submit(stores, scoped("winter", given_at=LATER), at=LATER)

    assert kept(wiki, first).submission.evidence[0].given_at == GIVEN
    assert kept(wiki, second).submission.evidence[0].given_at == LATER
    assert kept(wiki, second).evidence[0].evidence.given_at == LATER


def test_a_step_written_again_under_its_key_is_not_counted_again(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    first = submit(stores, scoped("summer"), root=FIRST_RUN)
    again = submit(stores, scoped("summer"), root=FIRST_RUN)

    assert again == first
    assert kept(wiki, first).evidence[0].seen.times == 1


def test_evidence_under_another_label_is_counted_apart(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores
    public = submit(stores, scoped("summer"), sensitivity=Sensitivity.PUBLIC)
    restricted = submit(stores, scoped("winter"), sensitivity=Sensitivity.RESTRICTED)
    submit(stores, scoped("spring"), sensitivity=Sensitivity.RESTRICTED)

    assert kept(wiki, public).evidence[0].seen.times == 1
    assert kept(wiki, restricted).evidence[0].seen.times == 2
    assert kept(wiki, public).evidence[0].id != kept(wiki, restricted).evidence[0].id


def test_a_trees_memory_counts_apart_from_the_wiki_and_every_other_tree(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, memory = stores
    in_wiki = submit(stores, scoped("summer"))
    submit(stores, scoped("summer"), production=False, root=FIRST_RUN)
    submit(stores, scoped("winter"), production=False, root=FIRST_RUN, attempt=2, at=LATER)
    submit(stores, scoped("summer"), production=False, root=OTHER_TREE)

    (first_tree_last, *_) = reversed(memory.submissions(FIRST_RUN))
    (other_tree,) = memory.submissions(OTHER_TREE)

    assert kept(wiki, in_wiki).evidence[0].seen.times == 1
    assert first_tree_last.evidence[0].seen.times == 2
    assert other_tree.evidence[0].seen.times == 1
    assert memory.submission(FIRST_RUN, first_tree_last.id) == first_tree_last


def test_every_submission_naming_a_subject_carries_the_count_as_it_stands(
    stores: tuple[WikiRepository, RunMemory],
) -> None:
    wiki, _ = stores

    for scope in ("summer", "winter", "spring"):
        submit(stores, scoped(scope))

    assert [record.evidence[0].seen.times for record in wiki.submissions(SUBJECT)] == [3, 3, 3]


# What the database holds


def database_text(
    path: Path,
) -> str:
    """Return every value of every wiki table, as text."""

    with sqlite3.connect(path) as connection:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'wiki_%'"
            )
        ]

        return "\n".join(
            str(value)
            for table in tables
            for row in connection.execute(f"SELECT * FROM {table}")
            for value in row
        )


def test_the_database_holds_evidence_once_however_often_it_is_given(
    tmp_path: Path,
) -> None:
    path = tmp_path / "azathoth.db"
    stores = (SQLiteWikiRepository(path), SQLiteRunMemory(path))
    stores[0].add_subject(ROUTE)

    for index in range(100):
        submit(stores, scoped(f"day {index}"), at=GIVEN + timedelta(minutes=index))

    with sqlite3.connect(path) as connection:
        (rows,) = connection.execute("SELECT COUNT(*) FROM wiki_evidence").fetchone()

    assert rows == 1
    assert database_text(path).count(SAID) == 1


# Pruning


def test_a_pruned_tree_takes_the_evidence_it_kept_with_it(
    tmp_path: Path,
) -> None:
    held = SQLiteDatabase(tmp_path / "azathoth.db")
    held.initialize(SCHEMA_TABLES)
    old = finished(held, 1)
    new = finished(held, 20)
    stores = (SqlWikiRepository(held), SqlRunMemory(held))
    stores[0].add_subject(ROUTE)
    submit(stores, scoped("summer"))

    for run in (old, new):
        submit(stores, scoped("summer"), production=False, root=run.id)

    prune(held, plan_pruning(held, datetime(2026, 11, 15, tzinfo=UTC)))

    with held.transaction(read_only=True) as session:
        roots = sorted(
            str(row[0]) for row in session.fetchall("SELECT root_run_id FROM wiki_evidence")
        )

    assert roots == sorted(["", str(new.id)])

    with held.transaction(read_only=True) as session:
        keyed = [
            str(row[0]) for row in session.fetchall("SELECT root_run_id FROM wiki_submission_keys")
        ]

    assert keyed == [str(new.id)]
