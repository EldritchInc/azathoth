"""Tool command dispatch for the Azathoth CLI."""

from argparse import Namespace
from collections.abc import Callable
from pathlib import Path
from typing import cast
from uuid import UUID

from azathoth.cli.parsing import (
    TOOL_ACTION_ATTRIBUTE,
    TOOL_ALLOW_ACTION,
    TOOL_CLEAR_DATA_LABELS_ATTRIBUTE,
    TOOL_DATA_LABELS_ATTRIBUTE,
    TOOL_DOCUMENT_ATTRIBUTE,
    TOOL_EXPORT_ACTION,
    TOOL_FROM_MCP_ACTION,
    TOOL_HISTORY_ACTION,
    TOOL_HISTORY_LIMIT_ATTRIBUTE,
    TOOL_HISTORY_VERSION_ATTRIBUTE,
    TOOL_ID_ATTRIBUTE,
    TOOL_IMPLEMENTATION_ID_ATTRIBUTE,
    TOOL_IMPLEMENTATION_SHOW_ACTION,
    TOOL_IMPLEMENTATIONS_ACTION,
    TOOL_IMPORT_ACTION,
    TOOL_INSTALL_STANDARD_ACTION,
    TOOL_LIST_ACTION,
    TOOL_MCP_AUTHORIZATION_ATTRIBUTE,
    TOOL_MCP_COMMAND_ATTRIBUTE,
    TOOL_MCP_GRANTS_ATTRIBUTE,
    TOOL_MCP_TIMEOUT_ATTRIBUTE,
    TOOL_MCP_TOOL_ATTRIBUTE,
    TOOL_MCP_URL_ATTRIBUTE,
    TOOL_POLICY_ACTION,
    TOOL_REFUSE_ACTION,
    TOOL_REVISION_ATTRIBUTE,
    TOOL_SHOW_ACTION,
    TOOL_SIDE_EFFECTS_ATTRIBUTE,
    TOOL_TEST_CASE_ID_ATTRIBUTE,
    TOOL_TEST_CASE_SHOW_ACTION,
    TOOL_TEST_CASES_ACTION,
    TOOL_USAGE_ACTION,
    TOOL_VERIFY_ACTION,
    TOOL_VERSION_ATTRIBUTE,
    TOOL_VERSIONS_ACTION,
)
from azathoth.sensitivity import Sensitivity
from azathoth.tools import SideEffect

ToolIdentifierHandler = Callable[[UUID], int]
ToolImportHandler = Callable[[Path], int]
ToolInstallHandler = Callable[[], int]
ToolListHandler = Callable[[], int]
ToolVersionHandler = Callable[..., int]
ToolHistoryHandler = Callable[..., int]
ToolFromMcpHandler = Callable[..., int]
ToolPolicyHandler = Callable[..., int]


