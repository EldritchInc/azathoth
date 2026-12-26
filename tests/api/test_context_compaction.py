"""Contract tests for compacting a slice of the mutable context through the service API (ADR 0176).

`context.compact` runs the compactor the context names, as its production
revision, once for each compartment group written since the slice was last
compacted: one production run each, given a `CompactInput` of the slice as
it stood when the compaction started, labelled as the group is. Its answer
is applied as writes by its run, filed and labelled as the group is; a key
written since the compaction started keeps that later write. A run that
fails or answers what no compaction could make is kept as an attempt and
leaves the compaction to be carried on. Nothing is compacted when nothing
was written since.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest

from azathoth import api
from azathoth.mutable_context import (
    CONTEXT_INSTANCE_SLICE,
    CompactionAttemptOutcome,
    ContextCompaction,
    ContextWriteKind,
    agent_slice,
    run_slice,
)
from azathoth.mutable_context.contracts import CONTRACT_SCHEMAS, CompactGroup
from azathoth.persistence.repositories import open_repositories
from azathoth.providers import DeterministicLanguageModel, LanguageModelRegistry, ProviderModel
from azathoth.revisions import AUTHOR_VARIABLE
from azathoth.sensitivity import Sensitivity
from tests.api.test_check import StaticDirectory, document, fixed_to, identifier
from tests.api.test_invoke import promote
from tests.api.test_restricted_runs import context_step

FOLDING = (
    '{"sets": [{"key": "style", "value": {"tone": "brisk"}}], "unsets": ["tone"], '
    '"reason": "Folded the tone into the style."}'
)

ANSWERS = {
    "folding": FOLDING,
    "idle": "{}",
    "foreign": '{"unsets": ["quit_date"]}',
    "rambling": "I would keep the tone.",
}

MODELS = {
    name: ProviderModel(provider="provider-a", model=f"example/{name}", display_name=name.title())
    for name in ANSWERS
}

COMPACTORS = {
    name: UUID(f"c1760000-0000-4000-8000-0000000006{index:02d}")
    for index, name in enumerate(ANSWERS, start=1)
}
"""A compactor workflow asking each model."""

EVERYONE = CompactGroup(compartments=("everyone",))

TEAM = CompactGroup(compartments=("team:a",))

JENNIFER = CompactGroup(compartments=("person:jennifer",), sensitivity=Sensitivity.RESTRICTED)


def compactor_document(
    name: str,
) -> dict[str, Any]:
    """Return a compactor workflow whose one step asks the named model for its answer as JSON."""

    step = context_step(fixed_to(identifier(MODELS[name])))
    specification = step["specification"]

    assert isinstance(specification, dict)

    specification["output_format"] = "json"
    compacting: dict[str, Any] = document(step)
    compacting["metadata"]["id"] = str(COMPACTORS[name])
    compacting["input_schema"] = CONTRACT_SCHEMAS["compactor"]["input"]
    compacting["output_schema"] = CONTRACT_SCHEMAS["compactor"]["output"]

    return compacting


@pytest.fixture
def compacting(
    location: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[api.Azathoth]:
    """Return an instance holding a compactor workflow for each model, each authorized."""

    monkeypatch.setenv(AUTHOR_VARIABLE, "Eris")

    with api.Azathoth(
        open_repositories(location),
        directories=(StaticDirectory(tuple(MODELS.values())),),
        language_models=LanguageModelRegistry(
            {
                identifier(served): DeterministicLanguageModel(
                    provider=served.provider, model=served.model, response_text=ANSWERS[name]
                )
                for name, served in MODELS.items()
            }
        ),
    ) as instance:
        for served in MODELS.values():
            instance.portfolio.add(identifier(served))

        for name in ANSWERS:
            instance.workflows.import_document(compactor_document(name))

        yield instance


def compacted_by(
    instance: api.Azathoth,
    location: str,
    name: str,
    *,
    promoted: bool = True,
) -> None:
    """Name the compactor asking a model, and promote it."""

    instance.context.set_compactor(COMPACTORS[name])

    if promoted:
        promote(location, COMPACTORS[name])


def drafted(
    instance: api.Azathoth,
    slice_id: str = CONTEXT_INSTANCE_SLICE,
) -> None:
    """Write a tone three times, and a draft set and unset, everyone's."""

    for tone in ("formal", "warm", "brisk"):
        instance.context.set("tone", tone, slice=slice_id)

    instance.context.set("draft", "Dear Brian,", slice=slice_id)
    instance.context.unset("draft", slice=slice_id)


# Compacting


def test_a_slice_is_compacted_by_the_compactors_run_and_every_write_is_kept(
    compacting: api.Azathoth,
    location: str,
) -> None:
    compacted_by(compacting, location, "folding")
    drafted(compacting)

    passed = compacting.context.compact()
    compaction = passed.compaction

    assert compaction is not None
    assert compaction.finished
    assert (compaction.position, compaction.since, compaction.through) == (1, 0, 5)
    assert compaction.revision == 7
    assert compaction.started_by == "Eris"
    assert passed.failed == ()
    assert passed.stopped is None

    (done,) = passed.compacted

    assert done.group == EVERYONE
    assert (done.sets, done.unsets, done.kept) == (("style",), ("tone",), ())
    assert done.reason == "Folded the tone into the style."
    assert done.compactor.workflow_id == COMPACTORS["folding"]
    assert compaction.groups == (done,)

    values = compacting.context.list()
    history = compacting.context.history()

    assert [(value.key, value.value) for value in values.values] == [("style", {"tone": "brisk"})]
    assert len(history.writes) == 7
    assert {write.written_by.run_id for write in history.writes[5:]} == {done.run_id}
    assert [write.kind for write in history.writes[5:]] == [
        ContextWriteKind.SET,
        ContextWriteKind.UNSET,
    ]


