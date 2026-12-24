"""Contract tests for managing agents through the service API (ADR 0174).

`agents.list`, `get` and `history` read the instance's agents, and
`create`, `pause`, `resume`, `stop` and `end` change them, each change kept
with the author the instance records, when, and the reason given. Reading
is `read_agents`, audited as `agent_read`; changing is `manage_agents`, of
high privilege, each change audited as what it did. Ending an agent unsets every value of its
slice, keeping every write, and its slice is never written again.
"""

from collections.abc import Iterator
from uuid import UUID

import pytest

from azathoth import api
from azathoth.agents import AgentChangeKind, AgentStatus
from azathoth.api.calls import service_call
from azathoth.mutable_context import ContextWriteKind, ContextWriter, agent_slice
from azathoth.persistence.repositories import open_repositories
from azathoth.remote import HIGH_PRIVILEGE_ACTIONS, Action, AuditEventKind
from azathoth.revisions import Author

ERIS = ContextWriter.of_author(Author(name="Eris Discordia", email="eris@example.com"))

AGENT = UUID("8b000000-0000-4000-8000-000000000301")

MISSING = UUID("8b000000-0000-4000-8000-000000000302")


@pytest.fixture
def instance(
    location: str,
) -> Iterator[api.Azathoth]:
    """Return an instance recording Eris as who changes its agents."""

    with api.Azathoth(
        open_repositories(location), author="Eris Discordia <eris@example.com>"
    ) as opened:
        yield opened


def test_an_instance_starts_with_no_agents(
    instance: api.Azathoth,
) -> None:
    assert instance.agents.list() == api.AgentList(agents=())


def test_an_agent_is_created_read_and_listed(
    instance: api.Azathoth,
) -> None:
    created = instance.agents.create("Concierge", agent_id=AGENT)
    other = instance.agents.create("Scout")

    assert (created.id, created.name, created.status) == (AGENT, "Concierge", AgentStatus.ACTIVE)
    assert created.created_by == ERIS
    assert instance.agents.get(AGENT) == created
    assert [agent.name for agent in instance.agents.list().agents] == ["Concierge", "Scout"]
    assert other.id != AGENT


def test_an_agent_is_paused_resumed_stopped_and_resumed_with_its_history(
    instance: api.Azathoth,
) -> None:
    instance.agents.create("Concierge", agent_id=AGENT)

    statuses = [
        instance.agents.pause(AGENT).status,
        instance.agents.resume(AGENT).status,
        instance.agents.stop(AGENT, reason="too chatty").status,
        instance.agents.resume(AGENT).status,
    ]
    history = instance.agents.history(AGENT)

    assert statuses == [
        AgentStatus.PAUSED,
        AgentStatus.ACTIVE,
        AgentStatus.STOPPED,
        AgentStatus.ACTIVE,
    ]
    assert history.agent == instance.agents.get(AGENT)
    assert [(change.kind, change.reason) for change in history.changes] == [
        (AgentChangeKind.CREATED, None),
        (AgentChangeKind.PAUSED, None),
        (AgentChangeKind.RESUMED, None),
        (AgentChangeKind.STOPPED, "too chatty"),
        (AgentChangeKind.RESUMED, None),
    ]
    assert all(change.changed_by == ERIS for change in history.changes)


def test_ending_an_agent_unsets_its_slice_keeps_every_write_and_leaves_a_tombstone(
    instance: api.Azathoth,
) -> None:
    instance.agents.create("Concierge", agent_id=AGENT)
    instance.context.set("tone", "formal", slice=agent_slice(AGENT))
    instance.context.set("about", {"likes": "tea"}, slice=agent_slice(AGENT))

    ended = instance.agents.end(AGENT, reason="replaced")
    history = instance.context.history(slice=agent_slice(AGENT))

    assert ended.status is AgentStatus.ENDED
    assert ended.ending is not None
    assert (ended.ending.ended_by, ended.ending.reason) == (ERIS, "replaced")
    assert instance.context.list(slice=agent_slice(AGENT)).values == ()
    assert [(write.kind, write.key) for write in history.writes] == [
        (ContextWriteKind.SET, "tone"),
        (ContextWriteKind.SET, "about"),
        (ContextWriteKind.UNSET, "about"),
        (ContextWriteKind.UNSET, "tone"),
    ]
    assert all(write.written_by == ERIS for write in history.writes)
    assert instance.agents.list().agents == ()
    assert instance.agents.list(ended=True).agents == (ended,)


