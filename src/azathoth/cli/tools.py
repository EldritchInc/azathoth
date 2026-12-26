"""Durable tool inspection commands for the Azathoth CLI.

Every command but `tool verify` reads or writes through the service API,
so given `--remote` it does so on that remote, and prints what it prints
here (ADR 0140).
"""

import json
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID

from azathoth import api
from azathoth.api.errors import ConflictError
from azathoth.api.models import StandardTool
from azathoth.api.standard_tools import install_standard_tools as api_install_standard_tools
from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.persistence import repositories
from azathoth.cli.remote_choice import chosen_remote
from azathoth.cli.service import (
    author_note,
    history_line,
    identical_note,
    import_note,
    service_instance,
)
from azathoth.sensitivity import Sensitivity
from azathoth.tools import SideEffect


def list_tools() -> int:
    """List all durable tool definition versions, through the service API (ADR 0120)."""

    configuration = CliRuntimeConfiguration.from_environment()

    for tool in service_instance(configuration).tools.list():
        print(f"{tool.id}  {tool.version}  {tool.name}")

    return 0


def show_tool(
    tool_id: UUID,
    *,
    version: str,
) -> int:
    """Show one exact durable tool definition version, through `tools.definition` (ADR 0140)."""

    configuration = CliRuntimeConfiguration.from_environment()

    try:
        definition = service_instance(configuration).tools.definition(tool_id, version)
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    _print_tool_definition(definition)

    return 0


def list_tool_versions(
    tool_id: UUID,
) -> int:
    """List durable definition versions for one tool identity, through the service API.

    The versions are `tools.versions` (ADR 0133), printed one a line as
    they always have been.
    """

    configuration = CliRuntimeConfiguration.from_environment()

    try:
        versions = service_instance(configuration).tools.versions(tool_id)
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    for version in versions:
        print(version.version)

    return 0


def list_tool_implementations(
    tool_id: UUID,
    *,
    version: str,
) -> int:
    """List implementations for one exact durable tool definition, through the API (ADR 0140)."""

    configuration = CliRuntimeConfiguration.from_environment()

    try:
        implementations = service_instance(configuration).tools.implementations(tool_id, version)
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    for implementation in implementations:
        print(
            f"{implementation.implementation_id}  {implementation.version}  "
            f"{implementation.runtime}"
        )

    return 0


def show_tool_implementation(
    implementation_id: UUID,
) -> int:
    """Show one durable tool implementation, through `tools.implementation` (ADR 0140)."""

    configuration = CliRuntimeConfiguration.from_environment()

    try:
        implementation = service_instance(configuration).tools.implementation(implementation_id)
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    _print_tool_implementation(
        implementation,
    )

    return 0


def tool_policy(
    implementation_id: UUID,
    *,
    data_labels: tuple[Sensitivity, ...] | None = None,
    clear: bool = False,
) -> int:
    """Show, or declare, the labels one implementation may be given here (ADR 0163).

    Labels given replace any declared before, and outrank those the
    implementation declares itself; clearing returns it to its own. Given
    neither, what stands is shown and nothing is written. It asks
    `tools.declare_data_labels`, here or on a remote, which records who
    declared them and when.
    """

    configuration = CliRuntimeConfiguration.from_environment()

    try:
        instance = service_instance(configuration)

        if data_labels is None and not clear:
            _print_data_label_policy(instance.tools.implementation(implementation_id))

            return 0

        detail = instance.tools.declare_data_labels(
            implementation_id, None if clear else data_labels
        )
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    if clear:
        print(f"Cleared the data labels declared for tool implementation {implementation_id}.")
    else:
        print(f"Declared the data labels of tool implementation {implementation_id}.")

    _print_data_label_policy(detail)

    return 0


def refuse_tool_side_effects(
    side_effects: tuple[SideEffect, ...] | None = None,
) -> int:
    """Show, or add to, what this instance refuses tools do (ADR 0163).

    Given side effects, no tool that may do one of them runs here, and a
    tool that declares nothing may do anything; given none, what is refused
    is shown and nothing is written. It asks `tools.refuse_side_effects`,
    here or on a remote, which records who refused them and when.
    """

    configuration = CliRuntimeConfiguration.from_environment()

    try:
        instance = service_instance(configuration)

        if side_effects is None:
            _print_refusals(instance.tools.refused_side_effects())

            return 0

        refusals = instance.tools.refuse_side_effects(side_effects)
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    print(f"Refused tools that may {_listed(side_effects, 'or')}.")
    _print_refusals(refusals)

    return 0


def allow_tool_side_effects(
    side_effects: tuple[SideEffect, ...],
) -> int:
    """Allow tools that do what this instance refused to run again (ADR 0163)."""

    configuration = CliRuntimeConfiguration.from_environment()

    try:
        refusals = service_instance(configuration).tools.allow_side_effects(side_effects)
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    print(f"Allowed tools that may {_listed(side_effects, 'or')}.")
    _print_refusals(refusals)

    return 0


