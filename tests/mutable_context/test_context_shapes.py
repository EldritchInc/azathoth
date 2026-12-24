"""Tests for what a mutable context holds: slices, keys, values, and who wrote each (ADR 0172).

A context is kept in slices. 8a writes only the instance's slice; a slice
of an agent is `agent:` and the agent's ID, recognised now so that agents
add slices without changing the shape. A key is one line. A value is any
JSON value, null included, and is filed in compartments and labelled as
wiki evidence is: `everyone` and internal unless the writer says otherwise.
Every write names the run, and maybe the step, that made it, or its author,
or no one: an operator who gave no name.
"""

from datetime import UTC, datetime, timedelta, timezone
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.mutable_context import (
    AGENT_SLICE_PREFIX,
    CONTEXT_INSTANCE_SLICE,
    MAX_CONTEXT_KEY_LENGTH,
    MAX_CONTEXT_VALUE_LENGTH,
    RUN_SLICE_PREFIX,
    TREE_AGENT_SEPARATOR,
    ContextValue,
    ContextWrite,
    ContextWriteKind,
    ContextWriter,
    agent_of,
    agent_slice,
    check_slice,
    is_run_slice,
    run_agent_slice,
    run_slice,
)
from azathoth.revisions import Author
from azathoth.sensitivity import Sensitivity
from azathoth.wiki import EVERYONE_COMPARTMENT

RUN = UUID("8a000000-0000-4000-8000-000000000101")

ERIS = Author(name="Eris", email="eris@example.com")

STEP = UUID("8a000000-0000-4000-8000-000000000102")

AGENT = UUID("8a000000-0000-4000-8000-000000000103")

AT = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def write(**changes: object) -> ContextWrite:
    """Return a write of the instance's slice, with any field changed."""

    fields: dict[str, object] = {
        "slice": CONTEXT_INSTANCE_SLICE,
        "key": "tone",
        "kind": ContextWriteKind.SET,
        "value": {"formal": True},
        "revision": 1,
        "written_by": ContextWriter.of_run(RUN, STEP),
        "written_at": AT,
    }

    return ContextWrite.model_validate({**fields, **changes})


# Slices


def test_the_instance_has_a_slice_of_its_own() -> None:
    assert CONTEXT_INSTANCE_SLICE == "instance"
    assert write().slice == "instance"


def test_an_agent_slice_is_the_agents_id() -> None:
    assert AGENT_SLICE_PREFIX == "agent:"
    assert agent_slice(AGENT) == f"agent:{AGENT}"
    assert write(slice=agent_slice(AGENT)).slice == f"agent:{AGENT}"


def test_a_trees_slice_is_its_root_runs_id() -> None:
    assert RUN_SLICE_PREFIX == "run:"
    assert run_slice(AGENT) == f"run:{AGENT}"
    assert write(slice=run_slice(AGENT)).slice == f"run:{AGENT}"
    assert is_run_slice(run_slice(AGENT))
    assert not is_run_slice(CONTEXT_INSTANCE_SLICE)
    assert not is_run_slice(agent_slice(AGENT))


def test_a_trees_slice_of_an_agents_is_its_root_runs_and_the_agents_ids() -> None:
    assert TREE_AGENT_SEPARATOR == "/"
    assert run_agent_slice(RUN, AGENT) == f"run:{RUN}/agent:{AGENT}"
    assert write(slice=run_agent_slice(RUN, AGENT)).slice == f"run:{RUN}/agent:{AGENT}"
    assert check_slice(run_agent_slice(RUN, AGENT)) == f"run:{RUN}/agent:{AGENT}"
    assert is_run_slice(run_agent_slice(RUN, AGENT))
    assert agent_of(run_agent_slice(RUN, AGENT)) is None


@pytest.mark.parametrize(
    "slice_id",
    [
        "",
        "agents",
        "agent:",
        "agent:not-an-id",
        "Instance",
        "run:",
        "run:not-an-id",
        f"run:{RUN}/",
        f"run:{RUN}/agent:",
        f"run:{RUN}/agent:not-an-id",
        f"run:{RUN}/run:{AGENT}",
        f"agent:{AGENT}/run:{RUN}",
        f"run:{RUN}/agent:{AGENT}/agent:{AGENT}",
        f"instance/agent:{AGENT}",
        f"run:{RUN}/agent:{str(AGENT).upper()}",
    ],
)
def test_any_other_slice_is_refused(slice_id: str) -> None:
    with pytest.raises(ValidationError, match="A context slice is `instance`, `agent:`"):
        write(slice=slice_id)


