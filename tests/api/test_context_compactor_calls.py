"""Contract tests for naming the context's compactor through the service API (ADR 0176).

The compactor is a workflow the instance holds whose schemas fit: it takes
what a compactor is given and may say every answer. Naming and clearing it
is the `compact_context` action, of high privilege; seeing what is named
is `read_context`.
"""

from collections.abc import Iterator

import pytest

from azathoth import api
from azathoth.persistence.repositories import open_repositories
from azathoth.revisions import AUTHOR_VARIABLE
from azathoth.workflows import WorkflowSpecification
from tests.api.test_invoke import promote
from tests.api.test_runs import COUNT_WORKFLOW_ID, MISSING_ID, stock
from tests.mutable_context.test_compactor_contract import COMPACTOR_WORKFLOW_ID, fitting_workflow


@pytest.fixture
def served(
    location: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[api.Azathoth]:
    """Return an instance holding a fitting compactor and the word count workflow, as Eris."""

    monkeypatch.setenv(AUTHOR_VARIABLE, "Eris")

    with api.Azathoth(open_repositories(location)) as instance:
        stock(instance)
        instance.workflows.import_document(fitting_workflow())

        yield instance


def test_the_context_names_no_compactor_until_one_is_named(
    served: api.Azathoth,
) -> None:
    shown = served.context.compactor()

    assert shown.setting is None
    assert shown.production_revision is None
    assert shown.history == ()


def test_a_fitting_workflow_is_named_by_who_named_it(
    served: api.Azathoth,
) -> None:
    shown = served.context.set_compactor(COMPACTOR_WORKFLOW_ID)

    assert shown.setting is not None
    assert shown.setting.workflow_id == COMPACTOR_WORKFLOW_ID
    assert shown.setting.set_by == "Eris"
    assert shown.history == (shown.setting,)
    assert served.context.compactor() == shown


def test_the_compactor_says_which_revision_is_in_production(
    served: api.Azathoth,
    location: str,
) -> None:
    assert served.context.set_compactor(COMPACTOR_WORKFLOW_ID).production_revision is None

    promote(location, COMPACTOR_WORKFLOW_ID)

    assert served.context.compactor().production_revision == 1


def test_a_cleared_compactor_names_nothing_and_keeps_its_history(
    served: api.Azathoth,
) -> None:
    first = served.context.set_compactor(COMPACTOR_WORKFLOW_ID)
    cleared = served.context.clear_compactor()

    assert cleared.setting is None
    assert [setting.workflow_id for setting in cleared.history] == [COMPACTOR_WORKFLOW_ID, None]
    assert cleared.history[0] == first.setting

    with pytest.raises(api.NotFoundError, match="^The context names no compactor.$"):
        served.context.clear_compactor()


def test_a_workflow_the_instance_does_not_hold_is_not_named(
    served: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError, match=f"^Workflow {MISSING_ID} is not configured.$"):
        served.context.set_compactor(MISSING_ID)

    assert served.context.compactor().history == ()


def test_a_workflow_that_does_not_fit_is_not_named(
    served: api.Azathoth,
) -> None:
    with pytest.raises(
        api.InvalidArgumentError,
        match=(
            f"^Workflow {COUNT_WORKFLOW_ID} does not fit a compactor: it declares no input "
            "schema; a compactor is given a CompactInput"
        ),
    ):
        served.context.set_compactor(COUNT_WORKFLOW_ID)

    assert served.context.compactor().history == ()


def test_the_fitting_workflow_declares_the_published_schemas() -> None:
    declared = WorkflowSpecification.model_validate(fitting_workflow())

    assert declared.input_schema is not None
    assert declared.output_schema is not None