def _print_refusals(
    refusals: Sequence[api.ToolSideEffectRefusal],
) -> None:
    """Render what this instance refuses tools do, and who refused each, and when."""

    names = ", ".join(refusal.side_effect for refusal in refusals) or "none"

    print(f"Refused Side Effects: {names}")

    for refusal in refusals:
        author = refusal.refused_by

        print(
            f"  {refusal.side_effect}: by {'unknown' if author is None else author.name}, "
            f"{refusal.refused_at.isoformat()}"
        )


def _print_data_label_policy(
    implementation: api.ToolImplementationDetail,
) -> None:
    """Render the labels one implementation may be given, and who declared them, if anyone here."""

    print(f"Data Labels: {_data_labels(implementation)}")

    if implementation.data_labels_from == "policy":
        author = implementation.data_labels_declared_by
        declared_at = implementation.data_labels_declared_at

        print(f"Declared By: {'unknown' if author is None else author.name}")

        if declared_at is not None:
            print(f"Declared At: {declared_at.isoformat()}")


def list_tool_test_cases(
    tool_id: UUID,
) -> int:
    """List durable verification cases for one tool identity, through the API (ADR 0140)."""

    configuration = CliRuntimeConfiguration.from_environment()

    try:
        test_cases = service_instance(configuration).tools.test_cases(tool_id)
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    for test_case in test_cases:
        print(f"{test_case.test_case_id}  {test_case.name}")

    return 0


def show_tool_test_case(
    test_case_id: UUID,
) -> int:
    """Show one durable tool verification case, through `tools.test_case` (ADR 0140)."""

    configuration = CliRuntimeConfiguration.from_environment()

    try:
        test_case = service_instance(configuration).tools.test_case(test_case_id)
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    _print_tool_test_case(
        test_case,
    )

    return 0


def _print_tool_definition(
    definition: api.ToolDefinitionDetail,
) -> None:
    """Render one exact durable tool capability contract."""

    print(f"ID: {definition.id}")
    print(f"Name: {definition.name}")
    print(f"Version: {definition.version}")
    print(f"Description: {definition.description}")

    print("Input Schema:")
    print(
        json.dumps(
            definition.input_schema,
            ensure_ascii=False,
            indent=2,
        )
    )

    print("Output Schema:")
    print(
        json.dumps(
            definition.output_schema,
            ensure_ascii=False,
            indent=2,
        )
    )


def _side_effects(
    implementation: api.ToolImplementationDetail,
) -> str:
    """Return what an implementation may do, as `tool implementation-show` says it (ADR 0163)."""

    if not implementation.side_effects_declared:
        return f"undeclared, so any of {_listed(implementation.side_effects, 'and')}"

    return ", ".join(implementation.side_effects) or "none"


def _data_labels(
    implementation: api.ToolImplementationDetail,
) -> str:
    """Return the labels an implementation may be given, as `tool implementation-show` says it."""

    labels = [label.value for label in implementation.data_labels]

    if implementation.data_labels_from == "undeclared":
        return f"undeclared, so {_listed(labels, 'and')}"

    if implementation.data_labels_from == "policy":
        return f"{', '.join(labels)}, as declared here"

    return ", ".join(labels)


def _listed(
    names: Sequence[str],
    conjunction: str,
) -> str:
    """Return names as English: "a, b and c"."""

    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} {conjunction} {names[-1]}"


def _print_tool_implementation(
    implementation: api.ToolImplementationDetail,
) -> None:
    """Render one durable executable tool implementation."""

    print(f"ID: {implementation.implementation_id}")
    print(f"Tool ID: {implementation.tool_id}")
    print(f"Tool Version: {implementation.tool_version}")
    print(f"Implementation Version: {implementation.version}")
    print(f"Runtime: {implementation.runtime}")

    if implementation.entrypoint is not None:
        print(f"Entrypoint: {implementation.entrypoint}")

    if implementation.argv is not None:
        print(f"Command: {shlex.join(implementation.argv)}")

    if implementation.timeout_seconds is not None:
        print(f"Timeout: {implementation.timeout_seconds:g} seconds")

    if implementation.environment:
        print(f"Environment: {', '.join(implementation.environment)}")

    binding = implementation.mcp

    if binding is not None:
        print(f"MCP Server: {binding.server}")
        print(f"MCP Tool: {binding.tool}")
        print(f"Schema Digest: {binding.schema_digest}")

        if binding.authorization is not None:
            print(f"Authorization: {binding.authorization}")

    print(f"Side Effects: {_side_effects(implementation)}")
    print(f"Data Labels: {_data_labels(implementation)}")

    if implementation.replayable:
        print("Replayable: yes, a step may replay its recorded outputs")

    if implementation.source is not None:
        print("Source:")
        print(implementation.source)


def _print_tool_test_case(
    test_case: api.ToolTestCaseDetail,
) -> None:
    """Render one durable tool verification case."""

    print(f"ID: {test_case.test_case_id}")
    print(f"Tool ID: {test_case.tool_id}")
    print(f"Name: {test_case.name}")
    print(f"Description: {test_case.description}")

    print("Inputs:")
    print(
        json.dumps(
            test_case.inputs,
            ensure_ascii=False,
            indent=2,
        )
    )

    print("Expected Output:")
    print(
        json.dumps(
            test_case.expected_output,
            ensure_ascii=False,
            indent=2,
        )
    )