def test_nothing_is_compacted_when_nothing_was_written_since(
    compacting: api.Azathoth,
    location: str,
) -> None:
    compacted_by(compacting, location, "folding")

    assert compacting.context.compact().compaction is None

    drafted(compacting)
    compacting.context.compact()

    passed = compacting.context.compact()

    assert passed.compaction is None
    assert passed.compacted == ()


def test_a_later_compaction_is_given_what_was_written_since_the_last(
    compacting: api.Azathoth,
    location: str,
) -> None:
    compacted_by(compacting, location, "idle")
    drafted(compacting)
    first = compacting.context.compact().compaction
    compacting.context.set("tone", "warm")

    second = compacting.context.compact().compaction

    assert first is not None
    assert second is not None
    assert (second.position, second.since, second.through) == (2, 5, 6)
    assert second.revision == 6


def test_each_compartment_group_is_compacted_by_a_run_of_its_own(
    compacting: api.Azathoth,
    location: str,
) -> None:
    compacted_by(compacting, location, "idle")
    drafted(compacting)
    compacting.context.set("quit_date", "2027-01-15", compartments=("team:a",))

    passed = compacting.context.compact()

    assert [done.group for done in passed.compacted] == [EVERYONE, TEAM]
    assert len({done.run_id for done in passed.compacted}) == 2
    assert all(done.sets == done.unsets == () for done in passed.compacted)


def test_a_restricted_group_is_compacted_by_a_restricted_run(
    compacting: api.Azathoth,
    location: str,
) -> None:
    compacted_by(compacting, location, "idle")
    compacting.context.set(
        "quit_date",
        "2027-01-15",
        compartments=("person:jennifer",),
        sensitivity=Sensitivity.RESTRICTED,
    )

    (failed,) = compacting.context.compact().failed

    assert failed.group == JENNIFER
    assert failed.outcome is CompactionAttemptOutcome.FAILED
    assert "cannot receive restricted input" in failed.message


def test_an_answer_reaching_another_group_is_kept_as_an_attempt_and_tried_again(
    compacting: api.Azathoth,
    location: str,
) -> None:
    compacted_by(compacting, location, "foreign")
    drafted(compacting)
    compacting.context.set("quit_date", "2027-01-15", compartments=("team:a",))

    passed = compacting.context.compact()
    compaction = passed.compaction

    assert compaction is not None
    assert not compaction.finished
    assert [done.group for done in passed.compacted] == [TEAM]
    (failed,) = passed.failed

    assert failed.group == EVERYONE
    assert failed.outcome is CompactionAttemptOutcome.UNFIT
    assert failed.message == (
        "Key 'quit_date' is no value of the group; a compactor unsets only its own."
    )
    assert failed.attempt == 1

    again = compacting.context.compact()

    assert again.compaction is not None
    assert again.compaction.position == 1
    assert [attempt.attempt for attempt in again.failed] == [2]
    assert again.compacted == ()


def test_a_run_that_fails_is_kept_as_an_attempt(
    compacting: api.Azathoth,
    location: str,
) -> None:
    compacted_by(compacting, location, "rambling")
    drafted(compacting)

    passed = compacting.context.compact()
    (failed,) = passed.failed

    assert failed.outcome is CompactionAttemptOutcome.FAILED
    assert failed.run_id is not None
    assert passed.compaction is not None
    assert not passed.compaction.finished
    assert [value.key for value in compacting.context.list().values] == ["tone"]


def test_a_key_written_since_the_compaction_started_keeps_that_write(
    compacting: api.Azathoth,
    location: str,
) -> None:
    compacted_by(compacting, location, "folding")
    drafted(compacting)
    open_repositories(location).context_compactions.record(
        ContextCompaction(
            slice=CONTEXT_INSTANCE_SLICE,
            position=1,
            since=0,
            through=5,
            started_at=datetime.now(UTC),
        )
    )
    compacting.context.set("tone", "gentle")

    passed = compacting.context.compact()
    (done,) = passed.compacted

    assert (done.sets, done.unsets, done.kept) == (("style",), (), ("tone",))
    assert passed.compaction is not None
    assert passed.compaction.through == 5
    assert {value.key: value.value for value in compacting.context.list().values} == {
        "style": {"tone": "brisk"},
        "tone": "gentle",
    }


# What is refused


def test_a_context_naming_no_compactor_compacts_nothing(
    compacting: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError, match="^The context names no compactor.$"):
        compacting.context.compact()


def test_a_compactor_not_in_production_compacts_nothing(
    compacting: api.Azathoth,
    location: str,
) -> None:
    compacted_by(compacting, location, "folding", promoted=False)
    drafted(compacting)

    with pytest.raises(
        api.ConflictError,
        match=f"^Compactor workflow {COMPACTORS['folding']} is not in production.$",
    ):
        compacting.context.compact()

    assert open_repositories(location).context_compactions.compactions("instance") == ()


def test_a_trees_slice_and_an_ended_or_missing_agents_are_not_compacted(
    compacting: api.Azathoth,
    location: str,
) -> None:
    compacted_by(compacting, location, "folding")
    agent = compacting.agents.create("Archivist")
    missing = UUID("c1760000-0000-4000-8000-0000000006ff")
    drafted(compacting, agent_slice(agent.id))
    compacting.agents.end(agent.id)

    with pytest.raises(api.InvalidArgumentError, match="is never compacted"):
        compacting.context.compact(slice=run_slice(missing))

    with pytest.raises(api.ConflictError, match="was ended"):
        compacting.context.compact(slice=agent_slice(agent.id))

    with pytest.raises(api.NotFoundError, match=f"No agent has ID {missing}"):
        compacting.context.compact(slice=agent_slice(missing))
