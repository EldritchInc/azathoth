"""Every prompt-kind check goes through `PROMPT_SPECIFICATIONS`.

The 1.0 promotion bug came from checks that named only `PromptStrategySpec`.
This test keeps the source from listing the prompt kinds by hand, in an
`isinstance` tuple or in a union annotation, so a new prompt kind only has to
be added in `azathoth/prompting/specifications.py`.

Checking a single prompt class stays allowed: that is how code tells the
kinds apart. So does checking `TEMPLATED_SPECIFICATIONS`, the kinds rendered
from a template, also defined there.
"""

import ast
from pathlib import Path

PROJECT_ROOT = Path(__file__).parents[1]

SOURCE_ROOT = PROJECT_ROOT / "src" / "azathoth"

DEFINITION = SOURCE_ROOT / "prompting" / "specifications.py"

PROMPT_KINDS = frozenset(
    {
        "PromptStrategySpec",
        "ContextPromptStrategySpec",
        "ContextDecisionStrategySpec",
    }
)


def _name(node: ast.expr) -> str | None:
    """Return the name a node refers to, as `Name` or `module.Name`."""

    if isinstance(node, ast.Name):
        return node.id

    if isinstance(node, ast.Attribute):
        return node.attr

    return None


def _union_members(node: ast.expr) -> list[ast.expr]:
    """Flatten an `A | B | C` chain into its members."""

    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return [*_union_members(node.left), *_union_members(node.right)]

    return [node]


def _names(nodes: list[ast.expr]) -> set[str]:
    """Return the names a list of nodes refers to."""

    return {name for name in map(_name, nodes) if name is not None}


def _is_hand_written_isinstance(node: ast.Call) -> bool:
    """Return whether a call is `isinstance(x, (... a prompt kind ...))`."""

    if _name(node.func) != "isinstance" or len(node.args) != 2:
        return False

    classes = node.args[1]

    return isinstance(classes, ast.Tuple) and bool(_names(classes.elts) & PROMPT_KINDS)


def _is_hand_written_union(node: ast.expr) -> bool:
    """Return whether a node spells out a union of two or more prompt kinds."""

    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return len(_names(_union_members(node)) & PROMPT_KINDS) >= 2

    if isinstance(node, ast.Subscript) and _name(node.value) == "Union":
        members = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]

        return len(_names(members) & PROMPT_KINDS) >= 2

    return False


def hand_written_prompt_checks(source: str) -> list[int]:
    """Return the lines that list the prompt kinds by hand."""

    lines: set[int] = set()

    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.expr):
            continue

        is_isinstance = isinstance(node, ast.Call) and _is_hand_written_isinstance(node)

        if is_isinstance or _is_hand_written_union(node):
            lines.add(node.lineno)

    return sorted(lines)


def test_source_has_no_hand_written_prompt_kind_checks() -> None:
    found = [
        f"{path.relative_to(PROJECT_ROOT).as_posix()}:{line}"
        for path in sorted(SOURCE_ROOT.rglob("*.py"))
        if path != DEFINITION
        for line in hand_written_prompt_checks(path.read_text(encoding="utf-8"))
    ]

    assert found == [], (
        "List the prompt kinds through azathoth.prompting: "
        "isinstance(x, PROMPT_SPECIFICATIONS) for checks, "
        "PromptSpecification for annotations. Found: " + ", ".join(found)
    )


def _assigned(
    source: str,
    name: str,
) -> ast.expr:
    """Return the value assigned to a name at the top of a module."""

    for node in ast.parse(source).body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == name
            and node.value is not None
        ):
            return node.value

    raise AssertionError(f"{name} is not assigned in {DEFINITION.name}.")


def test_definition_lists_every_prompt_kind() -> None:
    source = DEFINITION.read_text(encoding="utf-8")
    listed = _assigned(source, "PROMPT_SPECIFICATIONS")

    assert isinstance(listed, ast.Tuple)
    assert _names(listed.elts) == PROMPT_KINDS
    assert _names(_union_members(_assigned(source, "PromptSpecification"))) == PROMPT_KINDS


def test_flags_a_hand_written_isinstance_tuple() -> None:
    source = "isinstance(spec, (PromptStrategySpec, ContextPromptStrategySpec))\n"

    assert hand_written_prompt_checks(source) == [1]


def test_flags_a_tuple_naming_only_one_prompt_kind() -> None:
    source = "isinstance(spec, (PromptStrategySpec, ToolStepSpecification))\n"

    assert hand_written_prompt_checks(source) == [1]


def test_flags_a_module_qualified_prompt_kind() -> None:
    source = (
        "isinstance(spec, (prompting.PromptStrategySpec, prompting.ContextPromptStrategySpec))\n"
    )

    assert hand_written_prompt_checks(source) == [1]


def test_allows_a_check_against_one_prompt_kind() -> None:
    source = "isinstance(spec, PromptStrategySpec)\nisinstance(spec, ContextPromptStrategySpec)\n"

    assert hand_written_prompt_checks(source) == []


def test_allows_the_shared_definition() -> None:
    source = "isinstance(spec, PROMPT_SPECIFICATIONS)\n"

    assert hand_written_prompt_checks(source) == []


def test_flags_a_union_annotation_of_both_prompt_kinds() -> None:
    source = (
        "def f(\n"
        "    spec: PromptStrategySpec | ContextPromptStrategySpec,\n"
        "    step: PromptStrategySpec | ContextPromptStrategySpec | ToolStepSpecification,\n"
        ") -> None: ...\n"
    )

    assert hand_written_prompt_checks(source) == [2, 3]


def test_flags_a_union_naming_the_decision_kind_with_another() -> None:
    source = "spec: ContextPromptStrategySpec | ContextDecisionStrategySpec\n"

    assert hand_written_prompt_checks(source) == [1]


def test_allows_the_templated_kinds_by_their_shared_name() -> None:
    source = "isinstance(spec, TEMPLATED_SPECIFICATIONS)\n"

    assert hand_written_prompt_checks(source) == []


def test_flags_a_typing_union_of_both_prompt_kinds() -> None:
    source = "spec: Union[PromptStrategySpec, ContextPromptStrategySpec]\n"

    assert hand_written_prompt_checks(source) == [1]


def test_allows_a_union_with_one_prompt_kind() -> None:
    source = "spec: PromptStrategySpec | ToolStepSpecification\n"

    assert hand_written_prompt_checks(source) == []
