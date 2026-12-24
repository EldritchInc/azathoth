"""Contract tests for reading and writing the mutable context through the service API (ADR 0172).

`context.list`, `get` and `history` read a slice, the instance's unless
another is named, and `set` and `unset` write it, each write recorded with
the author the instance records and when. Reading is the `read_context`
action, with `read_restricted` too when what is read is restricted, and
writing is `write_context`. A slice, key, value or compartment that is
refused, and a key with no value, say so in the API's own errors.
"""

from collections.abc import Iterator
from datetime import datetime
from uuid import UUID

import pytest

from azathoth import api
from azathoth.api.calls import Condition, service_call
from azathoth.mutable_context import (
    CONTEXT_INSTANCE_SLICE,
    ContextWriteKind,
    ContextWriter,
    agent_slice,
    run_agent_slice,
    run_slice,
)
from azathoth.persistence.repositories import open_repositories
from azathoth.remote import Action, AuditEventKind
from azathoth.revisions import Author
from azathoth.sensitivity import Sensitivity

ERIS = Author(name="Eris Discordia", email="eris@example.com")

AGENT = UUID("8a000000-0000-4000-8000-000000000401")

TREE = UUID("8a000000-0000-4000-8000-000000000402")


@pytest.fixture
def instance(
    location: str,
) -> Iterator[api.Azathoth]:
    """Return an instance recording Eris as who writes its context."""

    with api.Azathoth(
        open_repositories(location), author="Eris Discordia <eris@example.com>"
    ) as opened:
        yield opened


# Reading what was never written


def test_an_instance_starts_with_an_empty_context(
    instance: api.Azathoth,
) -> None:
    assert instance.context.list() == api.ContextValues(
        slice=CONTEXT_INSTANCE_SLICE, revision=0, values=(), sensitivity=None
    )
    assert instance.context.history() == api.ContextHistory(
        slice=CONTEXT_INSTANCE_SLICE, key=None, revision=0, writes=(), sensitivity=None
    )


def test_a_key_with_no_value_is_not_found(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError) as raised:
        instance.context.get("tone")

    assert str(raised.value) == "The context's slice instance holds no value for 'tone'."


# Writing


def test_a_value_is_set_with_who_set_it_and_when(
    instance: api.Azathoth,
) -> None:
    before = datetime.now().astimezone()
    written = instance.context.set("tone", {"formal": True})

    assert (written.slice, written.key, written.value) == ("instance", "tone", {"formal": True})
    assert written.revision == 1
    assert written.written_by == ContextWriter.of_author(ERIS)
    assert written.written_at >= before
    assert written.compartments == ("everyone",)
    assert written.sensitivity is None
    assert instance.context.get("tone") == written


def test_a_value_keeps_the_compartments_and_label_it_is_given(
    instance: api.Azathoth,
) -> None:
    written = instance.context.set(
        "about",
        "likes tea",
        compartments=("team:a",),
        sensitivity=Sensitivity.RESTRICTED,
    )

    assert written.compartments == ("team:a",)
    assert written.sensitivity is Sensitivity.RESTRICTED


def test_the_last_writer_wins_and_every_write_is_kept(
    instance: api.Azathoth,
) -> None:
    instance.context.set("tone", "formal")
    instance.context.set("pace", "slow")
    instance.context.set("tone", "warm")
    unset = instance.context.unset("pace")

    assert unset.kind is ContextWriteKind.UNSET
    assert unset.revision == 4

    listed = instance.context.list()

    assert listed.revision == 4
    assert [(value.key, value.value) for value in listed.values] == [("tone", "warm")]

    history = instance.context.history()

    assert [(write.revision, write.key, write.kind) for write in history.writes] == [
        (1, "tone", ContextWriteKind.SET),
        (2, "pace", ContextWriteKind.SET),
        (3, "tone", ContextWriteKind.SET),
        (4, "pace", ContextWriteKind.UNSET),
    ]
    assert [write.value for write in instance.context.history(key="tone").writes] == [
        "formal",
        "warm",
    ]
    assert instance.context.history(key="tone").key == "tone"


def test_unsetting_a_key_with_no_value_is_not_found(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError) as raised:
        instance.context.unset("tone")

    assert str(raised.value) == "The context's slice instance holds no value for 'tone'."
    assert instance.context.list().revision == 0


def test_a_null_value_is_a_value(
    instance: api.Azathoth,
) -> None:
    instance.context.set("mood", None)

    assert instance.context.get("mood").value is None


# Slices


def test_an_agents_slice_is_kept_apart_from_the_instances(
    instance: api.Azathoth,
) -> None:
    instance.agents.create("Concierge", agent_id=AGENT)
    instance.context.set("tone", "formal")
    instance.context.set("tone", "brisk", slice=agent_slice(AGENT))

    assert instance.context.get("tone").value == "formal"
    assert instance.context.get("tone", slice=agent_slice(AGENT)).value == "brisk"
    assert instance.context.list(slice=agent_slice(AGENT)).revision == 1
    assert instance.context.history(slice=agent_slice(AGENT)).slice == agent_slice(AGENT)


