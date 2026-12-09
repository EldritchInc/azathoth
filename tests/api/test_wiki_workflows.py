"""Contract tests for naming the wiki's judge and weigher through the service API (ADR 0168).

A role names a workflow the instance holds and the models its runs may
use: at least one judge model, a language model, and at least one decision
model, each served now and authorized by the portfolio. The workflow must
fit the role: take what it is given and say every answer it may give. It
is the `judge_wiki` action; seeing what is named is `read_wiki_evidence`.
"""

from collections.abc import Iterator
from uuid import UUID

import pytest

from azathoth import api
from azathoth.persistence.repositories import open_repositories
from azathoth.providers import ModelModality, ProviderModel
from azathoth.revisions import AUTHOR_VARIABLE
from azathoth.wiki import WikiRole
from tests.api.test_invoke import promote
from tests.api.test_models import ALPHA, BETA, StaticDirectory
from tests.api.test_runs import COUNT_WORKFLOW_ID, MISSING_ID, stock
from tests.wiki.test_wiki_contracts import JUDGE_WORKFLOW_ID, WEIGHER_WORKFLOW_ID, fitting_workflow

JEV = ProviderModel(
    provider="provider-d",
    model="typesafe/jev",
    display_name="Jev",
    input_modalities=frozenset({ModelModality.TEXT}),
    output_modalities=frozenset({ModelModality.DECISION}),
)
"""A decision model."""


@pytest.fixture
def served(
    location: str,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[api.Azathoth]:
    """Return an instance holding a judge, a weigher and the word count workflow.

    Its providers serve three models: Alpha and Jev are authorized; Beta is
    served but not authorized.
    """

    monkeypatch.setenv(AUTHOR_VARIABLE, "Eris")

    with api.Azathoth(
        open_repositories(location),
        directories=(
            StaticDirectory("provider-a", (ALPHA,)),
            StaticDirectory("provider-b", (BETA,)),
            StaticDirectory("provider-d", (JEV,)),
        ),
    ) as instance:
        stock(instance)
        instance.workflows.import_document(fitting_workflow(WikiRole.JUDGE))
        instance.workflows.import_document(fitting_workflow(WikiRole.WEIGHER))
        instance.portfolio.add(ALPHA.identifier)
        instance.portfolio.add(JEV.identifier)

        yield instance


def named(
    instance: api.Azathoth,
    role: WikiRole = WikiRole.JUDGE,
    **changes: tuple[str, ...],
) -> api.WikiWorkflowRole:
    """Name the role's fitting workflow to it, with Alpha and Jev unless told otherwise."""

    models: dict[str, tuple[str, ...]] = {
        "judge_models": (ALPHA.identifier,),
        "decision_models": (JEV.identifier,),
        **changes,
    }

    return instance.wiki.set_workflow(role, WORKFLOWS[role], **models)


WORKFLOWS = {WikiRole.JUDGE: JUDGE_WORKFLOW_ID, WikiRole.WEIGHER: WEIGHER_WORKFLOW_ID}
"""The workflow that fits each role."""


def test_nothing_is_named_until_a_role_is_set(
    served: api.Azathoth,
) -> None:
    shown = served.wiki.workflow(WikiRole.JUDGE)

    assert shown == api.WikiWorkflowRole(
        role=WikiRole.JUDGE, setting=None, production_revision=None, history=()
    )


def test_a_role_names_a_workflow_and_its_models_with_who_named_them(
    served: api.Azathoth,
) -> None:
    shown = named(served)

    assert shown.setting is not None
    assert shown.setting.workflow_id == JUDGE_WORKFLOW_ID
    assert shown.setting.judge_models == (ALPHA.identifier,)
    assert shown.setting.decision_models == (JEV.identifier,)
    assert shown.setting.set_by == "Eris"
    assert shown.history == (shown.setting,)
    assert served.wiki.workflow(WikiRole.JUDGE) == shown
    assert served.wiki.workflow(WikiRole.WEIGHER).setting is None


def test_a_role_says_which_revision_of_its_workflow_is_in_production(
    served: api.Azathoth,
    location: str,
) -> None:
    assert named(served).production_revision is None

    promote(location, JUDGE_WORKFLOW_ID)

    assert served.wiki.workflow(WikiRole.JUDGE).production_revision == 1


def test_a_cleared_role_names_nothing_and_keeps_its_history(
    served: api.Azathoth,
) -> None:
    first = named(served, WikiRole.WEIGHER)
    cleared = served.wiki.clear_workflow(WikiRole.WEIGHER)

    assert cleared.setting is None
    assert [kept.workflow_id for kept in cleared.history] == [WEIGHER_WORKFLOW_ID, None]
    assert cleared.history[0] == first.setting

    with pytest.raises(api.NotFoundError, match="The wiki names no weigher."):
        served.wiki.clear_workflow(WikiRole.WEIGHER)


@pytest.mark.parametrize(
    ("role", "workflow_id", "refusal"),
    [
        (
            WikiRole.JUDGE,
            COUNT_WORKFLOW_ID,
            f"Workflow {COUNT_WORKFLOW_ID} does not fit a judge: it declares no input schema; "
            "a judge is given a JudgeInput; it declares no output schema; a judge returns a "
            "JudgeOutput.",
        ),
        (
            WikiRole.WEIGHER,
            JUDGE_WORKFLOW_ID,
            f"Workflow {JUDGE_WORKFLOW_ID} does not fit a weigher: its input schema refuses "
            "what a weigher is given",
        ),
    ],
)
def test_a_workflow_that_does_not_fit_the_role_is_not_named(
    served: api.Azathoth,
    role: WikiRole,
    workflow_id: UUID,
    refusal: str,
) -> None:
    with pytest.raises(api.InvalidArgumentError) as refused:
        served.wiki.set_workflow(
            role,
            workflow_id,
            judge_models=(ALPHA.identifier,),
            decision_models=(JEV.identifier,),
        )

    assert str(refused.value).startswith(refusal)
    assert served.wiki.workflow(role).history == ()


def test_a_workflow_the_instance_does_not_hold_is_not_named(
    served: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError, match=f"Workflow {MISSING_ID} is not configured."):
        served.wiki.set_workflow(
            WikiRole.JUDGE,
            MISSING_ID,
            judge_models=(ALPHA.identifier,),
            decision_models=(JEV.identifier,),
        )

    assert served.wiki.workflow(WikiRole.JUDGE).history == ()


def test_each_model_must_be_served_and_authorized(
    served: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError, match="'provider-x/gone' is not currently available"):
        named(served, judge_models=("provider-x/gone",))

    with pytest.raises(api.ModelNotAuthorizedError, match=f"{BETA.identifier!r}"):
        named(served, judge_models=(ALPHA.identifier, BETA.identifier))

    assert served.wiki.workflow(WikiRole.JUDGE).history == ()


def test_a_judge_model_is_a_language_model_and_a_decision_model_decides(
    served: api.Azathoth,
) -> None:
    with pytest.raises(api.InvalidArgumentError, match="is a decision model"):
        named(served, judge_models=(JEV.identifier,))

    with pytest.raises(api.InvalidArgumentError, match="is not a decision model"):
        named(served, decision_models=(ALPHA.identifier,))


def test_a_role_without_both_kinds_of_model_is_refused(
    served: api.Azathoth,
) -> None:
    with pytest.raises(api.InvalidArgumentError, match="at least one decision model"):
        named(served, decision_models=())

    with pytest.raises(api.InvalidArgumentError, match="at least one judge model"):
        named(served, judge_models=())
