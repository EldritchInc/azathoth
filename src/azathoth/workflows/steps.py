"""Workflow step specifications."""

import re
import string
from typing import Any, Self
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

from azathoth.prompting import (
    TEMPLATED_SPECIFICATIONS,
    PromptInputBinding,
    PromptSpecification,
    ReplaySettings,
)
from azathoth.revisions.digest import json_digest
from azathoth.tools import ToolRequirement
from azathoth.workflows.condition import WorkflowCondition
from azathoth.workflows.failure import WorkflowFailurePolicy
from azathoth.workflows.reads import MemoryRead
from azathoth.workflows.retry import WorkflowRetryPolicy
from azathoth.workflows.value import (
    WorkflowInputBinding,
    WorkflowValueBinding,
)


class ToolStepSpecification(BaseModel):
    """Describe a workflow step backed by a durable tool capability."""

    model_config = ConfigDict(frozen=True)

    requirement: ToolRequirement


def template_variables(
    text: str,
) -> frozenset[str]:
    """Return the names of the variables a template's text uses, as `str.format_map` reads them."""

    return frozenset(
        re.split(r"[.\[]", field, maxsplit=1)[0]
        for _, field, _, _ in string.Formatter().parse(text)
        if field
    )


class WorkflowStepSpecification(BaseModel):
    """Describe one independently configured step of a workflow.

    The optional message is what the step tells whoever is watching the
    workflow when it starts, for example "Counting words". A step without a
    message is silent. A step with a message may also emit its declared
    values once it succeeds. Both are presentation only: they never change
    how the step executes, is evaluated, or is optimized.

    A step that leaves them unset serializes without them, so its documents
    and content digests are unchanged.

    The optional confidence names one of the step's declared outputs as the
    step's confidence in what it produced (ADR 0098). A step without one
    serializes without it.

    `distinct_from` names the steps whose model this step must never run
    on, and none of them on its own, so a check never runs on the model
    whose work it checks (ADR 0171). Only a step that asks a model names
    any. A step naming none serializes without it.
    """

    model_config = ConfigDict(frozen=True)

    id: UUID = Field(default_factory=uuid4)

    specification: PromptSpecification | ToolStepSpecification

    depends_on: tuple[UUID, ...] = ()
    inputs: tuple[WorkflowInputBinding, ...] = ()
    outputs: tuple[WorkflowValueBinding, ...] = ()
    conditions: tuple[WorkflowCondition, ...] = ()

    retry_policy: WorkflowRetryPolicy = Field(
        default_factory=WorkflowRetryPolicy,
    )

    failure_policy: WorkflowFailurePolicy = WorkflowFailurePolicy.FAIL_WORKFLOW

    message: str | None = Field(
        default=None,
        min_length=1,
    )

    emit_values: bool = False

    confidence: str | None = Field(
        default=None,
        min_length=1,
    )

    replay: ReplaySettings | None = None
    """How the step replays its model's recorded answers, if it does (ADR 0153)."""

    distinct_from: tuple[UUID, ...] = ()
    """The steps whose model this step must never run on, nor they on its (ADR 0171)."""

    reads: tuple[MemoryRead, ...] = ()
    """The memory this step reads, each read filling one variable of its template (ADR 0172)."""

    @model_validator(mode="after")
    def validate_confidence_output(self) -> Self:
        """Ensure a declared confidence names one of the step's declared outputs.

        Raises:
            ValueError: The confidence names an output the step does not
                declare.
        """

        if self.confidence is None:
            return self

        if self.confidence not in {binding.name for binding in self.outputs}:
            raise ValueError(
                f"Workflow step {self.id} declares confidence {self.confidence!r}, "
                "which is not one of its declared outputs."
            )

        return self

    @model_validator(mode="after")
    def validate_emitted_values(self) -> Self:
        """Ensure a step emits values only alongside a message and declared outputs.

        Raises:
            ValueError: The step emits values without a message, or without
                declared outputs.
        """

        if not self.emit_values:
            return self

        if self.message is None:
            raise ValueError(f"Workflow step {self.id} emits values but declares no message.")

        if not self.outputs:
            raise ValueError(f"Workflow step {self.id} emits values but declares no outputs.")

        return self

    @model_validator(mode="after")
    def validate_prompt_input_bindings(self) -> Self:
        """Ensure every prompt variable bound to a step input names a declared input.

        Raises:
            ValueError: A prompt variable binds an input the step does not
                declare.
        """

        if not isinstance(self.specification, TEMPLATED_SPECIFICATIONS):
            return self

        declared = {binding.name for binding in self.inputs}

        for binding in self.specification.template.bindings:
            if isinstance(binding, PromptInputBinding) and binding.input_name not in declared:
                raise ValueError(
                    f"Workflow step {self.id} prompt variable {binding.variable_name!r} "
                    f"binds input {binding.input_name!r}, which the step does not declare."
                )

        return self

    @model_validator(mode="after")
    def validate_reads(self) -> Self:
        """Ensure each read fills a variable its template uses and nothing else fills (ADR 0172).

        Raises:
            ValueError: A step no template renders declares reads, or a read
                fills a variable the template does not use, a binding fills
                too, or another read fills, or takes what it reads from an
                input the step does not declare.
        """

        if not self.reads:
            return self

        if not isinstance(self.specification, TEMPLATED_SPECIFICATIONS):
            raise ValueError(
                f"Workflow step {self.id} declares reads, and only a step whose prompt a "
                "template renders reads memory into it."
            )

        template = self.specification.template
        used = template_variables(template.text)
        bound = {binding.variable_name for binding in template.bindings}
        declared = {binding.name for binding in self.inputs}
        filled: set[str] = set()

        for read in self.reads:
            if read.variable not in used:
                raise ValueError(
                    f"Workflow step {self.id} reads into variable {read.variable!r}, which its "
                    "template does not use."
                )

            if read.variable in bound:
                raise ValueError(
                    f"Workflow step {self.id} binds variable {read.variable!r} and reads into "
                    "it too."
                )

            if read.variable in filled:
                raise ValueError(
                    f"Workflow step {self.id} reads into variable {read.variable!r} more than once."
                )

            filled.add(read.variable)

            for name in read.inputs:
                if name not in declared:
                    raise ValueError(
                        f"Workflow step {self.id} reads variable {read.variable!r} from input "
                        f"{name!r}, which the step does not declare."
                    )

        return self

    @model_validator(mode="after")
    def validate_replay_asks_a_model(self) -> Self:
        """Ensure only a step that asks a model replays its answers (ADR 0153).

        Raises:
            ValueError: A tool step names a replay setting.
        """

        if self.replay is not None and isinstance(self.specification, ToolStepSpecification):
            raise ValueError(
                f"Workflow step {self.id} runs a tool, and only a step that asks a model "
                "replays its answers."
            )

        return self

    @model_validator(mode="after")
    def validate_distinct_from(self) -> Self:
        """Ensure only a step that asks a model names steps it must differ from, each once.

        Raises:
            ValueError: A tool step names steps, or the step names itself or
                one step more than once.
        """

        if not self.distinct_from:
            return self

        if isinstance(self.specification, ToolStepSpecification):
            raise ValueError(
                f"Workflow step {self.id} runs a tool, and only a step that asks a model "
                "runs on a model other than another step's."
            )

        if self.id in self.distinct_from:
            raise ValueError(f"Workflow step {self.id} cannot run on a model other than its own.")

        for named in self.distinct_from:
            if self.distinct_from.count(named) > 1:
                raise ValueError(
                    f"Workflow step {self.id} names step {named} more than once in distinct_from."
                )

        return self

    @property
    def definition_digest(
        self,
    ) -> str:
        """Return the digest of what the step is, but for how it replays (ADR 0153).

        Scope `step` finds only answers recorded with it, so changing what the step
        asks starts its answers afresh, while changing its slots does not.
        """

        definition = self.model_dump(mode="json")
        definition.pop("replay", None)

        return json_digest(definition)

    @model_serializer(mode="wrap")
    def serialize_without_unset_presentation_fields(
        self,
        handler: SerializerFunctionWrapHandler,
    ) -> dict[str, Any]:
        """Serialize the step, omitting unset presentation fields and what it does not name."""

        serialized: dict[str, Any] = handler(self)

        if serialized.get("message") is None:
            serialized.pop("message", None)

        if not serialized.get("emit_values"):
            serialized.pop("emit_values", None)

        if serialized.get("confidence") is None:
            serialized.pop("confidence", None)

        if serialized.get("replay") is None:
            serialized.pop("replay", None)

        if not serialized.get("distinct_from"):
            serialized.pop("distinct_from", None)

        if not serialized.get("reads"):
            serialized.pop("reads", None)

        return serialized
