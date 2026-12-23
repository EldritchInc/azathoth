"""Tests that ADR 0163, the READMEs and the changelog say how tools are guarded.

Each quotes what the code does: the refusals as a tool step fails with
them, the side effects and labels as an implementation declares them, and
the standard tools' declarations as their documents make them.
"""

import json
import re
from pathlib import Path
from uuid import UUID

from azathoth.sensitivity import Sensitivity
from azathoth.tools import (
    SIDE_EFFECTS,
    UNDECLARED_DATA_LABELS,
    ToolDocument,
    ToolImplementation,
    tool_data_refusal,
    tool_side_effect_refusal,
)

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0163-declare-what-a-tool-does-and-what-it-may-be-given.md"

ADR_URL = (
    "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/"
    "0163-declare-what-a-tool-does-and-what-it-may-be-given.md"
)

CLI = ROOT / "src" / "azathoth" / "cli" / "README.md"

TOOLS = ROOT / "src" / "azathoth" / "tools" / "README.md"

SENSITIVITY = ROOT / "src" / "azathoth" / "sensitivity" / "README.md"

STANDARD = ROOT / "src" / "azathoth" / "standard" / "tools"

CHANGELOG = ROOT / "CHANGELOG.md"

IMPLEMENTATION_ID = UUID("c1630000-0000-4000-8000-000000000001")


def flat(
    path: Path,
) -> str:
    """Return a document with its lines joined, as prose reads across them."""

    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def placeheld(
    message: str,
) -> str:
    """Return a refusal with its step, tool and implementation as the docs write them."""

    return "Step <STEP_ID> " + message.replace("echo", "<TOOL>").replace(
        str(IMPLEMENTATION_ID), "<IMPLEMENTATION_ID>"
    )


def implementation(
    **declared: object,
) -> ToolImplementation:
    """Return a process implementation of a tool named echo, declaring what it is given."""

    return ToolImplementation.model_validate(
        {
            "id": str(IMPLEMENTATION_ID),
            "tool_id": "c1630000-0000-4000-8000-000000000002",
            "tool_version": "1.0.0",
            "runtime": "process",
            "command": ["python"],
            "source": "def run(inputs):\n    return inputs\n",
            **declared,
        }
    )


def side_effect_refusal() -> str:
    """Return the refusal a step whose tool declares it may send fails with, refusing send."""

    refused = tool_side_effect_refusal(
        tool="echo",
        implementation=implementation(side_effects=["send"]),
        refused=frozenset({"send"}),
    )

    assert refused is not None

    return placeheld(f"ran nothing. {refused}")


def data_refusal() -> str:
    """Return the refusal a step whose undeclared tool fails with, given restricted data."""

    return placeheld(
        "sent nothing. "
        + tool_data_refusal(
            tool="echo",
            implementation_id=IMPLEMENTATION_ID,
            labels=UNDECLARED_DATA_LABELS,
            labels_from="undeclared",
            label=Sensitivity.RESTRICTED,
        )
    )


def test_the_decision_is_accepted_indexed_and_amends_0123() -> None:
    assert "\n- Status: Accepted\n" in ADR.read_text(encoding="utf-8")
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")

    status = next(
        line
        for line in (ADRS / "0123-sensitivity-labels.md").read_text(encoding="utf-8").splitlines()
        if line.startswith("- Status:")
    )

    assert status == "- Status: Accepted; amended by ADR 0163"
    assert "This amends ADR 0123" in flat(ADR)


def test_the_decision_quotes_both_refusals_as_a_step_fails_with_them() -> None:
    decision = ADR.read_text(encoding="utf-8")

    assert f"  {side_effect_refusal()}\n" in decision
    assert f"  {data_refusal()}\n" in decision


def test_the_command_line_quotes_both_refusals_as_a_step_fails_with_them() -> None:
    readme = CLI.read_text(encoding="utf-8")

    assert f"```text\n{side_effect_refusal()}\n```" in readme
    assert f"```text\n{data_refusal()}\n```" in readme
    assert "Tools are not judged by labels" not in readme


def test_the_command_lines_declarations_are_ones_azathoth_reads() -> None:
    (declared,) = [
        block
        for block in re.findall(r"```json\n(.*?)```", CLI.read_text(encoding="utf-8"), re.DOTALL)
        if '"side_effects"' in block
    ]

    read = implementation(**json.loads(declared))

    assert read.side_effects == ("read", "send")
    assert read.data_labels == (Sensitivity.PUBLIC, Sensitivity.INTERNAL)


def test_the_tools_readme_names_every_side_effect_and_what_undeclared_means() -> None:
    readme = TOOLS.read_text(encoding="utf-8")

    for effect in SIDE_EFFECTS:
        assert f"\n    {effect} " in readme, effect

    assert "side_effects undeclared   →   SIDE_EFFECTS, all five" in readme
    assert "data_labels undeclared    →   UNDECLARED_DATA_LABELS, public and internal" in readme
    assert UNDECLARED_DATA_LABELS == (Sensitivity.PUBLIC, Sensitivity.INTERNAL)
    assert len(SIDE_EFFECTS) == 5


def test_the_standard_tools_declare_what_the_docs_say() -> None:
    declared: dict[str, set[tuple[str, ...]]] = {}

    for path in STANDARD.glob("*.json"):
        document = ToolDocument.model_validate_json(path.read_text(encoding="utf-8"))

        for each in document.implementations:
            assert each.data_labels == tuple(Sensitivity), path.name
            assert each.side_effects is not None, path.name

            declared.setdefault(document.definition.name, set()).add(each.side_effects)

    assert declared.pop("split_s3_object") == {("read", "write")}
    assert declared.pop("read_s3_object") == {("read",)}
    assert declared.pop("wiki_submit") == {("write",)}
    assert declared.pop("wiki_receipt") == declared.pop("wiki_read") == {("read",)}
    assert declared.pop("wiki_page") == declared.pop("wiki_recall") == {("read",)}
    assert declared.pop("context_get") == {("read",)}
    assert declared.pop("context_set") == {("write",)}
    assert {name: effects for name, effects in declared.items() if effects != {()}} == {}

    for name in ("run_workflow", "loop_workflow", "map_workflow"):
        assert name in declared

    tools = flat(TOOLS)

    assert "`split_s3_object` may read and write, `read_s3_object` may read" in tools


def test_the_sensitivity_readme_guards_tool_steps() -> None:
    readme = flat(SENSITIVITY)

    assert "| A tool step | `ToolStrategy` gives a tool nothing" in readme
    assert "Tools are not guarded" not in readme


def test_the_changelog_says_what_tools_declare_and_what_now_fails() -> None:
    entry = CHANGELOG.read_text(encoding="utf-8").split("\n## Unreleased\n", 1)[1]
    entry = re.sub(r"\s+", " ", entry.split("\n## ", 1)[0])

    assert "### What Tools Do and May Be Given" in entry
    assert f"[ADR 0163]({ADR_URL})" in entry
    assert "`azathoth tool refuse --side-effects send,spend`" in entry
    assert (
        "Refusing any side effect refuses every tool that declares none, since it may do anything."
    ) in entry
    assert data_refusal().split(" If it may,", 1)[0] in entry
