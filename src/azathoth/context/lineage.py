"""Where a workflow run came from, recorded in its initial context (ADR 0104).

A run started by a step of another run is that step's child. Its initial
context holds one `workflow.lineage.received` event: how deeply it is nested,
the step that started it, and the run at the top of the tree. A run started
from outside Azathoth has no such event; it is a root, at depth 0, and records
exactly the context it always has.

While a step runs, the runner makes the step's lineage current, so that
anything the step starts as a child can learn where it was started from. The
engine, not a tool, bounds how deeply runs nest: a child beyond
`MAX_WORKFLOW_DEPTH` is refused.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    SerializerFunctionWrapHandler,
    ValidationError,
    model_serializer,
)

from azathoth.context.agent import run_agent
from azathoth.context.allowance import RunModels, run_models
from azathoth.context.budget import run_budget
from azathoth.context.models import Context, ContextEvent
from azathoth.context.origin import Caller, run_caller, started_for_production
from azathoth.context.sensitivity import input_sensitivities
from azathoth.sensitivity import (
    Sensitivity,
    effective_sensitivity,
    most_sensitive,
    stored_sensitivity,
)

LINEAGE_EVENT_TYPE = "workflow.lineage.received"
"""The event type of a child run's lineage in its initial context."""

LINEAGE_PRODUCER = "azathoth.lineage"
"""The producer of every lineage event."""

MAX_WORKFLOW_DEPTH = 8
"""The deepest a child run may be nested below its root run."""


class LineageError(ValueError):
    """Raised when recorded or supplied lineage is not valid lineage."""


class WorkflowDepthError(ValueError):
    """Raised when a child run would be nested beyond `MAX_WORKFLOW_DEPTH`."""


class LineageRun(BaseModel):
    """One run in a lineage: its workflow and the run's own ID."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    workflow_id: UUID
    run_id: UUID


class LineageStep(LineageRun):
    """One attempt of one step of a run: where a child run was started from."""

    step_id: UUID
    attempt: int = Field(ge=1)


class _LabelledLineage(BaseModel):
    """Lineage that may carry the label of the run it came from (ADR 0123), and its budget.

    An internal run's lineage carries no label, and a run given no budget
    of its own carries none, so lineage dumps exactly as it did before it
    carried either. `budget_usd` is the budget the tree's root run was given
    when it was started (ADR 0164). `production` says the tree's root was
    started as a production invocation, and `caller` who started it; a tree
    that is neither carries neither (ADR 0165). `models` are the models the
    tree's root may use, when it was given them, as the wiki's judge and
    weigher are (ADR 0169). `agent_id` is the agent the tree acts for, when its
    root was started for one (ADR 0174).
    """

    sensitivity: Sensitivity | None = None
    budget_usd: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    production: bool = False
    caller: Caller | None = None
    models: RunModels | None = None
    agent_id: UUID | None = None

    @model_serializer(mode="wrap")
    def omit_internal_sensitivity(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, JsonValue]:
        """Leave out a label, budget, production, caller, models or agent the lineage lacks."""

        data: dict[str, JsonValue] = handler(self)

        if self.sensitivity is None:
            data.pop("sensitivity", None)

        if self.budget_usd is None:
            data.pop("budget_usd", None)

        if not self.production:
            data.pop("production", None)

        if self.caller is None:
            data.pop("caller", None)

        if self.models is None:
            data.pop("models", None)

        if self.agent_id is None:
            data.pop("agent_id", None)

        return data


class WorkflowLineage(_LabelledLineage):
    """The lineage a child run records: its depth, its parent step and its root run.

    It carries its parent run's label when that run is not internal, so a
    child is never less sensitive than the run that started it (ADR 0123).
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    depth: int = Field(ge=1)
    parent: LineageStep
    root: LineageRun


