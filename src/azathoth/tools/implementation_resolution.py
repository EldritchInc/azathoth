"""Deterministic resolution of tool implementations."""

from collections.abc import Mapping
from uuid import UUID

from azathoth.sensitivity import Sensitivity, effective_sensitivity
from azathoth.tools.definition import ToolDefinition
from azathoth.tools.implementation import WORKFLOW_TOOL_RUNTIME, ToolImplementation
from azathoth.tools.implementation_catalog import ToolImplementationCatalog
from azathoth.tools.policy import DataLabelsFrom
from azathoth.tools.requirements import ToolRequirement


class ToolImplementationResolver:
    """Resolve implementations for durable tool definitions.

    `declared_here` holds the labels this instance's operator declares each
    implementation may be given, by implementation, which outrank those it
    declares itself (ADR 0163).
    """

    def __init__(
        self,
        catalog: ToolImplementationCatalog,
        declared_here: Mapping[UUID, tuple[Sensitivity, ...]] | None = None,
    ) -> None:
        self._catalog = catalog
        self._declared_here = dict(declared_here or {})

    def data_labels(
        self,
        implementation: ToolImplementation,
    ) -> tuple[tuple[Sensitivity, ...], DataLabelsFrom]:
        """Return the labels an implementation may be given here, and what says so."""

        declared = self._declared_here.get(implementation.id)

        if declared is not None:
            return declared, "policy"

        if implementation.data_labels is None:
            return implementation.data_labels_in_effect, "undeclared"

        return implementation.data_labels, "implementation"

    def may_receive(
        self,
        implementation: ToolImplementation,
        label: Sensitivity | None,
    ) -> bool:
        """Return whether data of a label may be given to an implementation here."""

        return effective_sensitivity(label) in self.data_labels(implementation)[0]

    def resolve(
        self,
        definition: ToolDefinition,
    ) -> tuple[ToolImplementation, ...]:
        """Return implementations satisfying one exact tool definition."""

        return self._catalog.implementations_for_version(
            definition.id,
            definition.version,
        )

    def resolve_for_requirement(
        self,
        definition: ToolDefinition,
        requirement: ToolRequirement,
        sensitivity: Sensitivity | None = None,
    ) -> tuple[ToolImplementation, ...]:
        """Return implementations satisfying implementation constraints.

        A requirement that names a runtime is satisfied only by
        implementations on it. One that names none is satisfied by every
        implementation, those that run child workflows in process first
        (ADR 0159): a step asks for a child in a process of its own by
        naming the `process` runtime. Before either, those that may be given
        data of the run's label `sensitivity` come first (ADR 0163).
        """

        implementations = self.resolve(definition)

        if requirement.runtime is not None:
            implementations = tuple(
                implementation
                for implementation in implementations
                if implementation.runtime == requirement.runtime
            )

        return tuple(
            sorted(
                implementations,
                key=lambda implementation: (
                    not self.may_receive(implementation, sensitivity),
                    requirement.runtime is None and implementation.runtime != WORKFLOW_TOOL_RUNTIME,
                ),
            )
        )

    def resolve_all(
        self,
        definitions: tuple[ToolDefinition, ...],
    ) -> tuple[tuple[ToolImplementation, ...], ...]:
        """Resolve implementations for definitions in declaration order."""

        return tuple(self.resolve(definition) for definition in definitions)

    def resolve_all_for_requirement(
        self,
        definitions: tuple[ToolDefinition, ...],
        requirement: ToolRequirement,
    ) -> tuple[tuple[ToolImplementation, ...], ...]:
        """Resolve implementations for definitions using one requirement."""

        return tuple(
            self.resolve_for_requirement(
                definition,
                requirement,
            )
            for definition in definitions
        )
