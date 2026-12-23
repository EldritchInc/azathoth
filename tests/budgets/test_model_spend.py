"""Tests that the spend ledger keeps every model call as it was answered (ADR 0164)."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.budgets import (
    InMemoryModelSpendRepository,
    ModelSpendRepository,
    SpentCall,
    SQLiteModelSpendRepository,
)

AT = datetime(2026, 12, 7, 17, 30, tzinfo=UTC)

EASTERN = timezone(timedelta(hours=-5))

WORKFLOW = UUID("c1640000-0000-4000-8000-000000000101")

RUN = UUID("c1640000-0000-4000-8000-000000000102")

STEP = UUID("c1640000-0000-4000-8000-000000000103")

ROOT = UUID("c1640000-0000-4000-8000-000000000104")

OTHER_ROOT = UUID("c1640000-0000-4000-8000-000000000105")


def spent(
    number: int,
    *,
    minutes: float = 0,
    **fields: Any,
) -> SpentCall:
    """Return a step's call answered some minutes after AT, costing what it says."""

    asked_at = AT + timedelta(minutes=minutes)

    return SpentCall.model_validate(
        {
            "id": UUID(int=number),
            "kind": "completion",
            "asked": "openrouter/acme/small@low",
            "provider": "openrouter",
            "model": "acme/small",
            "asked_at": asked_at,
            "answered_at": asked_at + timedelta(seconds=2),
            "prompt_tokens": 1_200,
            "completion_tokens": 300,
            "cost_usd": 0.0042,
            "cost_basis": "billed",
            "workflow_id": WORKFLOW,
            "run_id": RUN,
            "step_id": STEP,
            "attempt": 1,
            "root_run_id": ROOT,
            "ceiling_usd": 0.0651,
            **fields,
        }
    )


OUTSIDE_A_STEP: dict[str, Any] = {
    "workflow_id": None,
    "run_id": None,
    "step_id": None,
    "attempt": None,
    "root_run_id": None,
}


@pytest.fixture(params=["memory", "sqlite"])
def ledger(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[ModelSpendRepository]:
    """Return a spend ledger, in memory and in SQLite in turn."""

    if request.param == "memory":
        yield InMemoryModelSpendRepository()
    else:
        yield SQLiteModelSpendRepository(tmp_path / "azathoth.db")


# What a call holds


def test_a_steps_call_is_kept_as_it_was_written(
    ledger: ModelSpendRepository,
) -> None:
    call = spent(1)

    ledger.record(call)

    assert ledger.calls() == (call,)


def test_a_call_outside_a_step_an_unpriced_call_and_an_embedding_are_kept(
    ledger: ModelSpendRepository,
) -> None:
    judged = spent(1, **OUTSIDE_A_STEP)
    unpriced = spent(2, minutes=1, cost_usd=None, cost_basis=None, completion_tokens=None)
    embedded = spent(
        3,
        minutes=2,
        kind="embedding",
        asked="provider-a/example/embedder",
        completion_tokens=None,
        cost_usd=0.0,
        **OUTSIDE_A_STEP,
    )

    for call in (judged, unpriced, embedded):
        ledger.record(call)

    assert ledger.calls() == (judged, unpriced, embedded)


def test_a_call_whose_ceiling_was_unknown_is_kept_without_one(
    ledger: ModelSpendRepository,
) -> None:
    call = spent(1, ceiling_usd=None)

    ledger.record(call)

    assert ledger.calls() == (call,)
    assert spent(2).ceiling_usd == 0.0651


def test_a_call_is_written_once(
    ledger: ModelSpendRepository,
) -> None:
    ledger.record(spent(1))

    with pytest.raises(ValueError, match="already recorded"):
        ledger.record(spent(1, minutes=5))

    assert ledger.calls() == (spent(1),)


# Which calls are read


def test_calls_are_read_oldest_answer_first(
    ledger: ModelSpendRepository,
) -> None:
    for call in (spent(3, minutes=30), spent(1), spent(2, minutes=10)):
        ledger.record(call)

    assert [call.id for call in ledger.calls()] == [UUID(int=1), UUID(int=2), UUID(int=3)]


def test_a_window_holds_the_calls_answered_from_its_start_until_its_end(
    ledger: ModelSpendRepository,
) -> None:
    for number in range(4):
        ledger.record(spent(number, minutes=number * 10))

    start = spent(1, minutes=10).answered_at
    end = spent(3, minutes=30).answered_at

    assert [call.id for call in ledger.calls(since=start, until=end)] == [UUID(int=1), UUID(int=2)]
    assert [call.id for call in ledger.calls(since=end)] == [UUID(int=3)]
    assert [call.id for call in ledger.calls(until=start)] == [UUID(int=0)]


def test_a_window_named_in_another_offset_is_the_same_window(
    ledger: ModelSpendRepository,
) -> None:
    ledger.record(spent(1))

    eastern = spent(1).answered_at.astimezone(EASTERN)

    assert ledger.calls(since=eastern) == (spent(1),)
    assert ledger.calls(until=eastern) == ()


def test_the_calls_of_one_runs_tree_are_read_alone(
    ledger: ModelSpendRepository,
) -> None:
    ledger.record(spent(1))
    ledger.record(spent(2, minutes=1, root_run_id=OTHER_ROOT))
    ledger.record(spent(3, minutes=2, **OUTSIDE_A_STEP))

    assert [call.id for call in ledger.calls(root_run_id=ROOT)] == [UUID(int=1)]
    assert [call.id for call in ledger.calls(root_run_id=OTHER_ROOT)] == [UUID(int=2)]


def test_one_process_reads_the_calls_another_wrote(
    tmp_path: Path,
) -> None:
    SQLiteModelSpendRepository(tmp_path / "azathoth.db").record(spent(1))

    assert SQLiteModelSpendRepository(tmp_path / "azathoth.db").calls() == (spent(1),)


# What a call may not be


def test_a_call_names_a_whole_step_or_none_of_it() -> None:
    with pytest.raises(ValidationError, match="names its workflow, run, step, attempt"):
        spent(1, root_run_id=None)

    run_alone: dict[str, Any] = {**OUTSIDE_A_STEP, "run_id": RUN}

    with pytest.raises(ValidationError, match="names its workflow, run, step, attempt"):
        spent(1, **run_alone)


def test_a_basis_needs_a_cost() -> None:
    with pytest.raises(ValidationError):
        spent(1, cost_usd=None)


def test_a_call_is_answered_no_earlier_than_it_was_asked() -> None:
    with pytest.raises(ValidationError, match="answered before it was asked"):
        spent(1, answered_at=AT - timedelta(seconds=1))


def test_a_calls_times_name_their_offset_and_are_kept_in_utc() -> None:
    with pytest.raises(ValidationError, match="name their offset"):
        spent(1, asked_at=datetime(2026, 12, 7, 17, 30))

    eastern = spent(1, asked_at=AT.astimezone(EASTERN))

    assert eastern.asked_at.tzinfo is UTC
    assert eastern.asked_at == AT


def test_a_call_asks_completion_decision_or_embedding() -> None:
    with pytest.raises(ValidationError):
        spent(1, kind="search")
