"""Contract tests for granting and revoking reads of an agent's slice, through the service API.

ADR 0175: `agents.grant` and `agents.revoke` give and take back a grant,
and `agents.grants` names those that stand of an agent, both ways.
"""

from uuid import UUID

import pytest

from azathoth import api
from azathoth.agents import AgentGrantKind

MISSING = UUID("c1750000-0000-4000-8000-0000000009ff")


def test_a_grant_is_given_listed_both_ways_and_revoked(
    instance: api.Azathoth,
) -> None:
    reader = instance.agents.create("Courier")
    read = instance.agents.create("Archivist")

    given = instance.agents.grant(reader.id, read.id, reason="digests")

    assert (given.kind, given.reason) == (AgentGrantKind.GRANTED, "digests")
    assert [grant.agent_id for grant in instance.agents.grants(reader.id).reads] == [read.id]
    assert [grant.reader_id for grant in instance.agents.grants(read.id).read_by] == [reader.id]
    assert instance.agents.grants(reader.id).read_by == ()

    revoked = instance.agents.revoke(reader.id, read.id)

    assert (revoked.kind, revoked.revision) == (AgentGrantKind.REVOKED, 2)
    assert instance.agents.grants(reader.id).reads == ()


def test_grants_are_refused_as_the_agents_refuse_them(
    instance: api.Azathoth,
) -> None:
    reader = instance.agents.create("Courier")
    read = instance.agents.create("Archivist")

    with pytest.raises(api.NotFoundError, match=f"No agent has ID {MISSING}."):
        instance.agents.grant(reader.id, MISSING)

    with pytest.raises(api.ConflictError, match="so nothing is revoked"):
        instance.agents.revoke(reader.id, read.id)

    instance.agents.grant(reader.id, read.id)

    with pytest.raises(api.ConflictError, match="already"):
        instance.agents.grant(reader.id, read.id)

    with pytest.raises(api.InvalidArgumentError, match="reads its own slice already"):
        instance.agents.grant(reader.id, reader.id)

    instance.agents.end(read.id)

    with pytest.raises(api.ConflictError, match="was ended"):
        instance.agents.grant(read.id, reader.id)

    with pytest.raises(api.NotFoundError):
        instance.agents.grants(MISSING)
