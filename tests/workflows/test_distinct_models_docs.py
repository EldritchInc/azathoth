"""Tests that ADR 0171, the READMEs and the changelog say how steps keep to models of their own.

Each names what the code does: the field a step names, the functions that
choose and say what each step could use, the stable code an invocation
fails with, what a run records, and the records the decision amends.
"""

import re
from pathlib import Path

from azathoth.workflows import (
    ProductionInvocationErrorCode,
    ResolvedProductionModels,
    WorkflowCandidateStep,
    WorkflowStepRun,
    WorkflowStepSpecification,
    choose_distinct,
    passed_over,
    resolve_production_choices,
    usable_models,
)

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0171-let-a-step-run-on-a-model-other-than-the-ones-it-checks.md"

ADR_URL = (
    "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/"
    "0171-let-a-step-run-on-a-model-other-than-the-ones-it-checks.md"
)

READMES = tuple(
    ROOT / "src" / "azathoth" / package / "README.md"
    for package in ("workflows", "optimization", "wiki", "api", "cli")
)

CHANGELOG = ROOT / "CHANGELOG.md"


def flat(
    path: Path,
) -> str:
    """Return a document with its lines joined, as prose reads across them."""

    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def unreleased() -> str:
    """Return the changelog's unreleased entry, its lines joined."""

    entry = CHANGELOG.read_text(encoding="utf-8").split("\n## Unreleased\n", 1)[1]

    return re.sub(r"\s+", " ", entry.split("\n## ", 1)[0])


def status(
    path: Path,
) -> str:
    """Return a record's status line."""

    return next(
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith("- Status:")
    )


def test_the_decision_is_accepted_indexed_and_amends_0063_and_0169() -> None:
    assert status(ADR) == "- Status: Accepted"
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")
    assert "This amends ADR 0063" in flat(ADR)
    assert "It amends ADR 0169" in flat(ADR)
    assert (
        status(
            ADRS / "0063-resolve-production-models-from-a-fixed-primary-and-ordered-substitutes.md"
        )
        == "- Status: Accepted; amended by ADR 0171"
    )
    assert status(ADRS / "0169-run-the-judge-and-the-weigher-the-wiki-names.md").endswith(
        ", ADR 0171"
    )


def test_the_decision_names_what_the_code_does() -> None:
    decision = flat(ADR)

    assert "distinct_from" in WorkflowStepSpecification.model_fields
    assert "passed_over" in WorkflowStepRun.model_fields
    assert "passed_over" in WorkflowCandidateStep.__dataclass_fields__
    assert {"selections", "passed_over"} <= set(ResolvedProductionModels.__dataclass_fields__)

    for named in (
        "`distinct_from`",
        "`passed_over`",
        "`WorkflowSpecification.distinct_steps`",
        "`same_model`",
        "`RunStepDetail`",
        "`WorkflowGenerationError`",
        "`wiki.set_workflow`",
    ):
        assert named in decision, named

    for function in (choose_distinct, usable_models, passed_over, resolve_production_choices):
        assert f"`{function.__name__}`" in decision, function.__name__

    assert f"`{ProductionInvocationErrorCode.NO_DISTINCT_MODEL.value}`" in decision


def test_the_readmes_link_the_decision() -> None:
    for readme in READMES:
        assert f"(../../../docs/adrs/{ADR.name})" in readme.read_text(encoding="utf-8"), readme


def test_the_changelog_says_how_steps_keep_to_models_of_their_own() -> None:
    entry = unreleased()

    assert "### Distinct Models" in entry
    assert f"[ADR 0171]({ADR_URL})" in entry

    for named in (
        "`distinct_from`",
        f"`{ProductionInvocationErrorCode.NO_DISTINCT_MODEL.value}`",
        "`wiki judge set` and `wiki weigher set`",
        "`passed_over`",
        "`run show`",
        "`workflow show` and `workflow production`",
        "`workflow export`",
    ):
        assert named in entry, named