def test_a_trees_slice_is_read_and_never_written(
    location: str,
    instance: api.Azathoth,
) -> None:
    open_repositories(location).context.set_value(
        run_slice(TREE),
        "tone",
        "trial",
        written_by=ContextWriter.of_run(TREE),
        written_at=datetime.now().astimezone(),
    )

    assert instance.context.get("tone", slice=run_slice(TREE)).value == "trial"
    assert instance.context.history(slice=run_slice(TREE)).revision == 1
    assert instance.context.list().revision == 0

    refused = f"Slice run:{TREE} is a run tree's, written only by its own steps."

    with pytest.raises(api.InvalidArgumentError, match=refused):
        instance.context.set("tone", "mine", slice=run_slice(TREE))

    with pytest.raises(api.InvalidArgumentError, match=refused):
        instance.context.unset("tone", slice=run_slice(TREE))

    assert instance.context.history(slice=run_slice(TREE)).revision == 1


def test_a_trees_slice_of_an_agents_is_read_and_never_written(
    location: str,
    instance: api.Azathoth,
) -> None:
    agent = instance.agents.create("Archivist")
    tree = run_agent_slice(TREE, agent.id)
    open_repositories(location).context.set_value(
        tree,
        "tone",
        "trial",
        written_by=ContextWriter.of_run(TREE),
        written_at=datetime.now().astimezone(),
    )

    assert instance.context.get("tone", slice=tree).value == "trial"
    assert instance.context.list(slice=agent_slice(agent.id)).revision == 0

    with pytest.raises(api.InvalidArgumentError, match=f"Slice {tree} is a run tree's"):
        instance.context.set("tone", "mine", slice=tree)


# Refusals


@pytest.mark.parametrize(
    ("ask", "said"),
    [
        (
            lambda context: context.list(slice="people"),
            "A context slice is `instance`, `agent:` and an agent's ID, `run:` and a run's ID, "
            "or a run's slice, `/` and an agent's; "
            "got 'people'.",
        ),
        (
            lambda context: context.get("two\nlines"),
            "A context key is one line of 1 to 255 characters, with no space around it; "
            "got 'two\\nlines'.",
        ),
        (
            lambda context: context.set("tone", "x", compartments=("a", "a")),
            "A context value is filed in each compartment once.",
        ),
        (
            lambda context: context.set("tone", "x", compartments=()),
            "A context value is filed in at least one compartment.",
        ),
        (
            lambda context: context.set("tone", "x" * 70_000),
            "A context value holds at most 65536 characters of JSON; this one holds 70002.",
        ),
        (
            lambda context: context.unset("tone", slice="agent:someone"),
            "A context slice is `instance`, `agent:` and an agent's ID, `run:` and a run's ID, "
            "or a run's slice, `/` and an agent's; "
            "got 'agent:someone'.",
        ),
        (
            lambda context: context.history(key=" tone"),
            "A context key is one line of 1 to 255 characters, with no space around it; "
            "got ' tone'.",
        ),
    ],
)
def test_what_the_context_refuses_is_an_invalid_argument(
    instance: api.Azathoth,
    ask: object,
    said: str,
) -> None:
    assert callable(ask)

    with pytest.raises(api.InvalidArgumentError) as raised:
        ask(instance.context)

    assert str(raised.value) == said
    assert instance.context.list().revision == 0


# What a remote asks


def test_reading_is_read_context_and_restricted_values_ask_read_restricted() -> None:
    restricted = Condition(action=Action.READ_RESTRICTED, when="for restricted values")

    for name in ("context.list", "context.get", "context.history"):
        call = service_call(name)

        assert call.actions == (Action.READ_CONTEXT,), name
        assert call.also == (restricted,), name
        assert call.audit == (AuditEventKind.CONTEXT_READ, AuditEventKind.RESTRICTED_READ), name


def test_writing_is_write_context_and_is_audited() -> None:
    assert service_call("context.set").actions == (Action.WRITE_CONTEXT,)
    assert service_call("context.set").audit == (AuditEventKind.CONTEXT_SET,)
    assert service_call("context.unset").actions == (Action.WRITE_CONTEXT,)
    assert service_call("context.unset").audit == (AuditEventKind.CONTEXT_UNSET,)


def test_a_reading_names_the_most_sensitive_label_it_shows(
    instance: api.Azathoth,
) -> None:
    instance.context.set("tone", "formal", sensitivity=Sensitivity.PUBLIC)

    assert instance.context.list().sensitivity is Sensitivity.PUBLIC
    assert instance.context.history().sensitivity is Sensitivity.PUBLIC

    instance.context.set("about", "likes tea", sensitivity=Sensitivity.RESTRICTED)

    assert instance.context.list().sensitivity is Sensitivity.RESTRICTED
    assert instance.context.get("about").sensitivity is Sensitivity.RESTRICTED
    assert instance.context.get("tone").sensitivity is Sensitivity.PUBLIC
    assert instance.context.history(key="tone").sensitivity is Sensitivity.PUBLIC

    instance.context.unset("about")

    assert instance.context.list().sensitivity is Sensitivity.PUBLIC
    assert instance.context.history().sensitivity is Sensitivity.RESTRICTED
