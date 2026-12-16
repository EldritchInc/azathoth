"""Contract tests that a wiki role names a workflow only when its steps can each differ (ADR 0171).

A judge that drafts a verdict and checks it on a model of its own needs two
judge models: named with one, it is refused, saying what each step could
use; named with two, it is named.
"""

from uuid import UUID

import pytest

from azathoth import api
from azathoth.wiki import WikiRole
from tests.api.test_check import ANSWER_STEP_ID
from tests.api.test_distinct_model_runs import CHECK_STEP_ID, checked
from tests.api.test_models import ALPHA, BETA
from tests.api.test_wiki_workflows import JEV, served
from tests.wiki.test_wiki_contracts import fitting_workflow

__all__ = ["served"]

CHECKED_JUDGE_ID = UUID("c1710000-0000-4000-8000-000000000031")


@pytest.fixture
def checking(
    served: api.Azathoth,
) -> api.Azathoth:
    """Return the instance holding a judge that checks its draft on a model of its own.

    Alpha and Beta are both authorized.
    """

    document = fitting_workflow(WikiRole.JUDGE, CHECKED_JUDGE_ID)
    steps = checked()
    document["steps"] = steps["steps"]
    document["result"] = steps["result"]
    served.workflows.import_document(document)
    served.portfolio.add(BETA.identifier)

    return served


def test_a_judge_whose_steps_must_differ_is_refused_with_one_judge_model(
    checking: api.Azathoth,
) -> None:
    with pytest.raises(api.InvalidArgumentError) as refused:
        checking.wiki.set_workflow(
            WikiRole.JUDGE,
            CHECKED_JUDGE_ID,
            judge_models=(ALPHA.identifier,),
            decision_models=(JEV.identifier,),
        )

    assert str(refused.value) == (
        f"Workflow {CHECKED_JUDGE_ID}'s steps that must differ cannot each run on a model of "
        f"their own from the judge's models: step {ANSWER_STEP_ID} may use {ALPHA.identifier}; "
        f"step {CHECK_STEP_ID} may use {ALPHA.identifier}."
    )
    assert checking.wiki.workflow(WikiRole.JUDGE).history == ()


def test_a_judge_whose_steps_must_differ_is_named_with_two_judge_models(
    checking: api.Azathoth,
) -> None:
    shown = checking.wiki.set_workflow(
        WikiRole.JUDGE,
        CHECKED_JUDGE_ID,
        judge_models=(ALPHA.identifier, BETA.identifier),
        decision_models=(JEV.identifier,),
    )

    assert shown.setting is not None
    assert shown.setting.judge_models == (ALPHA.identifier, BETA.identifier)