def list_tool_history(
    tool_id: UUID,
    *,
    version: str | None = None,
    limit: int | None = None,
) -> int:
    """List the imported revisions of one tool, newest first.

    Each line contains the tool version, revision number, import time, the
    first twelve characters of the content digest, and the document's
    implementation and test case counts. A revision with the same content as
    an earlier revision of its version names the earliest such revision.
    Only durable state is read, through the service API (ADR 0120).
    """

    configuration = CliRuntimeConfiguration.from_environment()

    try:
        history = service_instance(configuration).tools.history(
            tool_id,
            version=version,
            limit=limit,
        )
    except api.NotFoundError as exc:
        print(
            str(exc),
            file=sys.stderr,
        )

        return 1

    for entry in history:
        print(
            f"{entry.version}  {history_line(entry)}  "
            f"{entry.implementation_count} implementations  "
            f"{entry.test_case_count} test cases{identical_note(entry)}{author_note(entry)}"
        )

    return 0


def export_tool(
    tool_id: UUID,
    *,
    version: str,
    revision: int | None = None,
) -> int:
    """Print one imported tool revision as an importable JSON document.

    The latest revision of the exact version is exported unless another is
    named. Importing the latest revision's export again appends nothing;
    importing an earlier one's reverts to it (ADR 0122). Only durable state
    is read, through `tools.export` (ADR 0133).
    """

    configuration = CliRuntimeConfiguration.from_environment()

    try:
        exported = service_instance(configuration).tools.export(tool_id, version, revision=revision)
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    sys.stdout.write(exported.text)

    return 0


def import_tool(
    document_path: Path,
) -> int:
    """Import one portable durable tool document.

    Importing never replaces history: each import appends the next revision
    of the document's exact tool version and makes its artifacts current.
    Re-importing earlier content is reported as identical to the earliest
    revision with the same content. A document whose artifact IDs belong to
    another tool, whose implementation IDs belong to another version, or
    whose implementations use a runtime Azathoth cannot execute, is rejected
    before anything is saved.
    """

    try:
        encoded = document_path.read_text(
            encoding="utf-8",
        )
    except OSError as exc:
        print(
            f"Unable to read tool document {document_path}: {exc}",
            file=sys.stderr,
        )

        return 1

    configuration = CliRuntimeConfiguration.from_environment()

    try:
        imported = service_instance(configuration).tools.import_document(encoded)
    except (api.InvalidDocumentError, api.InvalidAuthorError) as exc:
        print(
            str(exc),
            file=sys.stderr,
        )

        return 1

    tool = imported.tool

    if not imported.created:
        print(f"Tool {tool.id}@{tool.version} is unchanged at revision {tool.revision.number}.")

        return 0

    print(
        f"Imported tool {tool.id}@{tool.version} revision {tool.revision.number}"
        f"{import_note(tool)}."
    )

    return 0


def install_standard_tools() -> int:
    """Install the standard tool library that ships with Azathoth (ADR 0095).

    Each standard document is compared with the latest revision of its exact
    tool version. A version that is not there is imported as its first
    revision. A version whose latest revision has the same content digest is
    left alone, and nothing is written. A version whose latest revision
    differs, for example an operator's modified copy, gets the standard
    document as its next revision, which becomes current. Running the command
    again is always safe.

    The documents are installed in their fixed order. The first one that
    cannot be saved, because one of its artifact IDs belongs to another tool
    or version, stops the installation and is reported.

    Given `--remote`, the remote installs them through `tools.install_standard`
    and each is printed once it answers, so one that stops the installation
    is reported without the tools installed before it (ADR 0140).
    """

    configuration = CliRuntimeConfiguration.from_environment()

    if chosen_remote() is not None:
        try:
            installed = service_instance(configuration).tools.install_standard()
        except api.ApiError as exc:
            print(str(exc), file=sys.stderr)

            return 1

        for tool in installed:
            print_standard_tool(tool)

        return 0

    try:
        api_install_standard_tools(repositories(configuration).tools, each=print_standard_tool)
    except ConflictError as exc:
        print(
            str(exc),
            file=sys.stderr,
        )

        return 1

    return 0


def print_standard_tool(
    tool: StandardTool,
) -> None:
    """Print what installing one standard tool did, as `tool install-standard` reports it."""

    name = f"{tool.name}@{tool.version}"

    if not tool.installed:
        print(f"Tool {name} is already installed (revision {tool.revision}).")

        return

    note = f" (identical to revision {tool.identical_to})" if tool.identical_to is not None else ""

    print(f"Installed tool {name} revision {tool.revision}{note}.")


__all__ = [
    "export_tool",
    "import_tool",
    "install_standard_tools",
    "list_tool_history",
    "list_tool_implementations",
    "list_tool_test_cases",
    "list_tool_versions",
    "list_tools",
    "print_standard_tool",
    "show_tool",
    "show_tool_implementation",
    "tool_policy",
    "refuse_tool_side_effects",
    "allow_tool_side_effects",
    "show_tool_test_case",
]
