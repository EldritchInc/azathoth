"""Tests that an instance keeps what its operator declares of a tool, beside it (ADR 0163).

The labels of the data an implementation may be given here are kept with
who declared them and when, in a table of their own, never in the
implementation, and outrank what it declares itself while they stand. Each
declaration replaces the last; clearing one returns the implementation to
its own. The side effects the instance refuses tools do are kept too, each
with who refused it first and when.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.revisions import Author
from azathoth.sensitivity import Sensitivity
from azathoth.tools import (
    InMemoryToolPolicyRepository,
    SQLiteToolPolicyRepository,
    ToolPolicyRepository,
    data_labels_in_effect,
    refused_tool_side_effects,
)
from tests.tools.test_tool_declarations import declaring
from tests.tools.test_tool_guard_contract import IMPLEMENTATION_ID, implementation

ERIS = Author(name="Eris Discordia", email="eris@example.com")

OTHER = UUID("81630000-0000-4000-8000-000000000042")


@pytest.fixture(params=["memory", "sqlite"])
def policies(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[ToolPolicyRepository]:
    """Return where tool policies are kept, in memory and in SQLite in turn."""

    if request.param == "memory":
        yield InMemoryToolPolicyRepository()
    else:
        yield SQLiteToolPolicyRepository(tmp_path / "azathoth.db")


def test_nothing_is_declared_of_an_implementation_until_it_is(
    policies: ToolPolicyRepository,
) -> None:
    assert policies.data_label_policy(IMPLEMENTATION_ID) is None


def test_a_declaration_keeps_its_labels_in_order_who_declared_them_and_when(
    policies: ToolPolicyRepository,
) -> None:
    before = datetime.now(UTC)

    declared = policies.declare_data_labels(
        IMPLEMENTATION_ID, (Sensitivity.RESTRICTED, Sensitivity.PUBLIC), author=ERIS
    )

    assert declared.data_labels == (Sensitivity.PUBLIC, Sensitivity.RESTRICTED)
    assert declared.author == ERIS
    assert before <= declared.declared_at <= datetime.now(UTC)
    assert policies.data_label_policy(IMPLEMENTATION_ID) == declared
    assert policies.data_label_policy(OTHER) is None


def test_a_declaration_replaces_the_last(
    policies: ToolPolicyRepository,
) -> None:
    policies.declare_data_labels(IMPLEMENTATION_ID, (Sensitivity.PUBLIC,), author=ERIS)
    replaced = policies.declare_data_labels(IMPLEMENTATION_ID, (Sensitivity.INTERNAL,))

    assert policies.data_label_policy(IMPLEMENTATION_ID) == replaced
    assert replaced.author is None


def test_clearing_a_declaration_returns_the_implementation_to_its_own(
    policies: ToolPolicyRepository,
) -> None:
    policies.declare_data_labels(IMPLEMENTATION_ID, (Sensitivity.PUBLIC,))

    assert policies.clear_data_labels(IMPLEMENTATION_ID) is True
    assert policies.data_label_policy(IMPLEMENTATION_ID) is None
    assert policies.clear_data_labels(IMPLEMENTATION_ID) is False


@pytest.mark.parametrize(
    ("labels", "message"),
    [
        ((), "A tool's data labels name at least one label."),
        ((Sensitivity.PUBLIC, Sensitivity.PUBLIC), "A tool's data labels name each label once."),
    ],
)
def test_a_declaration_naming_no_label_or_one_twice_is_refused(
    policies: ToolPolicyRepository,
    labels: tuple[Sensitivity, ...],
    message: str,
) -> None:
    with pytest.raises(ValidationError) as raised:
        policies.declare_data_labels(IMPLEMENTATION_ID, labels)

    assert message in str(raised.value)
    assert policies.data_label_policy(IMPLEMENTATION_ID) is None


def test_the_operators_labels_outrank_the_implementations_own(
    policies: ToolPolicyRepository,
) -> None:
    own = declaring(data_labels=["public", "internal", "restricted"])
    policy = policies.declare_data_labels(IMPLEMENTATION_ID, (Sensitivity.PUBLIC,))

    assert data_labels_in_effect(own, policy) == (Sensitivity.PUBLIC,)
    assert data_labels_in_effect(own, None) == own.data_labels
    assert data_labels_in_effect(implementation(), None) == (
        Sensitivity.PUBLIC,
        Sensitivity.INTERNAL,
    )


# Refusing what tools do


def test_nothing_is_refused_until_it_is(
    policies: ToolPolicyRepository,
) -> None:
    assert policies.refused_side_effects() == ()


def test_refusals_are_listed_in_order_with_who_refused_each_and_when(
    policies: ToolPolicyRepository,
) -> None:
    before = datetime.now(UTC)

    refused = policies.refuse_side_effects(("spend", "send"), author=ERIS)

    assert [each.side_effect for each in refused] == ["send", "spend"]
    assert {each.author for each in refused} == {ERIS}
    assert all(before <= each.refused_at <= datetime.now(UTC) for each in refused)
    assert policies.refused_side_effects() == refused


def test_refusing_again_keeps_who_refused_first(
    policies: ToolPolicyRepository,
) -> None:
    (first,) = policies.refuse_side_effects(("send",), author=ERIS)

    again = policies.refuse_side_effects(("send", "delete"))

    assert [each.side_effect for each in again] == ["delete", "send"]
    assert again[1] == first
    assert again[0].author is None


def test_allowing_removes_only_what_is_named(
    policies: ToolPolicyRepository,
) -> None:
    policies.refuse_side_effects(("send", "spend", "write"))

    remaining = policies.allow_side_effects(("spend", "read"))

    assert [each.side_effect for each in remaining] == ["write", "send"]
    assert refused_tool_side_effects(policies) == frozenset({"write", "send"})
