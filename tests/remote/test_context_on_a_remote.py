"""Tests that a remote reads and writes its mutable context for who may (ADR 0172).

Reading a slice is `read_context`, and is told to the audit; a reading
that would show a restricted value asks `read_restricted` too, and is sent
only to a caller allowed it. Setting and unsetting a key are
`write_context`, told before they are made, and recorded as the caller's.
"""

from pathlib import Path

from azathoth.remote import Action, AuditEventKind
from tests.remote.test_call_routes import ERIS, Served
from tests.remote.test_conditions import Refusing


def kinds(
    served: Served,
) -> list[AuditEventKind]:
    return [event.kind for event in served.audit.events]


def asked(
    served: Served,
) -> list[Action]:
    return [action for _, action, _ in served.policy.asked]


def test_a_value_set_through_a_remote_is_the_callers_and_is_audited(
    tmp_path: Path,
) -> None:
    served = Served(tmp_path / "azathoth.db", principal=ERIS)
    answer = served.call("context.set", {"key": "tone", "value": {"formal": True}})

    assert answer.status == 200, answer.json()
    assert answer.json()["value"] == {"formal": True}
    assert answer.json()["written_by"] == {
        "run_id": None,
        "step_id": None,
        "author": {"name": "Eris", "email": None},
    }
    assert asked(served) == [Action.WRITE_CONTEXT]
    assert kinds(served) == [AuditEventKind.CONTEXT_SET]

    unset = served.call("context.unset", {"key": "tone"})

    assert (unset.status, unset.json()["kind"]) == (200, "unset")
    assert kinds(served) == [AuditEventKind.CONTEXT_SET, AuditEventKind.CONTEXT_UNSET]


def test_a_null_value_travels_as_a_value(
    tmp_path: Path,
) -> None:
    served = Served(tmp_path / "azathoth.db", principal=ERIS)

    assert served.call("context.set", {"key": "mood", "value": None}).status == 200
    assert served.call("context.get", {"key": "mood"}).json()["value"] is None


def test_reading_the_context_is_read_context_and_is_audited(
    tmp_path: Path,
) -> None:
    served = Served(tmp_path / "azathoth.db", principal=ERIS)
    served.call("context.set", {"key": "tone", "value": "formal"})
    before = len(served.audit.events)

    listed = served.call("context.list", {})

    assert listed.status == 200
    assert [value["key"] for value in listed.json()["values"]] == ["tone"]
    assert asked(served)[-1] == Action.READ_CONTEXT
    assert kinds(served)[before:] == [AuditEventKind.CONTEXT_READ]


def test_a_restricted_value_is_sent_only_to_who_may_read_restricted_data(
    tmp_path: Path,
) -> None:
    path = tmp_path / "azathoth.db"
    writer = Served(path, principal=ERIS)
    writer.call("context.set", {"key": "tone", "value": "formal"})
    writer.call("context.set", {"key": "about", "value": "likes tea", "sensitivity": "restricted"})
    refused = Served(path, principal=ERIS, policy=Refusing(Action.READ_RESTRICTED))

    assert refused.call("context.get", {"key": "tone"}).status == 200
    assert refused.call("context.get", {"key": "about"}).status == 403
    assert refused.call("context.list", {}).status == 403
    assert refused.call("context.history", {"key": "tone"}).status == 200
    assert refused.call("context.history", {}).status == 403

    allowed = Served(path, principal=ERIS)
    got = allowed.call("context.get", {"key": "about"})

    assert (got.status, got.json()["value"]) == (200, "likes tea")
    assert kinds(allowed) == [AuditEventKind.CONTEXT_READ, AuditEventKind.RESTRICTED_READ]


def test_a_caller_refused_writing_changes_nothing(
    tmp_path: Path,
) -> None:
    path = tmp_path / "azathoth.db"
    refused = Served(path, principal=ERIS, policy=Refusing(Action.WRITE_CONTEXT))
    answer = refused.call("context.set", {"key": "tone", "value": "formal"})

    assert answer.status == 403
    assert answer.json()["error"] == "Eris may not write context."
    assert Served(path, principal=ERIS).call("context.list", {}).json()["revision"] == 0