def test_an_ended_agent_is_never_changed_and_its_slice_never_written_again(
    instance: api.Azathoth,
) -> None:
    instance.agents.create("Concierge", agent_id=AGENT)
    instance.agents.end(AGENT)

    for change in (
        instance.agents.pause,
        instance.agents.resume,
        instance.agents.stop,
        instance.agents.end,
    ):
        with pytest.raises(api.ConflictError, match=f"Agent {AGENT} was ended"):
            change(AGENT)

    with pytest.raises(api.ConflictError, match="its slice is never written again"):
        instance.context.set("tone", "formal", slice=agent_slice(AGENT))

    with pytest.raises(api.ConflictError, match="its slice is never written again"):
        instance.context.unset("tone", slice=agent_slice(AGENT))

    assert len(instance.agents.history(AGENT).changes) == 2


def test_an_unknown_agent_is_not_found_and_its_slice_is_not_written(
    instance: api.Azathoth,
) -> None:
    for ask in (
        instance.agents.get,
        instance.agents.history,
        instance.agents.pause,
        instance.agents.end,
    ):
        with pytest.raises(api.NotFoundError, match=f"No agent has ID {MISSING}."):
            ask(MISSING)

    with pytest.raises(api.NotFoundError, match=f"No agent has ID {MISSING}."):
        instance.context.set("tone", "formal", slice=agent_slice(MISSING))


def test_a_change_its_status_does_not_allow_is_a_conflict(
    instance: api.Azathoth,
) -> None:
    instance.agents.create("Concierge", agent_id=AGENT)

    with pytest.raises(api.ConflictError, match="is active, so it cannot be resumed"):
        instance.agents.resume(AGENT)

    instance.agents.stop(AGENT)

    with pytest.raises(api.ConflictError, match="is stopped, so it cannot be paused"):
        instance.agents.pause(AGENT)


def test_an_id_already_given_is_a_conflict(
    instance: api.Azathoth,
) -> None:
    instance.agents.create("Concierge", agent_id=AGENT)

    with pytest.raises(api.ConflictError, match=f"An agent has ID {AGENT} already."):
        instance.agents.create("Again", agent_id=AGENT)


@pytest.mark.parametrize("name", ["", " Concierge", "two\nlines", "x" * 256])
def test_a_name_that_is_refused_is_an_invalid_argument(
    instance: api.Azathoth,
    name: str,
) -> None:
    with pytest.raises(api.InvalidArgumentError, match="An agent's name is"):
        instance.agents.create(name)

    assert instance.agents.list().agents == ()


def test_a_reason_too_long_is_an_invalid_argument_and_nothing_is_changed(
    instance: api.Azathoth,
) -> None:
    instance.agents.create("Concierge", agent_id=AGENT)
    instance.context.set("tone", "formal", slice=agent_slice(AGENT))

    for change in (instance.agents.pause, instance.agents.end):
        with pytest.raises(api.InvalidArgumentError):
            change(AGENT, reason="x" * 1001)

    assert instance.agents.get(AGENT).status is AgentStatus.ACTIVE
    assert instance.context.get("tone", slice=agent_slice(AGENT)).value == "formal"


def test_reading_is_read_agents_and_each_change_manage_agents_audited_as_itself() -> None:
    for name in ("agents.list", "agents.get", "agents.history"):
        call = service_call(name)

        assert (call.actions, call.audit) == (
            (Action.READ_AGENTS,),
            (AuditEventKind.AGENT_READ,),
        ), name

    for name, audited in (
        ("agents.create", AuditEventKind.AGENT_CREATED),
        ("agents.pause", AuditEventKind.AGENT_PAUSED),
        ("agents.resume", AuditEventKind.AGENT_RESUMED),
        ("agents.stop", AuditEventKind.AGENT_STOPPED),
        ("agents.end", AuditEventKind.AGENT_ENDED),
    ):
        call = service_call(name)

        assert (call.actions, call.audit) == ((Action.MANAGE_AGENTS,), (audited,)), name

    assert Action.MANAGE_AGENTS in HIGH_PRIVILEGE_ACTIONS
    assert Action.READ_AGENTS not in HIGH_PRIVILEGE_ACTIONS
