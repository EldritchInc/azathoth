"""A tool's current definition, implementations and test cases as the service API shows them.

Importing a tool document makes its artifacts current (ADR 0122); `tool
show`, `tool implementations`, `tool implementation-show`, `tool
test-cases` and `tool test-case-show` read those, and so do the calls
these views serve (ADR 0140), so a tool a remote holds is shown as one
here is.
"""

import shlex
from uuid import UUID

from azathoth.api.authorship import author_view
from azathoth.api.models import (
    ToolDefinitionDetail,
    ToolImplementationDetail,
    ToolImplementationSummary,
    ToolMcpBinding,
    ToolTestCaseDetail,
    ToolTestCaseSummary,
)
from azathoth.tools import ToolDataLabelPolicy, ToolDefinition, ToolImplementation, ToolTestCase


def definition_detail(
    definition: ToolDefinition,
) -> ToolDefinitionDetail:
    """Return the API's view of one tool version's current definition."""

    return ToolDefinitionDetail(
        id=definition.id,
        name=definition.name,
        version=definition.version,
        description=definition.description,
        input_schema=dict(definition.input_schema.json_schema),
        output_schema=dict(definition.output_schema.json_schema),
        command=f"azathoth tool show {definition.id} --version {shlex.quote(definition.version)}",
    )


def implementation_summary(
    implementation: ToolImplementation,
) -> ToolImplementationSummary:
    """Return what a list of a tool version's implementations shows of one."""

    return ToolImplementationSummary(
        implementation_id=implementation.id,
        tool_id=implementation.tool_id,
        tool_version=implementation.tool_version,
        version=implementation.version,
        runtime=implementation.runtime,
        command=f"azathoth tool implementation-show {implementation.id}",
    )


def implementation_detail(
    implementation: ToolImplementation,
    policy: ToolDataLabelPolicy | None = None,
) -> ToolImplementationDetail:
    """Return one implementation with what it runs, and what it may do and be given (ADR 0163).

    The labels it may be given are the operator's policy, when one stands,
    else its own declaration.
    """

    binding = implementation.mcp

    return ToolImplementationDetail(
        **implementation_summary(implementation).model_dump(),
        entrypoint=implementation.entrypoint if binding is None else None,
        argv=implementation.command,
        timeout_seconds=implementation.timeout_seconds,
        environment=implementation.environment,
        mcp=(
            None
            if binding is None
            else ToolMcpBinding(
                server=binding.server.describe(),
                tool=binding.tool,
                schema_digest=binding.schema_digest,
                authorization=binding.credentials.authorization,
            )
        ),
        side_effects=implementation.side_effects_in_effect,
        side_effects_declared=implementation.side_effects is not None,
        replayable=implementation.replayable,
        data_labels=(
            implementation.data_labels_in_effect if policy is None else policy.data_labels
        ),
        data_labels_from=(
            "policy"
            if policy is not None
            else "undeclared"
            if implementation.data_labels is None
            else "implementation"
        ),
        data_labels_declared_by=None if policy is None else author_view(policy.author),
        data_labels_declared_at=None if policy is None else policy.declared_at,
        source=implementation.source,
    )


def verification_case_summary(
    test_case: ToolTestCase,
) -> ToolTestCaseSummary:
    """Return what a list of a tool's verification cases shows of one."""

    return ToolTestCaseSummary(
        test_case_id=test_case.id,
        tool_id=test_case.tool_id,
        name=test_case.name,
        command=f"azathoth tool test-case-show {test_case.id}",
    )


def verification_case_detail(
    test_case: ToolTestCase,
) -> ToolTestCaseDetail:
    """Return one verification case with its inputs and expected output."""

    return ToolTestCaseDetail(
        **verification_case_summary(test_case).model_dump(),
        description=test_case.description,
        inputs=dict(test_case.inputs),
        expected_output=dict(test_case.expected_output),
    )


def implementation_not_found_message(
    implementation_id: UUID,
) -> str:
    """Return what an implementation that is not kept is refused with."""

    return f"Tool implementation {implementation_id} is not configured."


def verification_case_not_found_message(
    test_case_id: UUID,
) -> str:
    """Return what a verification case that is not kept is refused with."""

    return f"Tool test case {test_case_id} is not configured."


__all__ = [
    "definition_detail",
    "implementation_detail",
    "implementation_not_found_message",
    "implementation_summary",
    "verification_case_detail",
    "verification_case_not_found_message",
    "verification_case_summary",
]