class StepLineage(_LabelledLineage):
    """What a running step tells a child about itself.

    `step` is the step's attempt, `depth` the depth of the run it belongs to,
    and `root` that run's root. A child run records them as its lineage, one
    level deeper. `sensitivity` is the label of the run the step belongs to,
    when it is not internal (ADR 0123).
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    step: LineageStep
    depth: int = Field(ge=0)
    root: LineageRun


def child_lineage(
    step: StepLineage,
    *,
    workflow_id: UUID,
) -> WorkflowLineage:
    """Return the lineage of a child run of one workflow, started by one step.

    Raises:
        WorkflowDepthError: The child would be nested beyond `MAX_WORKFLOW_DEPTH`.
    """

    depth = step.depth + 1

    if depth > MAX_WORKFLOW_DEPTH:
        raise WorkflowDepthError(
            f"Workflow {workflow_id} would run at depth {depth}, "
            f"beyond the limit of {MAX_WORKFLOW_DEPTH} nested workflows."
        )

    return WorkflowLineage(
        depth=depth,
        parent=step.step,
        root=step.root,
        sensitivity=step.sensitivity,
        budget_usd=step.budget_usd,
        production=step.production,
        caller=step.caller,
        models=step.models,
        agent_id=step.agent_id,
    )


def create_lineage_event(
    lineage: WorkflowLineage,
    *,
    occurred_at: datetime | None = None,
) -> ContextEvent:
    """Create the event that records one child run's lineage."""

    return ContextEvent(
        event_type=LINEAGE_EVENT_TYPE,
        payload=lineage.model_dump(mode="json"),
        producer=LINEAGE_PRODUCER,
        occurred_at=occurred_at if occurred_at is not None else datetime.now(UTC),
    )


def lineage_of(
    context: Context,
) -> WorkflowLineage | None:
    """Return the lineage a context records, or `None` for a root run's context.

    Raises:
        LineageError: The context holds more than one lineage event, or one
            that is not valid lineage.
    """

    events = context.by_type(LINEAGE_EVENT_TYPE)

    if not events:
        return None

    if len(events) > 1:
        raise LineageError(f"A context records lineage once; this one has {len(events)} events.")

    try:
        return WorkflowLineage.model_validate(events[0].payload)
    except ValidationError as error:
        raise LineageError(
            f"The context's lineage is not valid lineage: {_first_problem(error)}."
        ) from error


class RunLineage(BaseModel):
    """One run's place in its lineage: the run, its depth, its root, and its label.

    `sensitivity` is the run's label, or None for an internal run (ADR 0123).
    `budget_usd` is the budget its tree's root run was given, or None (ADR
    0164). `production` says its tree was started for production, and
    `caller` who started it, if its root recorded them (ADR 0165). `models`
    are the models its tree may use, if its root was given them (ADR 0169).
    `agent_id` is the agent its tree acts for, if its root was started for
    one (ADR 0174).
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    run: LineageRun
    depth: int = Field(ge=0)
    root: LineageRun
    sensitivity: Sensitivity | None = None
    budget_usd: float | None = Field(default=None, ge=0.0, allow_inf_nan=False)
    production: bool = False
    caller: Caller | None = None
    models: RunModels | None = None
    agent_id: UUID | None = None

    def step(
        self,
        *,
        step_id: UUID,
        attempt: int,
    ) -> StepLineage:
        """Return the lineage of one attempt of one of this run's steps."""

        return StepLineage(
            step=LineageStep(
                workflow_id=self.run.workflow_id,
                run_id=self.run.run_id,
                step_id=step_id,
                attempt=attempt,
            ),
            depth=self.depth,
            root=self.root,
            sensitivity=self.sensitivity,
            budget_usd=self.budget_usd,
            production=self.production,
            caller=self.caller,
            models=self.models,
            agent_id=self.agent_id,
        )


def context_sensitivity(
    context: Context,
) -> Sensitivity:
    """Return the label of a run started with this initial context (ADR 0123).

    It is the most sensitive of the labels its input was given and, for a
    child, its parent's label, which lineage carries only when it is not
    internal. A root run labelled by nothing is internal, and one whose
    input was labelled public is public.

    Raises:
        LineageError: The context's lineage is not valid lineage.
        ValueError: A sensitivity event holds no label Azathoth knows.
    """

    lineage = lineage_of(context)
    parent = () if lineage is None else (effective_sensitivity(lineage.sensitivity),)

    return most_sensitive((*input_sensitivities(context), *parent))


