"""Executable strategies backed by durable tool implementations."""

import asyncio

from pydantic import JsonValue

from azathoth.context import Context, active_step_lineage
from azathoth.revisions import content_digest
from azathoth.sensitivity import Sensitivity, effective_sensitivity
from azathoth.strategies import (
    StrategyExecutionMetrics,
    StrategyMetadata,
    StrategyOutcome,
    StrategyResourceBinding,
)
from azathoth.tools.content import active_tool_content, content_input_files
from azathoth.tools.exceptions import (
    ToolDataRefusedError,
    ToolExecutionError,
    ToolSideEffectRefusedError,
)
from azathoth.tools.extraction import ExtractionOutputError, keep_extraction
from azathoth.tools.implementation import SideEffect, ToolImplementation
from azathoth.tools.policy import DataLabelsFrom, tool_data_refusal, tool_side_effect_refusal
from azathoth.tools.protocols import ToolExecutor
from azathoth.tools.replay import replay_reads, tool_replay_key

_WORKFLOW_INPUT_EVENT_TYPE = "workflow.input.bound"
_WORKFLOW_INPUT_EVENT_PRODUCER = "workflow-runner"


class ToolStrategy:
    """Execute one resolved durable tool implementation as a strategy.

    `declared_here` is the labels this instance's operator declares the
    implementation may be given, which outrank its own, and `refused` the
    side effects the instance refuses (ADR 0163). A step whose tool may do
    something refused, or whose run is labelled otherwise, gives the tool
    nothing, and fails.
    """

    def __init__(
        self,
        *,
        metadata: StrategyMetadata,
        implementation: ToolImplementation,
        executor: ToolExecutor,
        declared_here: tuple[Sensitivity, ...] | None = None,
        refused: frozenset[SideEffect] = frozenset(),
    ) -> None:
        self._metadata = metadata
        self._implementation = implementation
        self._executor = executor
        self._declared_here = declared_here
        self._refused = refused

    def side_effect_refusal(self) -> str | None:
        """Return why the tool may not run here, for what it may do, or None when it may."""

        return tool_side_effect_refusal(
            tool=self._metadata.name,
            implementation=self._implementation,
            refused=self._refused,
        )

    @property
    def data_labels(self) -> tuple[tuple[Sensitivity, ...], DataLabelsFrom]:
        """Return the labels the tool may be given here, and what says so (ADR 0163)."""

        if self._declared_here is not None:
            return self._declared_here, "policy"

        if self._implementation.data_labels is None:
            return self._implementation.data_labels_in_effect, "undeclared"

        return self._implementation.data_labels, "implementation"

    def refusal(
        self,
        label: Sensitivity | None,
    ) -> str | None:
        """Return why the tool may not be given data of a label, or None when it may."""

        labels, labels_from = self.data_labels
        effective = effective_sensitivity(label)

        if effective in labels:
            return None

        return tool_data_refusal(
            tool=self._metadata.name,
            implementation_id=self._implementation.id,
            labels=labels,
            labels_from=labels_from,
            label=effective,
        )

    @property
    def metadata(self) -> StrategyMetadata:
        """Return stable identifying metadata for this strategy."""

        return self._metadata

    @property
    def context_reads(self) -> frozenset[str]:
        """Return no event types: a tool reads only its bound inputs."""

        return frozenset()

    @property
    def implementation(self) -> ToolImplementation:
        """Return the resolved tool implementation."""

        return self._implementation

    def replay_key(self, context: Context) -> str | None:
        """Return the key the tool's output would be kept under, or None when it is not replayable.

        It is the key of the implementation's digest, the inputs the step
        binds, and what the tool reads at, run now by the running step
        (ADR 0177).
        """

        if not self._implementation.replayable:
            return None

        return tool_replay_key(
            implementation=content_digest(self._implementation),
            inputs=self._inputs_from_context(context),
            reads=replay_reads(self._executor, self._implementation),
        )

    async def run(
        self,
        context: Context,
    ) -> StrategyOutcome:
        """Execute the resolved tool using workflow-bound inputs.

        Content inputs are given as files of the content their handles name,
        from the running step's content access, and an extraction output is
        kept in its content store, recorded as a resource of the step, and
        replaced by its handle (ADR 0114). A tool that extracts from a value
        it is given is refused before it runs when the run has no content
        store to keep the value and its extraction in (ADR 0168).
        """

        step = active_step_lineage()
        ran_nothing = "" if step is None else f"Step {step.step.step_id} ran nothing. "

        #
        # A tool that may do what this instance refuses does not run, and
        # one is given nothing of a run whose label it may not be given: the
        # step fails before any input is written or any process starts.
        #
        side_effects = self.side_effect_refusal()

        if side_effects is not None:
            raise ToolSideEffectRefusedError(f"{ran_nothing}{side_effects}")

        refused = None if step is None else self.refusal(step.sensitivity)

        if step is not None and refused is not None:
            raise ToolDataRefusedError(f"Step {step.step.step_id} sent nothing. {refused}")

        access = active_tool_content()
        source = self._implementation.extraction_source
        key = self.replay_key(context)

        if source is not None and access is None:
            raise ExtractionOutputError(
                f"Tool {self._metadata.name} extracts from its {source!r} input, which this "
                "run cannot keep: it has no content store."
            )

        resources: tuple[StrategyResourceBinding, ...] = (
            StrategyResourceBinding(
                kind="tool",
                identifier=str(self._implementation.id),
                attributes={
                    "tool_id": str(self._implementation.tool_id),
                    "tool_version": self._implementation.tool_version,
                    "runtime": self._implementation.runtime,
                    "implementation_digest": content_digest(self._implementation),
                },
            ),
        )

        async with content_input_files(
            self._implementation,
            self._inputs_from_context(context),
            tool=self._metadata.name,
            access=access,
            run_id=step.step.run_id if step is not None else None,
        ) as inputs:
            output: JsonValue = await self._executor.execute(
                self._implementation,
                inputs,
            )

            #
            # An extraction output implies content inputs, which were given
            # only from content access, or an extraction source, refused
            # above without it, so the access is there to keep it in.
            #
            if self._implementation.extraction_output is not None and access is not None:
                output, kept = await asyncio.to_thread(
                    keep_extraction,
                    self._implementation,
                    output,
                    tool=self._metadata.name,
                    given=inputs,
                    store=access.store,
                )
                resources = (*resources, kept)

        #
        # A tool calls no model, so its own work costs nothing. A tool that
        # starts child runs costs what they did, which the runner adds from
        # their journals (ADR 0117). A replayable tool's output names its
        # key, so it is kept for replaying (ADR 0177).
        #
        return StrategyOutcome(
            output=output,
            resources=resources,
            metrics=StrategyExecutionMetrics(estimated_cost_usd=0.0, replay_key=key),
        )

    @staticmethod
    def _inputs_from_context(
        context: Context,
    ) -> dict[str, JsonValue]:
        """Return tool inputs bound into the current workflow step context."""

        inputs: dict[str, JsonValue] = {}

        for event in context.by_type(
            _WORKFLOW_INPUT_EVENT_TYPE,
        ):
            if event.producer != _WORKFLOW_INPUT_EVENT_PRODUCER:
                continue

            name = event.payload.get("name")

            if not isinstance(name, str) or not name:
                raise ToolExecutionError(
                    "Workflow-bound tool inputs require a non-empty string name."
                )

            if "value" not in event.payload:
                raise ToolExecutionError(
                    f"Workflow-bound tool input {name!r} is missing its value."
                )

            if name in inputs:
                raise ToolExecutionError(
                    f"Workflow-bound tool input {name!r} was bound more than once."
                )

            inputs[name] = event.payload["value"]

        return inputs