def dispatch_tool_command(
    arguments: Namespace,
    *,
    export_tool: ToolVersionHandler,
    import_tool: ToolImportHandler,
    install_standard_tools: ToolInstallHandler,
    list_tool_history: ToolHistoryHandler,
    list_tool_implementations: ToolVersionHandler,
    list_tool_test_cases: ToolIdentifierHandler,
    list_tool_versions: ToolIdentifierHandler,
    list_tools: ToolListHandler,
    show_tool: ToolVersionHandler,
    show_tool_implementation: ToolIdentifierHandler,
    show_tool_test_case: ToolIdentifierHandler,
    tool_policy: ToolPolicyHandler,
    refuse_tool_side_effects: ToolPolicyHandler,
    allow_tool_side_effects: ToolPolicyHandler,
    tool_usage: ToolIdentifierHandler,
    verify_tool: ToolVersionHandler,
    tool_from_mcp: ToolFromMcpHandler,
) -> int | None:
    """Dispatch one parsed tool command."""

    action = cast(
        str | None,
        getattr(
            arguments,
            TOOL_ACTION_ATTRIBUTE,
            None,
        ),
    )

    if action == TOOL_LIST_ACTION:
        return list_tools()

    if action == TOOL_IMPORT_ACTION:
        return import_tool(
            cast(
                Path,
                getattr(
                    arguments,
                    TOOL_DOCUMENT_ATTRIBUTE,
                ),
            )
        )

    if action == TOOL_INSTALL_STANDARD_ACTION:
        return install_standard_tools()

    if action == TOOL_SHOW_ACTION:
        return show_tool(
            cast(
                UUID,
                getattr(
                    arguments,
                    TOOL_ID_ATTRIBUTE,
                ),
            ),
            version=cast(
                str,
                getattr(
                    arguments,
                    TOOL_VERSION_ATTRIBUTE,
                ),
            ),
        )

    if action == TOOL_HISTORY_ACTION:
        return list_tool_history(
            cast(
                UUID,
                getattr(
                    arguments,
                    TOOL_ID_ATTRIBUTE,
                ),
            ),
            version=cast(
                str | None,
                getattr(
                    arguments,
                    TOOL_HISTORY_VERSION_ATTRIBUTE,
                    None,
                ),
            ),
            limit=cast(
                int | None,
                getattr(
                    arguments,
                    TOOL_HISTORY_LIMIT_ATTRIBUTE,
                    None,
                ),
            ),
        )

    if action == TOOL_EXPORT_ACTION:
        return export_tool(
            cast(
                UUID,
                getattr(
                    arguments,
                    TOOL_ID_ATTRIBUTE,
                ),
            ),
            version=cast(
                str,
                getattr(
                    arguments,
                    TOOL_VERSION_ATTRIBUTE,
                ),
            ),
            revision=cast(
                int | None,
                getattr(
                    arguments,
                    TOOL_REVISION_ATTRIBUTE,
                    None,
                ),
            ),
        )

    if action == TOOL_VERSIONS_ACTION:
        return list_tool_versions(
            cast(
                UUID,
                getattr(
                    arguments,
                    TOOL_ID_ATTRIBUTE,
                ),
            )
        )

    if action == TOOL_IMPLEMENTATIONS_ACTION:
        return list_tool_implementations(
            cast(
                UUID,
                getattr(
                    arguments,
                    TOOL_ID_ATTRIBUTE,
                ),
            ),
            version=cast(
                str,
                getattr(
                    arguments,
                    TOOL_VERSION_ATTRIBUTE,
                ),
            ),
        )

    if action == TOOL_IMPLEMENTATION_SHOW_ACTION:
        return show_tool_implementation(
            cast(
                UUID,
                getattr(
                    arguments,
                    TOOL_IMPLEMENTATION_ID_ATTRIBUTE,
                ),
            )
        )

    if action == TOOL_POLICY_ACTION:
        return tool_policy(
            cast(UUID, getattr(arguments, TOOL_IMPLEMENTATION_ID_ATTRIBUTE)),
            data_labels=cast(
                "tuple[Sensitivity, ...] | None", getattr(arguments, TOOL_DATA_LABELS_ATTRIBUTE)
            ),
            clear=cast(bool, getattr(arguments, TOOL_CLEAR_DATA_LABELS_ATTRIBUTE)),
        )

    if action == TOOL_REFUSE_ACTION:
        return refuse_tool_side_effects(
            cast("tuple[SideEffect, ...] | None", getattr(arguments, TOOL_SIDE_EFFECTS_ATTRIBUTE))
        )

    if action == TOOL_ALLOW_ACTION:
        return allow_tool_side_effects(
            cast("tuple[SideEffect, ...]", getattr(arguments, TOOL_SIDE_EFFECTS_ATTRIBUTE))
        )

    if action == TOOL_TEST_CASES_ACTION:
        return list_tool_test_cases(
            cast(
                UUID,
                getattr(
                    arguments,
                    TOOL_ID_ATTRIBUTE,
                ),
            )
        )

    if action == TOOL_TEST_CASE_SHOW_ACTION:
        return show_tool_test_case(
            cast(
                UUID,
                getattr(
                    arguments,
                    TOOL_TEST_CASE_ID_ATTRIBUTE,
                ),
            )
        )

    if action == TOOL_USAGE_ACTION:
        return tool_usage(
            cast(
                UUID,
                getattr(
                    arguments,
                    TOOL_ID_ATTRIBUTE,
                ),
            )
        )

    if action == TOOL_FROM_MCP_ACTION:
        timeout = cast(int | None, getattr(arguments, TOOL_MCP_TIMEOUT_ATTRIBUTE, None))

        return tool_from_mcp(
            tool=cast(str, getattr(arguments, TOOL_MCP_TOOL_ATTRIBUTE)),
            url=cast(str | None, getattr(arguments, TOOL_MCP_URL_ATTRIBUTE, None)),
            command=tuple(cast(list[str], getattr(arguments, TOOL_MCP_COMMAND_ATTRIBUTE, []))),
            authorization=cast(
                str | None, getattr(arguments, TOOL_MCP_AUTHORIZATION_ATTRIBUTE, None)
            ),
            grants=tuple(cast(list[str], getattr(arguments, TOOL_MCP_GRANTS_ATTRIBUTE, []))),
            timeout_seconds=float(timeout) if timeout is not None else None,
        )

    if action == TOOL_VERIFY_ACTION:
        return verify_tool(
            cast(
                UUID,
                getattr(
                    arguments,
                    TOOL_ID_ATTRIBUTE,
                ),
            ),
            version=cast(
                str,
                getattr(
                    arguments,
                    TOOL_VERSION_ATTRIBUTE,
                ),
            ),
        )

    return None
