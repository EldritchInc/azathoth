"""Choose a model of its own for each step that must differ from another (ADR 0171)."""

from collections.abc import Callable, Mapping, Sequence
from typing import TypeVar
from uuid import UUID

from azathoth.providers import same_model
from azathoth.workflows.models import WorkflowSpecification

Option = TypeVar("Option")
"""What a step may run as: a strategy, a fixed model or a model's identifier."""


def choose_distinct(
    specification: WorkflowSpecification,
    options: Mapping[UUID, Sequence[Option]],
    model: Callable[[Option], str | None],
) -> dict[UUID, Option] | None:
    """Return each step's first option whose model no step it must differ from took.

    `options` gives each step's options in the order it prefers them, and
    `model` names the model an option runs on, or None when it runs on none.
    A step with no step to differ from takes its first option. The others
    are chosen in the workflow's order, each taking its first option whose
    model differs from those already taken by the steps it must differ from,
    whichever named the other; when that leaves a later step none, the
    earlier step takes its next option instead. So a workflow whose first
    options already differ runs on them.

    Returns None when no choice gives each such step a model of its own.
    """

    steps = [step.id for step in specification.steps if step.id in options]
    constrained = [step_id for step_id in steps if specification.distinct_steps(step_id)]
    chosen: dict[UUID, Option] = {}

    def differs(
        option: Option,
        taken: list[Option],
    ) -> bool:
        mine = model(option)

        return mine is None or not any(
            (theirs := model(other)) is not None and same_model(mine, theirs) for other in taken
        )

    def choose(position: int) -> bool:
        if position == len(constrained):
            return True

        step_id = constrained[position]
        taken = [
            chosen[other] for other in specification.distinct_steps(step_id) if other in chosen
        ]

        for option in options[step_id]:
            if not differs(option, taken):
                continue

            chosen[step_id] = option

            if choose(position + 1):
                return True

            del chosen[step_id]

        return False

    if not choose(0):
        return None

    return {
        step_id: chosen[step_id] if step_id in chosen else options[step_id][0]
        for step_id in steps
        if step_id in chosen or options[step_id]
    }


def usable_models(
    specification: WorkflowSpecification,
    options: Mapping[UUID, Sequence[Option]],
    model: Callable[[Option], str | None],
) -> str:
    """Return what each step that must differ could use, as a refusal says it."""

    def usable(
        step_id: UUID,
    ) -> str:
        named = [each for each in (model(option) for option in options[step_id]) if each]

        return ", ".join(named) if named else "none"

    return "; ".join(
        f"step {step.id} may use {usable(step.id)}"
        for step in specification.steps
        if step.id in options and specification.distinct_steps(step.id)
    )
