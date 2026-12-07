"""Contract tests for declaring what data a tool implementation may be given here (ADR 0163).

`tools.declare_data_labels` keeps the operator's labels beside an
implementation, with who declared them, and `tools.implementation` shows
them in place of its own; clearing them shows its own again. The
implementation itself, and its digest, never change.
"""

from uuid import UUID

import pytest

from azathoth import api
from azathoth.sensitivity import Sensitivity
from azathoth.standard import standard_tool_documents
from tests.api.test_tool_declarations_shown import ECHO_DOCUMENT
from tests.tools.test_tool_guard_contract import IMPLEMENTATION_ID, implementation

MISSING = UUID("81630000-0000-4000-8000-0000000000ff")


@pytest.fixture
def echo(
    instance: api.Azathoth,
) -> api.Azathoth:
    """Return the instance holding the contract's implementation, which declares nothing."""

    instance.tools.import_document(ECHO_DOCUMENT)

    return instance


def test_declared_labels_are_shown_in_place_of_its_own_with_who_declared_them(
    echo: api.Azathoth,
) -> None:
    shown = echo.tools.declare_data_labels(
        IMPLEMENTATION_ID, (Sensitivity.RESTRICTED, Sensitivity.PUBLIC)
    )

    assert shown.data_labels == (Sensitivity.PUBLIC, Sensitivity.RESTRICTED)
    assert shown.data_labels_from == "policy"
    assert shown.data_labels_declared_by is not None
    assert shown.data_labels_declared_at is not None
    assert echo.tools.implementation(IMPLEMENTATION_ID) == shown


def test_declared_labels_outrank_those_an_implementation_declares_itself(
    instance: api.Azathoth,
) -> None:
    instance.tools.install_standard()
    (each,) = next(
        document
        for document in standard_tool_documents()
        if document.definition.name == "json_select"
    ).implementations

    shown = instance.tools.declare_data_labels(each.id, (Sensitivity.PUBLIC,))

    assert (shown.data_labels, shown.data_labels_from) == ((Sensitivity.PUBLIC,), "policy")


def test_clearing_them_shows_its_own_again(
    echo: api.Azathoth,
) -> None:
    echo.tools.declare_data_labels(IMPLEMENTATION_ID, (Sensitivity.PUBLIC,))

    shown = echo.tools.declare_data_labels(IMPLEMENTATION_ID, None)

    assert shown.data_labels == (Sensitivity.PUBLIC, Sensitivity.INTERNAL)
    assert shown.data_labels_from == "undeclared"
    assert (shown.data_labels_declared_by, shown.data_labels_declared_at) == (None, None)


def test_declaring_them_changes_nothing_of_the_implementation(
    echo: api.Azathoth,
) -> None:
    tool_id = implementation().tool_id
    before = echo.tools.export(tool_id, "1.0.0")

    echo.tools.declare_data_labels(IMPLEMENTATION_ID, (Sensitivity.RESTRICTED,))

    assert echo.tools.export(tool_id, "1.0.0") == before
    assert len(echo.tools.history(tool_id)) == 1


def test_an_implementation_that_is_not_kept_is_not_found(
    echo: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError):
        echo.tools.declare_data_labels(MISSING, (Sensitivity.PUBLIC,))


@pytest.mark.parametrize(
    ("labels", "message"),
    [
        ((), "A tool's data labels name at least one label."),
        ((Sensitivity.PUBLIC, Sensitivity.PUBLIC), "A tool's data labels name each label once."),
    ],
)
def test_labels_naming_none_or_one_twice_are_refused(
    echo: api.Azathoth,
    labels: tuple[Sensitivity, ...],
    message: str,
) -> None:
    with pytest.raises(api.InvalidArgumentError) as raised:
        echo.tools.declare_data_labels(IMPLEMENTATION_ID, labels)

    assert str(raised.value) == message
    assert echo.tools.implementation(IMPLEMENTATION_ID).data_labels_from == "undeclared"