@pytest.mark.parametrize("prefix", ["agent:", "run:"])
def test_an_agent_or_run_slice_is_named_by_the_ids_canonical_form(
    prefix: str,
) -> None:
    with pytest.raises(ValidationError, match="A context slice is `instance`, `agent:`"):
        write(slice=f"{prefix}{str(AGENT).upper()}")


# Keys and values


@pytest.mark.parametrize(
    "key", ["", " tone", "tone ", "two\nlines", "x" * (MAX_CONTEXT_KEY_LENGTH + 1)]
)
def test_a_key_is_one_line_with_no_space_around_it(key: str) -> None:
    with pytest.raises(ValidationError, match="A context key is one line of 1 to 255 characters"):
        write(key=key)


def test_a_key_may_be_as_long_as_the_limit() -> None:
    assert write(key="k" * MAX_CONTEXT_KEY_LENGTH).key == "k" * MAX_CONTEXT_KEY_LENGTH


def test_a_value_may_be_null() -> None:
    assert write(value=None).value is None


def test_a_value_longer_than_the_limit_is_refused() -> None:
    with pytest.raises(ValidationError, match="A context value holds at most 65536 characters"):
        write(value="x" * MAX_CONTEXT_VALUE_LENGTH)


def test_an_unset_carries_no_value() -> None:
    with pytest.raises(ValidationError, match="An unset carries no value"):
        write(kind=ContextWriteKind.UNSET)

    assert write(kind=ContextWriteKind.UNSET, value=None).value is None


# Compartments and labels


def test_a_value_is_filed_for_everyone_and_internal_by_default() -> None:
    assert write().compartments == (EVERYONE_COMPARTMENT,)
    assert write().sensitivity is None


def test_a_value_keeps_the_compartments_and_label_it_is_given() -> None:
    labelled = write(compartments=("team:a", "team:b"), sensitivity=Sensitivity.RESTRICTED)

    assert labelled.compartments == ("team:a", "team:b")
    assert labelled.sensitivity is Sensitivity.RESTRICTED


def test_a_value_is_filed_in_each_compartment_once() -> None:
    with pytest.raises(ValidationError, match="A context value is filed in each compartment once"):
        write(compartments=("team:a", "team:a"))


def test_a_value_is_filed_in_some_compartment() -> None:
    with pytest.raises(ValidationError, match="filed in at least one compartment"):
        write(compartments=())


def test_a_value_is_filed_in_at_most_fifty_compartments() -> None:
    with pytest.raises(ValidationError, match="filed in at most 50 compartments, not 51"):
        write(compartments=tuple(f"c{number}" for number in range(51)))


def test_an_internal_label_is_kept_as_none() -> None:
    assert write(sensitivity=Sensitivity.INTERNAL).sensitivity is None


# Writers


def test_a_write_names_its_run_and_maybe_its_step() -> None:
    assert ContextWriter.of_run(RUN).step_id is None
    assert ContextWriter.of_run(RUN, STEP) == ContextWriter(run_id=RUN, step_id=STEP)


def test_a_write_may_name_its_author_instead() -> None:
    assert ContextWriter.of_author(ERIS).author == ERIS


def test_a_write_may_name_no_one() -> None:
    nobody = ContextWriter()

    assert (nobody.run_id, nobody.step_id, nobody.author) == (None, None, None)


def test_a_write_names_a_run_or_an_author_but_not_both() -> None:
    with pytest.raises(ValidationError, match="names the run that made it or its author"):
        ContextWriter(run_id=RUN, author=ERIS)


def test_a_write_names_a_step_only_beside_its_run() -> None:
    with pytest.raises(ValidationError, match="names a step only beside its run"):
        ContextWriter(step_id=STEP)


# Times and revisions


def test_a_write_is_kept_in_utc() -> None:
    eastern = timezone(timedelta(hours=-5))
    written = write(written_at=AT.astimezone(eastern))

    assert written.written_at == AT
    assert written.written_at.tzinfo is UTC


def test_a_write_has_a_revision_of_its_slice() -> None:
    with pytest.raises(ValidationError):
        write(revision=0)


def test_a_value_is_what_its_last_set_wrote() -> None:
    value = ContextValue.of(write(compartments=("team:a",), revision=3))

    assert value == ContextValue(
        slice="instance",
        key="tone",
        value={"formal": True},
        compartments=("team:a",),
        revision=3,
        written_by=ContextWriter.of_run(RUN, STEP),
        written_at=AT,
    )


def test_an_unset_is_no_value() -> None:
    with pytest.raises(ValueError, match="An unset leaves no value"):
        ContextValue.of(write(kind=ContextWriteKind.UNSET, value=None))