def run_lineage(
    context: Context,
    *,
    workflow_id: UUID,
    run_id: UUID,
) -> RunLineage:
    """Return the lineage of one run started with this initial context.

    A root run, whose context records no lineage, is its own root at depth 0,
    and holds its tree to the budget its context records it was given, if
    any; a child is held to its root's, as its lineage says (ADR 0164). A
    root is production when it was started as a production invocation, and
    its caller is the one its context records; a child's are its root's, as
    its lineage says, whatever started the child (ADR 0165). So is the agent
    it acts for (ADR 0174).
    The run's label is `context_sensitivity`'s, kept only when the run is not
    internal (ADR 0123).

    Raises:
        LineageError: The context's lineage is not valid lineage.
        RunBudgetError: The context's run budget is not one budget.
        RunCallerError: The context's caller is not one caller.
        RunModelsError: The context's models a run may use are not one set.
        RunAgentError: The context's agent is not one agent.
        ValueError: A sensitivity event holds no label Azathoth knows.
    """

    run = LineageRun(
        workflow_id=workflow_id,
        run_id=run_id,
    )

    lineage = lineage_of(context)
    label = context_sensitivity(context)
    sensitivity = stored_sensitivity(label)

    if lineage is None:
        return RunLineage(
            run=run,
            depth=0,
            root=run,
            sensitivity=sensitivity,
            budget_usd=run_budget(context),
            production=started_for_production(context),
            caller=run_caller(context),
            models=run_models(context),
            agent_id=run_agent(context),
        )

    return RunLineage(
        run=run,
        depth=lineage.depth,
        root=lineage.root,
        sensitivity=sensitivity,
        budget_usd=lineage.budget_usd,
        production=lineage.production,
        caller=lineage.caller,
        models=lineage.models,
        agent_id=lineage.agent_id,
    )


def encode_step_lineage(
    lineage: StepLineage,
) -> str:
    """Return one step's lineage as compact JSON, as a child process receives it."""

    return lineage.model_dump_json()


def decode_step_lineage(
    text: str,
) -> StepLineage:
    """Read one step's lineage from the JSON a child process received.

    Raises:
        LineageError: The text is not a step's lineage.
    """

    try:
        return StepLineage.model_validate_json(text)
    except ValidationError as error:
        raise LineageError(_first_problem(error)) from error


def _first_problem(
    error: ValidationError,
) -> str:
    """Describe the first problem pydantic found, briefly and without the value."""

    problem = error.errors(include_url=False, include_input=False)[0]
    location = ".".join(str(part) for part in problem["loc"])
    message = str(problem["msg"])

    return f"{location}: {message}" if location else message


_ACTIVE_STEP: ContextVar[StepLineage | None] = ContextVar(
    "azathoth_active_step_lineage",
    default=None,
)


def active_step_lineage() -> StepLineage | None:
    """Return the lineage of the step running in this context, if any."""

    return _ACTIVE_STEP.get()


@contextmanager
def running_step(
    lineage: StepLineage,
) -> Iterator[StepLineage]:
    """Make one step's lineage current for the work inside the block.

    The previous lineage is restored afterwards, so nested runs in one
    process each see their own steps.
    """

    token = _ACTIVE_STEP.set(lineage)

    try:
        yield lineage
    finally:
        _ACTIVE_STEP.reset(token)


__all__ = [
    "LINEAGE_EVENT_TYPE",
    "LINEAGE_PRODUCER",
    "MAX_WORKFLOW_DEPTH",
    "LineageError",
    "LineageRun",
    "LineageStep",
    "RunLineage",
    "StepLineage",
    "WorkflowDepthError",
    "WorkflowLineage",
    "active_step_lineage",
    "child_lineage",
    "context_sensitivity",
    "create_lineage_event",
    "decode_step_lineage",
    "encode_step_lineage",
    "lineage_of",
    "run_lineage",
    "running_step",
]
