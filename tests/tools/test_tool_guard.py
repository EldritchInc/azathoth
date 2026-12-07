"""Tests that a tool is given a run's data only when it may be given data so labelled (ADR 0163).

A tool step of a run whose label its tool may not be given gives it
nothing: the step fails before any input is written or any process starts,
saying which step, which tool, why, and how to let it. What the operator
declares here outranks what the tool declares, and an implementation that
may be given the run's data is chosen before one that may not.
"""

import asyncio
from uuid import UUID

import pytest

from azathoth.context import Context
from azathoth.sensitivity import Sensitivity
from azathoth.strategies import StrategyMetadata
from azathoth.tools import (
    SIDE_EFFECTS,
    SideEffect,
    ToolDataRefusedError,
    ToolDefinition,
    ToolImplementation,
    ToolImplementationCatalog,
    ToolImplementationResolver,
    ToolInputSchema,
    ToolOutputSchema,
    ToolRequirement,
    ToolSideEffectRefusedError,
    ToolStrategy,
)
from tests.tools.test_tool_declarations import declaring
from tests.tools.test_tool_guard_contract import (
    IMPLEMENTATION_ID,
    STEP_ID,
    TOOL_ID,
    RecordingExecutor,
    implementation,
    run_tool,
)

HINT = (
    "If it may, declare so with `azathoth tool policy {id} --data-labels {labels}`; "
    "otherwise choose a tool that may."
)


def strategy(
    chosen: ToolImplementation,
    executor: RecordingExecutor,
    declared_here: tuple[Sensitivity, ...] | None = None,
) -> ToolStrategy:
    """Return a tool step's strategy, with what this instance declares of its tool."""

    return ToolStrategy(
        metadata=StrategyMetadata(
            id=UUID(int=21), name="echo", description="Echo.", version="1.0.0"
        ),
        implementation=chosen,
        executor=executor,
        declared_here=declared_here,
    )


def refused(
    reason: str,
    labels: str,
    label: str = "restricted",
) -> str:
    """Return what a refused step says, for the contract's step and implementation."""

    return (
        f"Step {STEP_ID} sent nothing. Tool echo (implementation {IMPLEMENTATION_ID}) may not be "
        f"given {label} data: {reason} " + HINT.format(id=IMPLEMENTATION_ID, labels=labels)
    )


# A step


def test_a_tool_that_says_nothing_of_labels_is_given_nothing_of_a_restricted_run() -> None:
    executor = RecordingExecutor()

    with pytest.raises(ToolDataRefusedError) as raised:
        run_tool(Sensitivity.RESTRICTED, executor)

    assert str(raised.value) == refused(
        "it does not declare the labels it may be given, so it may be given only public and "
        "internal data.",
        "public,internal,restricted",
    )
    assert executor.calls == []


def test_a_tool_that_says_it_may_be_given_restricted_data_is_given_it() -> None:
    executor = RecordingExecutor()

    assert (
        strategy(declaring(data_labels=["restricted"]), executor).refusal(Sensitivity.RESTRICTED)
        is None
    )


def test_a_tool_declaring_only_public_data_is_refused_unlabelled_data_as_internal() -> None:
    found = strategy(declaring(data_labels=["public"]), RecordingExecutor())

    assert found.refusal(None) == refused(
        "it declares it may be given only public data.", "public,internal", "internal"
    ).removeprefix(f"Step {STEP_ID} sent nothing. ")
    assert found.refusal(Sensitivity.PUBLIC) is None


def test_what_this_instance_declares_outranks_what_the_tool_declares() -> None:
    allowed = strategy(implementation(), RecordingExecutor(), declared_here=EVERY)
    narrowed = strategy(
        declaring(data_labels=["public", "internal", "restricted"]),
        RecordingExecutor(),
        declared_here=(Sensitivity.PUBLIC,),
    )

    assert allowed.refusal(Sensitivity.RESTRICTED) is None
    assert allowed.data_labels == (EVERY, "policy")
    assert narrowed.refusal(Sensitivity.INTERNAL) == refused(
        "this instance declares it may be given only public data.", "public,internal", "internal"
    ).removeprefix(f"Step {STEP_ID} sent nothing. ")


EVERY = (Sensitivity.PUBLIC, Sensitivity.INTERNAL, Sensitivity.RESTRICTED)


# Choosing an implementation


DEFINITION = ToolDefinition(
    id=TOOL_ID,
    name="echo",
    description="Echo.",
    version="1.0.0",
    input_schema=ToolInputSchema(json_schema={"type": "object"}),
    output_schema=ToolOutputSchema(json_schema={"type": "object"}),
)

UNDECLARED = implementation()

PRIVATE = declaring(
    id="81630000-0000-4000-8000-000000000043",
    data_labels=["public", "internal", "restricted"],
)

IN_PROCESS = implementation("workflow").model_copy(
    update={"id": UUID("81630000-0000-4000-8000-000000000044")}
)


