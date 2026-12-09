"""Executable strategies backed by durable tool implementations."""

import asyncio

from pydantic import JsonValue

from azathoth.context import Context, active_step_lineage
from azathoth.revisions import content_digest
from azathoth.strategies import (
    StrategyExecutionMetrics,
    StrategyMetadata,
    StrategyOutcome,
    StrategyResourceBinding,
)
from azathoth.tools.content import active_tool_content, content_input_files
from azathoth.tools.exceptions import ToolExecutionError
from azathoth.tools.extraction import ExtractionOutputError, keep_extraction
from azathoth.tools.implementation import ToolImplementation
from azathoth.tools.protocols import ToolExecutor

_WORKFLOW_INPUT_EVENT_TYPE = "workflow.input.bound"
_WORKFLOW_INPUT_EVENT_PRODUCER = "workflow-runner"


class ToolStrategy:
    """Execute one resolved durable tool implementation as a strategy."""

    def __init__(
        self,
        *,
        metadata: StrategyMetadata,
        implementation: ToolImplementation,
        executor: ToolExecutor,
    ) -> None:
        self._metadata = metadata
        self._implementation = implementation
        self._executor = executor

    @property
    def metadata(self) -> StrategyMetadata:
        """Return stable identifying metadata for this strategy."""

        return self._metadata

    @property
    def implementation(self) -> ToolImplementation:
        """Return the resolved tool implementation."""

        return self._implementation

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
        access = active_tool_content()
        source = self._implementation.extraction_source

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
        # their journals (ADR 0117).
        #
        return StrategyOutcome(
            output=output,
            resources=resources,
            metrics=StrategyExecutionMetrics(estimated_cost_usd=0.0),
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
