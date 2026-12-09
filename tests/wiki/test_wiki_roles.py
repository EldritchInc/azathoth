"""Tests for naming the wiki's judge and weigher, and the models each may use (ADR 0168).

Each role names a workflow with at least one judge model, a language model,
and at least one decision model. Every setting and clearing is kept, with
who made it and when; what is named now is the latest.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.wiki import (
    MAX_ROLE_MODELS,
    InMemoryWikiWorkflows,
    SQLiteWikiWorkflows,
    WikiRole,
    WikiWorkflows,
    WikiWorkflowSetting,
)

JUDGE_WORKFLOW = UUID("c1680000-0000-4000-8000-000000000001")

WEIGHER_WORKFLOW = UUID("c1680000-0000-4000-8000-000000000002")

SET_AT = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)


def setting(
    role: WikiRole = WikiRole.JUDGE,
    workflow_id: UUID | None = JUDGE_WORKFLOW,
    **changes: Any,
) -> WikiWorkflowSetting:
    """Return a setting naming a workflow with one judge model and one decision model."""

    named: dict[str, Any] = (
        {"judge_models": ("openrouter/example/alpha",), "decision_models": ("ai-gateway/jev",)}
        if workflow_id is not None
        else {}
    )

    given: dict[str, Any] = {"set_by": "Eris", "set_at": SET_AT, **named, **changes}

    return WikiWorkflowSetting(role=role, workflow_id=workflow_id, **given)


@pytest.fixture(params=["memory", "sqlite"])
def workflows(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[WikiWorkflows]:
    """Return where the wiki's workflows are named, in memory and in SQLite in turn."""

    yield (
        InMemoryWikiWorkflows()
        if request.param == "memory"
        else SQLiteWikiWorkflows(tmp_path / "azathoth.db")
    )


# Shapes


def test_a_role_names_at_least_one_judge_model_and_one_decision_model() -> None:
    named = setting()

    assert named.judge_models == ("openrouter/example/alpha",)
    assert named.decision_models == ("ai-gateway/jev",)

    with pytest.raises(ValidationError, match="at least one judge model"):
        setting(judge_models=())

    with pytest.raises(ValidationError, match="at least one decision model"):
        setting(decision_models=())


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"judge_models": ("openrouter/example/alpha",) * 2}, "more than once"),
        ({"decision_models": ("ai-gateway/jev", "ai-gateway/jev")}, "more than once"),
        ({"judge_models": ("alpha",)}, "provider/model"),
        ({"decision_models": (" ",)}, "provider/model"),
        (
            {"judge_models": tuple(f"openrouter/m{n}" for n in range(MAX_ROLE_MODELS + 1))},
            f"at most {MAX_ROLE_MODELS}",
        ),
    ],
)
def test_a_roles_models_are_named_once_each_by_provider(
    changes: dict[str, Any],
    message: str,
) -> None:
    with pytest.raises(ValidationError, match=message):
        setting(**changes)


def test_a_clearing_names_no_workflow_and_no_models() -> None:
    cleared = setting(workflow_id=None)

    assert (cleared.workflow_id, cleared.judge_models, cleared.decision_models) == (None, (), ())

    with pytest.raises(ValidationError, match="names no models"):
        setting(workflow_id=None, judge_models=("openrouter/example/alpha",))


def test_a_setting_is_kept_as_the_same_moment_in_utc() -> None:
    later = datetime(2026, 12, 9, 7, 0, tzinfo=UTC) - timedelta(hours=5)

    assert setting(set_at=later.astimezone()).set_at.tzinfo == UTC


# Keeping them


def test_nothing_is_named_until_a_role_is_set(
    workflows: WikiWorkflows,
) -> None:
    assert workflows.current(WikiRole.JUDGE) is None
    assert workflows.history() == ()


def test_the_latest_setting_of_each_role_is_what_is_named(
    workflows: WikiWorkflows,
) -> None:
    first = workflows.record(setting())
    weigher = workflows.record(setting(WikiRole.WEIGHER, WEIGHER_WORKFLOW))
    second = workflows.record(
        setting(judge_models=("openrouter/example/beta",), set_at=SET_AT + timedelta(hours=1))
    )

    assert workflows.current(WikiRole.JUDGE) == second
    assert workflows.current(WikiRole.WEIGHER) == weigher
    assert workflows.history(WikiRole.JUDGE) == (first, second)
    assert workflows.history() == (first, second, weigher)


def test_a_cleared_role_names_nothing_and_its_settings_are_kept(
    workflows: WikiWorkflows,
) -> None:
    named = workflows.record(setting())
    cleared = workflows.record(setting(workflow_id=None, set_at=SET_AT + timedelta(hours=1)))

    assert workflows.current(WikiRole.JUDGE) is None
    assert workflows.history(WikiRole.JUDGE) == (named, cleared)


def test_settings_made_at_the_same_moment_keep_the_order_they_were_made_in(
    workflows: WikiWorkflows,
) -> None:
    first = workflows.record(setting())
    second = workflows.record(setting(workflow_id=None))

    assert workflows.history(WikiRole.JUDGE) == (first, second)
    assert workflows.current(WikiRole.JUDGE) is None


def test_settings_outlive_the_store_that_kept_them(
    tmp_path: Path,
) -> None:
    named = SQLiteWikiWorkflows(tmp_path / "azathoth.db").record(setting())

    assert SQLiteWikiWorkflows(tmp_path / "azathoth.db").current(WikiRole.JUDGE) == named