def resolver(
    *implementations: ToolImplementation,
    declared_here: dict[UUID, tuple[Sensitivity, ...]] | None = None,
) -> ToolImplementationResolver:
    """Return a resolver over these implementations of the echo tool."""

    return ToolImplementationResolver(
        ToolImplementationCatalog(implementations=implementations), declared_here
    )


def test_an_implementation_that_may_be_given_the_runs_data_is_chosen_first() -> None:
    found = resolver(UNDECLARED, PRIVATE).resolve_for_requirement(
        DEFINITION, ToolRequirement(name="echo", version="1.0.0"), Sensitivity.RESTRICTED
    )

    assert [each.id for each in found] == [PRIVATE.id, UNDECLARED.id]


def test_otherwise_implementations_are_chosen_as_they_always_were() -> None:
    requirement = ToolRequirement(name="echo", version="1.0.0")

    assert resolver(UNDECLARED, IN_PROCESS).resolve_for_requirement(
        DEFINITION, requirement, Sensitivity.INTERNAL
    ) == (IN_PROCESS, UNDECLARED)
    assert resolver(UNDECLARED, PRIVATE).resolve_for_requirement(DEFINITION, requirement) == (
        UNDECLARED,
        PRIVATE,
    )


def test_what_this_instance_declares_decides_which_is_chosen() -> None:
    found = resolver(
        UNDECLARED, PRIVATE, declared_here={UNDECLARED.id: EVERY, PRIVATE.id: (Sensitivity.PUBLIC,)}
    )

    assert found.resolve_for_requirement(
        DEFINITION, ToolRequirement(name="echo", version="1.0.0"), Sensitivity.RESTRICTED
    ) == (UNDECLARED, PRIVATE)
    assert found.data_labels(UNDECLARED) == (EVERY, "policy")
    assert found.data_labels(PRIVATE) == ((Sensitivity.PUBLIC,), "policy")
    assert resolver(PRIVATE).data_labels(PRIVATE) == (EVERY, "implementation")
    assert resolver(UNDECLARED).data_labels(UNDECLARED) == (
        (Sensitivity.PUBLIC, Sensitivity.INTERNAL),
        "undeclared",
    )


# What an instance refuses tools do


ALLOW = (
    "Allow it with `azathoth tool allow --side-effects {effects}`, or choose a tool that does not."
)


def refusing(
    chosen: ToolImplementation,
    *refused: SideEffect,
) -> ToolStrategy:
    """Return a step's strategy where this instance refuses these side effects."""

    return ToolStrategy(
        metadata=StrategyMetadata(
            id=UUID(int=21), name="echo", description="Echo.", version="1.0.0"
        ),
        implementation=chosen,
        executor=RecordingExecutor(),
        refused=frozenset(refused),
    )


def test_a_tool_that_declares_nothing_may_do_anything_and_so_runs_nowhere_anything_is_refused() -> (
    None
):
    assert refusing(implementation(), "send").side_effect_refusal() == (
        f"Tool echo (implementation {IMPLEMENTATION_ID}) may send, which this instance refuses: "
        "it does not declare what it does, so it may do anything. " + ALLOW.format(effects="send")
    )


def test_a_tool_that_declares_a_refused_side_effect_does_not_run() -> None:
    found = refusing(declaring(side_effects=["read", "send", "spend"]), "spend", "send", "delete")

    assert found.side_effect_refusal() == (
        f"Tool echo (implementation {IMPLEMENTATION_ID}) may send or spend, which this instance "
        "refuses: it declares it may send and spend. " + ALLOW.format(effects="send,spend")
    )


def test_a_tool_that_does_nothing_refused_runs() -> None:
    assert refusing(declaring(side_effects=[]), *SIDE_EFFECTS).side_effect_refusal() is None
    assert refusing(declaring(side_effects=["read"]), "send").side_effect_refusal() is None
    assert refusing(implementation()).side_effect_refusal() is None


def test_a_refused_tool_is_given_nothing_whatever_its_run() -> None:
    executor = RecordingExecutor()
    found = ToolStrategy(
        metadata=StrategyMetadata(
            id=UUID(int=21), name="echo", description="Echo.", version="1.0.0"
        ),
        implementation=implementation(),
        executor=executor,
        refused=frozenset({"write"}),
    )

    with pytest.raises(ToolSideEffectRefusedError) as raised:
        asyncio.run(found.run(Context()))

    assert str(raised.value).startswith("Tool echo")
    assert executor.calls == []


def test_an_implementation_that_does_nothing_refused_is_chosen_first() -> None:
    reading = declaring(id="81630000-0000-4000-8000-000000000045", side_effects=["read"])

    found = ToolImplementationResolver(
        ToolImplementationCatalog(implementations=(UNDECLARED, reading)),
        refused=frozenset({"send"}),
    ).resolve_for_requirement(DEFINITION, ToolRequirement(name="echo", version="1.0.0"))

    assert found == (reading, UNDECLARED)
