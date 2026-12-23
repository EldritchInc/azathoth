"""Tests for upgrading a database's standard composition tools to their current revisions.

The grants arrived with ADR 0099, and grew for tracing (ADR 0100) and for
Bedrock (ADR 0103). With lineage (ADR 0104) the engine bounds depth, so the
tools stopped counting it and lost the `AZATHOTH_WORKFLOW_DEPTH` grant.

Every earlier revision is reconstructed from the Bedrock-era documents, as
they shipped, checked into `tests/fixtures/standard`, and each reconstruction
is pinned by its content digest. With resume (ADR 0105) the tools give each
child an idempotency key; the lineage-era documents they replace are checked
in beside them. Azathoth 1.7.1 grants each child every provider's variables,
so a child workflow reaches every provider its parent does; the documents
Azathoth 1.7.0 shipped are checked in beside them too. Azathoth 1.8 gives
`run_workflow`, `loop_workflow` and `map_workflow` a workflow implementation
beside their process one, which runs their children in process (ADR 0159);
the documents Azathoth 1.7.2 shipped are checked in beside them. Azathoth 1.8
also has every standard tool declare what it does and the data it may be
given (ADR 0163); the documents of the other standard tools as Azathoth
1.7.2 shipped them are checked in too. Azathoth 1.7.6 grants each child
`AZATHOTH_MODEL_TIMEOUT_SECONDS` as well, so a child gives a model call as
long as its parent does, and ships `run_workflow` 1.1.0, which takes
`child_timeout_seconds`, beside 1.0.0. The documents 1.7.6 shipped are
checked in, and 1.8's revisions build on them.
"""

import re
from pathlib import Path

import pytest

from azathoth.cli import import_tool, install_standard_tools
from azathoth.revisions import content_digest
from azathoth.standard import standard_tool_documents
from azathoth.tools import (
    POSIX_BASE_ENVIRONMENT,
    WINDOWS_BASE_ENVIRONMENT,
    WORKFLOW_TOOL_RUNTIME,
    SQLiteToolRepository,
    ToolDocument,
    ToolImplementation,
    decode_tool_document,
    encode_tool_document,
)
from tests.cli.test_tool_import import configure_database
from tests.standard.harness import process_implementation

PROJECT_ROOT = Path(__file__).parents[2]

BEDROCK_ERA_DOCUMENTS = (
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / "run-workflow-1.0.3.json",
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / "loop-workflow-1.1.3.json",
)

RESUME_ERA_GRANTS = (
    "AZATHOTH_DATABASE",
    "OPENROUTER_API_KEY",
    "AZATHOTH_OTEL",
    "OTEL_*",
    "AZATHOTH_BEDROCK",
    "AZATHOTH_BEDROCK_PRICING",
    "AWS_*",
)
"""The grants from lineage (ADR 0104) through Azathoth 1.7.0."""

PROVIDER_GRANTS = (
    "AI_GATEWAY_API_KEY",
    "AZATHOTH_LOCAL_*",
    "AZATHOTH_OLLAMA",
    "OLLAMA_HOST",
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "MISTRAL_API_KEY",
    "XAI_API_KEY",
    "NANOGPT_API_KEY",
    "AZATHOTH_MODEL_PRICES",
)
"""The grants Azathoth 1.7.1 adds, for the providers 1.7 reaches and its prices document."""

TIMEOUT_GRANTS = ("AZATHOTH_MODEL_TIMEOUT_SECONDS",)
"""The grant Azathoth 1.7.6 adds, so a child gives a model call as long as its parent does."""

CHILD_GRANTS = RESUME_ERA_GRANTS + PROVIDER_GRANTS + TIMEOUT_GRANTS
"""The grants the composition tools have now."""

PRE_GRANT_VERSIONS = {"run_workflow": "1.0.0", "loop_workflow": "1.1.0"}
"""The tool version of each composition tool 1.0 shipped, which the upgrades below revise."""

#
# Implementation digests of the standard tools as the development builds of
# 1.1 shipped them, before ADR 0099. The 1.0 release shipped no standard
# library; tests/test_upgrade_from_1_0.py upgrades a database from it. The
# reconstructed documents below must match them exactly.
#
PRE_GRANT_IMPLEMENTATION_DIGESTS = {
    "run_workflow": "7c82bce9a41bbeade40a1cf273da55fe892f045513334c9b89fbf9dac472acf8",
    "loop_workflow": "b49e81e8ba46abe65010fef664faba9c2ff45059e37450081912828d11906678",
}

TRACING_ERA_VERSIONS = {"run_workflow": "1.0.2", "loop_workflow": "1.1.2"}

TRACING_ERA_GRANTS = (
    "AZATHOTH_DATABASE",
    "OPENROUTER_API_KEY",
    "AZATHOTH_WORKFLOW_DEPTH",
    "AZATHOTH_OTEL",
    "OTEL_*",
)

#
# Implementation digests of the standard tools as they shipped with tracing
# (ADR 0100), before Bedrock. The reconstructed documents must match them.
#
TRACING_ERA_IMPLEMENTATION_DIGESTS = {
    "run_workflow": "1a736358877583da30b6c010982dd16de150262ab37d3f8198a72f074723a6e3",
    "loop_workflow": "019aec70d48c0da29d46587d3ab7bf8da60dbab3cd57d5b278332165c9a70ea8",
}

BEDROCK_ERA_VERSIONS = {"run_workflow": "1.0.3", "loop_workflow": "1.1.3"}

BEDROCK_ERA_GRANTS = (
    "AZATHOTH_DATABASE",
    "OPENROUTER_API_KEY",
    "AZATHOTH_WORKFLOW_DEPTH",
    "AZATHOTH_OTEL",
    "OTEL_*",
    "AZATHOTH_BEDROCK",
    "AZATHOTH_BEDROCK_PRICING",
    "AWS_*",
)

#
# Implementation digests of the standard tools as they shipped with Bedrock
# (ADR 0103), before lineage. The checked-in documents must match them.
#
BEDROCK_ERA_IMPLEMENTATION_DIGESTS = {
    "run_workflow": "7b1d95ac42877fcdb5ab7ea206dad2d799f784424034700608bb24fe4119ce99",
    "loop_workflow": "430c1e814ecee9d078f8430f1a1316aa1c7adbcb6345c66e91dca715a2a1e9a7",
}

LINEAGE_ERA_DOCUMENTS = (
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / "run-workflow-1.0.4.json",
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / "loop-workflow-1.1.4.json",
)

LINEAGE_ERA_VERSIONS = {"run_workflow": "1.0.4", "loop_workflow": "1.1.4"}

RESUME_ERA_DOCUMENTS = (
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / "run-workflow-1.0.5.json",
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / "loop-workflow-1.1.5.json",
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / "map-workflow-1.0.0.json",
)

RESUME_ERA_VERSIONS = {"run_workflow": "1.0.5", "loop_workflow": "1.1.5", "map_workflow": "1.0.0"}

PROVIDER_ERA_VERSIONS = {"run_workflow": "1.0.6", "loop_workflow": "1.1.6", "map_workflow": "1.0.1"}

PROVIDER_ERA_DOCUMENTS = (
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / "run-workflow-1.0.6.json",
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / "loop-workflow-1.1.6.json",
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / "map-workflow-1.0.1.json",
)

#
# Implementation digests of the composition tools as Azathoth 1.7.1 to 1.7.5
# shipped them, with only a process implementation and before the timeout
# grant. The checked-in documents must match them.
#
PROVIDER_ERA_IMPLEMENTATION_DIGESTS = {
    "run_workflow": "7ed0852e757fec1bee54d4f02b419b91f38f8a2202a4058ec10a59311cdc6258",
    "loop_workflow": "ac7a98424940dc47a1bd7dc39380ca2bfca74163effb4fe8de3c29310b0a24ca",
    "map_workflow": "cbf528231c7e2d467453fc70821d043c01ec5be9a823f2fc23615891a0b3d45f",
}

TIMEOUT_ERA_DOCUMENTS = (
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / "run-workflow-1.0.7.json",
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / "run-workflow-1.1.0.json",
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / "loop-workflow-1.1.7.json",
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / "map-workflow-1.0.2.json",
)
"""The composition tool versions as Azathoth 1.7.6 shipped them, in installation order."""

TIMEOUT_ERA_VERSIONS = {
    ("run_workflow", "1.0.0"): "1.0.7",
    ("run_workflow", "1.1.0"): "1.1.0",
    ("loop_workflow", "1.1.0"): "1.1.7",
    ("map_workflow", "1.0.0"): "1.0.2",
}
"""The implementation version of each composition tool version Azathoth 1.7.6 shipped."""

#
# Implementation digests of the composition tools as Azathoth 1.7.6 shipped
# them, with the timeout grant and with only a process implementation. The
# checked-in documents must match them.
#
TIMEOUT_ERA_IMPLEMENTATION_DIGESTS = {
    ("run_workflow", "1.0.0"): "3f5807a35b7aaa02f23501da6255afb4b7cf20144cb9a019d9e0778ebcceb1a1",
    ("run_workflow", "1.1.0"): "1ad98a80ae4a48fecf0360f36b602469e998b57c3d68a3bd56a7160780fdd389",
    ("loop_workflow", "1.1.0"): "bed9b2b45bde4704bbc69df6ab2d3e670ace00fcdcd616bc916cc5b7da1de2ef",
    ("map_workflow", "1.0.0"): "d761022124a805e3591c70411d77d037919254d2e1508fdb2d098e44765fb70d",
}

UNDECLARED_DOCUMENTS = tuple(
    PROJECT_ROOT / "tests" / "fixtures" / "standard" / f"{name}-1.0.0.json"
    for name in (
        "json-select",
        "json-object",
        "json-merge",
        "validate-json",
        "chunk-text",
        "join-text",
        "render-template",
        "split-s3-object",
        "read-s3-object",
        "segment-pdf",
    )
)
"""The standard tools but the composition tools, as Azathoth 1.7.2 to 1.7.6 shipped them."""

#
# Implementation digests of the other standard tools as Azathoth 1.7.2
# shipped them, before they declared what they do (ADR 0163). The
# checked-in documents must match them.
#
UNDECLARED_IMPLEMENTATION_DIGESTS = {
    "json_select": "eafd8a38ea19b88d9c28de98f2835208e89d6a09f2cef7764ed24ae31a79abc8",
    "json_object": "7c0eb901bda043ce122e82f594f2661074ee08e506355bda7bfb05cdcc3e232d",
    "json_merge": "b1e4ccfc57bd9c363b014dd662d53428d27f901ce8dfe212f2a5b3e410263b5f",
    "validate_json": "753a597aea766ad9fe841576298ff7068e83904d42f2fb1294de88e0c7ed0999",
    "chunk_text": "d23fb17bd10e42285dd5731a5d6b58b5c6f9609fd91c94894c52969a97b867fa",
    "join_text": "dd632308d8cff7853e18a1a2e5194014b10bed99db52a8267a4a3c80dbd9e032",
    "render_template": "d932446f8c6fb32b9d2bcaf04335c5990bd25b580e27024cdca14be43fefe1fb",
    "split_s3_object": "96a82c487010772a26de2b7c82f8bb07a635edc9a4f7bd393a7685996d49b57a",
    "read_s3_object": "fa6b2730ee637f65dc9d2f41c7b0a3c395b7729329ef27100567b3b75af11e16",
    "segment_pdf": "b3435b5d6a6a2253f3406417d690e21c3244815159ecacf1d5ed11218deb36d8",
}

SINCE_1_7_2 = (
    "wiki_submit",
    "wiki_receipt",
    "wiki_read",
    "wiki_page",
    "wiki_recall",
    "context_get",
    "context_set",
)
"""The standard tools added after Azathoth 1.7.2, installed at their first revision.

The wiki's tools came with ADR 0165, and the mutable context's with ADR 0172.
"""

IN_PROCESS_OPERATIONS = {"run_workflow": "run", "loop_workflow": "loop", "map_workflow": "map"}
"""The operation each composition tool's workflow implementation runs (ADR 0159)."""

#
# Implementation digests of the composition tools as Azathoth 1.7.0 shipped
# them, before every provider's grants. The checked-in documents must match.
#
RESUME_ERA_IMPLEMENTATION_DIGESTS = {
    "run_workflow": "f9ba9ab169dddefbe5fec4b600ace1c150515228d2ae3f05e62bc2fc0bf0f59d",
    "loop_workflow": "855a11ecb5b0d55d8634399a5e70c176b1edfe15c6d3ab316ffc1cc9a5d18383",
    "map_workflow": "6cbf7e73b154a5fcac032c7f71627aab7050626ad49e905dc9f6c4d35908026d",
}

#
# Implementation digests of the standard tools as they shipped with lineage
# (ADR 0104), before resume. The checked-in documents must match them.
#
LINEAGE_ERA_IMPLEMENTATION_DIGESTS = {
    "run_workflow": "1eea60cfebca47cd08b428cc1af10eed2023ac854cd22adedecddc4b4673185b",
    "loop_workflow": "348ba93cb2b708d7e7b33a389a6e377702a80089d2916bcd5fef30bc6b4ab0d3",
}

UPGRADED = (
    "Installed tool run_workflow@1.0.0 revision 2.\n"
    "Installed tool run_workflow@1.1.0 revision 1.\n"
    "Installed tool loop_workflow@1.1.0 revision 2.\n"
    "Installed tool map_workflow@1.0.0 revision 1.\n"
    "Installed tool json_select@1.0.0 revision 1.\n"
    "Installed tool json_object@1.0.0 revision 1.\n"
    "Installed tool json_merge@1.0.0 revision 1.\n"
    "Installed tool validate_json@1.0.0 revision 1.\n"
    "Installed tool chunk_text@1.0.0 revision 1.\n"
    "Installed tool join_text@1.0.0 revision 1.\n"
    "Installed tool render_template@1.0.0 revision 1.\n"
    "Installed tool split_s3_object@1.0.0 revision 1.\n"
    "Installed tool read_s3_object@1.0.0 revision 1.\n"
    "Installed tool segment_pdf@1.0.0 revision 1.\n"
    "Installed tool wiki_submit@1.0.0 revision 1.\n"
    "Installed tool wiki_receipt@1.0.0 revision 1.\n"
    "Installed tool wiki_read@1.0.0 revision 1.\n"
    "Installed tool wiki_page@1.0.0 revision 1.\n"
    "Installed tool wiki_recall@1.0.0 revision 1.\n"
    "Installed tool context_get@1.0.0 revision 1.\n"
    "Installed tool context_set@1.0.0 revision 1.\n"
)


def composition_documents() -> tuple[ToolDocument, ...]:
    """Return the composition tool versions 1.0 shipped, as the library ships them now."""

    return tuple(
        document
        for document in standard_tool_documents()
        if PRE_GRANT_VERSIONS.get(document.definition.name) == document.definition.version
    )


def bedrock_era_documents() -> tuple[ToolDocument, ...]:
    """Return the composition tools as they shipped with Bedrock, in installation order."""

    return tuple(
        decode_tool_document(path.read_text(encoding="utf-8")) for path in BEDROCK_ERA_DOCUMENTS
    )


def resume_era_documents() -> tuple[ToolDocument, ...]:
    """Return the composition tools as Azathoth 1.7.0 shipped them, in installation order."""

    return tuple(
        decode_tool_document(path.read_text(encoding="utf-8")) for path in RESUME_ERA_DOCUMENTS
    )


def all_composition_documents() -> tuple[ToolDocument, ...]:
    """Return the composition tool versions 1.7.0 shipped, map included, as shipped now."""

    shipped = {**PRE_GRANT_VERSIONS, "map_workflow": "1.0.0"}

    return tuple(
        document
        for document in standard_tool_documents()
        if shipped.get(document.definition.name) == document.definition.version
    )


def timeout_composition_documents() -> tuple[ToolDocument, ...]:
    """Return every composition tool version the library ships, 1.7.6's included."""

    return tuple(
        document
        for document in standard_tool_documents()
        if (document.definition.name, document.definition.version) in TIMEOUT_ERA_VERSIONS
    )


def provider_era_documents() -> tuple[ToolDocument, ...]:
    """Return the composition tools as Azathoth 1.7.1 to 1.7.5 shipped them, in order."""

    return tuple(
        decode_tool_document(path.read_text(encoding="utf-8")) for path in PROVIDER_ERA_DOCUMENTS
    )


def timeout_era_documents() -> tuple[ToolDocument, ...]:
    """Return the composition tool versions as Azathoth 1.7.6 shipped them, in order."""

    return tuple(
        decode_tool_document(path.read_text(encoding="utf-8")) for path in TIMEOUT_ERA_DOCUMENTS
    )


def tool_key(
    document: ToolDocument,
) -> tuple[str, str]:
    """Return a document's tool name and version."""

    return document.definition.name, document.definition.version


def undeclared_documents() -> tuple[ToolDocument, ...]:
    """Return the other standard tools as Azathoth 1.7.2 shipped them, in installation order."""

    return tuple(
        decode_tool_document(path.read_text(encoding="utf-8")) for path in UNDECLARED_DOCUMENTS
    )


def undeclared(
    implementation: ToolImplementation,
    version: str,
) -> ToolImplementation:
    """Return an implementation as it was before it declared anything, at an earlier version."""

    return implementation.model_copy(
        update={"version": version, "side_effects": None, "data_labels": None}
    )


def assert_installed(
    path: Path,
    documents: tuple[ToolDocument, ...],
) -> None:
    """Assert that every implementation of these documents is current in the database."""

    repository = SQLiteToolRepository(path)

    for document in documents:
        for implementation in document.implementations:
            assert repository.get_implementation(implementation.id) == implementation


def lineage_era_documents() -> tuple[ToolDocument, ...]:
    """Return the composition tools as they shipped with lineage, in installation order."""

    return tuple(
        decode_tool_document(path.read_text(encoding="utf-8")) for path in LINEAGE_ERA_DOCUMENTS
    )


def pre_grant_document(
    document: ToolDocument,
) -> ToolDocument:
    """Return one Bedrock-era document as it was before its environment grants."""

    return document.model_copy(
        update={
            "implementations": tuple(
                implementation.model_copy(
                    update={
                        "version": PRE_GRANT_VERSIONS[document.definition.name],
                        "environment": (),
                    }
                )
                for implementation in document.implementations
            ),
        }
    )


def tracing_era_document(
    document: ToolDocument,
) -> ToolDocument:
    """Return one Bedrock-era document as it shipped with tracing, before Bedrock."""

    return document.model_copy(
        update={
            "implementations": tuple(
                implementation.model_copy(
                    update={
                        "version": TRACING_ERA_VERSIONS[document.definition.name],
                        "environment": TRACING_ERA_GRANTS,
                    }
                )
                for implementation in document.implementations
            ),
        }
    )


@pytest.fixture
def database(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> Path:
    """Return a database holding the standard tools as they were before ADR 0099."""

    path = tmp_path / "azathoth.db"

    configure_database(database=path, monkeypatch=monkeypatch)

    for document in bedrock_era_documents():
        source = tmp_path / f"{document.definition.name}.json"
        source.write_text(encode_tool_document(pre_grant_document(document)), encoding="utf-8")

        assert import_tool(source) == 0

    capsys.readouterr()

    return path


def test_the_tracing_era_documents_are_the_ones_that_shipped_with_tracing() -> None:
    for document in bedrock_era_documents():
        (implementation,) = tracing_era_document(document).implementations

        assert (
            content_digest(implementation)
            == TRACING_ERA_IMPLEMENTATION_DIGESTS[document.definition.name]
        )


def test_the_bedrock_era_documents_are_the_ones_that_shipped_with_bedrock() -> None:
    documents = bedrock_era_documents()

    assert [document.definition.name for document in documents] == [
        "run_workflow",
        "loop_workflow",
    ]

    for document in documents:
        (implementation,) = document.implementations

        assert implementation.version == BEDROCK_ERA_VERSIONS[document.definition.name]
        assert implementation.environment == BEDROCK_ERA_GRANTS
        assert (
            content_digest(implementation)
            == BEDROCK_ERA_IMPLEMENTATION_DIGESTS[document.definition.name]
        )


def test_the_current_revisions_keep_their_ids_and_drop_only_the_depth_grant() -> None:
    for current, shipped in zip(composition_documents(), bedrock_era_documents(), strict=True):
        assert current.definition == shipped.definition

        implementation = process_implementation(current)
        (previous,) = shipped.implementations

        assert implementation.id == previous.id
        assert implementation.environment == (
            tuple(grant for grant in previous.environment if grant != "AZATHOTH_WORKFLOW_DEPTH")
            + PROVIDER_GRANTS
            + TIMEOUT_GRANTS
        )
        assert implementation.source is not None
        assert "AZATHOTH_WORKFLOW_DEPTH" not in implementation.source


def test_installing_over_bedrock_era_tools_appends_the_lineage_revisions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "azathoth.db"

    configure_database(database=path, monkeypatch=monkeypatch)

    for document in bedrock_era_documents():
        source = tmp_path / f"{document.definition.name}.json"
        source.write_text(encode_tool_document(document), encoding="utf-8")

        assert import_tool(source) == 0

    capsys.readouterr()

    assert install_standard_tools() == 0
    assert capsys.readouterr().out == UPGRADED

    assert_installed(path, composition_documents())


def test_installing_over_tracing_era_tools_appends_the_bedrock_grants(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "azathoth.db"

    configure_database(database=path, monkeypatch=monkeypatch)

    for document in bedrock_era_documents():
        source = tmp_path / f"{document.definition.name}.json"
        source.write_text(encode_tool_document(tracing_era_document(document)), encoding="utf-8")

        assert import_tool(source) == 0

    capsys.readouterr()

    assert install_standard_tools() == 0
    assert capsys.readouterr().out == UPGRADED

    assert_installed(path, composition_documents())

    for document in composition_documents():
        assert process_implementation(document).environment == CHILD_GRANTS


def test_the_reconstructed_documents_are_the_ones_azathoth_1_0_shipped() -> None:
    for document in bedrock_era_documents():
        (implementation,) = pre_grant_document(document).implementations

        assert (
            content_digest(implementation)
            == PRE_GRANT_IMPLEMENTATION_DIGESTS[document.definition.name]
        )


def test_installing_over_pre_grant_tools_appends_the_granted_revisions(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert install_standard_tools() == 0

    assert capsys.readouterr().out == UPGRADED

    assert_installed(database, composition_documents())


def test_installing_again_after_the_upgrade_writes_nothing(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    install_standard_tools()
    capsys.readouterr()

    assert install_standard_tools() == 0
    assert capsys.readouterr().out == (
        "Tool run_workflow@1.0.0 is already installed (revision 2).\n"
        "Tool run_workflow@1.1.0 is already installed (revision 1).\n"
        "Tool loop_workflow@1.1.0 is already installed (revision 2).\n"
        "Tool map_workflow@1.0.0 is already installed (revision 1).\n"
        "Tool json_select@1.0.0 is already installed (revision 1).\n"
        "Tool json_object@1.0.0 is already installed (revision 1).\n"
        "Tool json_merge@1.0.0 is already installed (revision 1).\n"
        "Tool validate_json@1.0.0 is already installed (revision 1).\n"
        "Tool chunk_text@1.0.0 is already installed (revision 1).\n"
        "Tool join_text@1.0.0 is already installed (revision 1).\n"
        "Tool render_template@1.0.0 is already installed (revision 1).\n"
        "Tool split_s3_object@1.0.0 is already installed (revision 1).\n"
        "Tool read_s3_object@1.0.0 is already installed (revision 1).\n"
        "Tool segment_pdf@1.0.0 is already installed (revision 1).\n"
        "Tool wiki_submit@1.0.0 is already installed (revision 1).\n"
        "Tool wiki_receipt@1.0.0 is already installed (revision 1).\n"
        "Tool wiki_read@1.0.0 is already installed (revision 1).\n"
        "Tool wiki_page@1.0.0 is already installed (revision 1).\n"
        "Tool wiki_recall@1.0.0 is already installed (revision 1).\n"
        "Tool context_get@1.0.0 is already installed (revision 1).\n"
        "Tool context_set@1.0.0 is already installed (revision 1).\n"
    )


@pytest.mark.parametrize(
    "path",
    [
        PROJECT_ROOT / "src" / "azathoth" / "standard" / "README.md",
        PROJECT_ROOT / "src" / "azathoth" / "cli" / "README.md",
    ],
)
def test_the_documented_upgrade_output_is_the_real_one(
    path: Path,
) -> None:
    assert f"```text\n{UPGRADED}```" in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("platform", "variables"),
    [("macOS, Linux", POSIX_BASE_ENVIRONMENT), ("Windows", WINDOWS_BASE_ENVIRONMENT)],
)
def test_the_tools_readme_lists_the_real_base_environment(
    platform: str,
    variables: tuple[str, ...],
) -> None:
    text = (PROJECT_ROOT / "src" / "azathoth" / "tools" / "README.md").read_text(encoding="utf-8")

    (row,) = re.findall(rf"^\| {re.escape(platform)} \| (.*) \|$", text, re.MULTILINE)

    assert tuple(re.findall(r"`([^`]+)`", row)) == variables


def test_the_lineage_era_documents_are_the_ones_that_shipped_with_lineage() -> None:
    documents = lineage_era_documents()

    assert [document.definition.name for document in documents] == [
        "run_workflow",
        "loop_workflow",
    ]

    for document in documents:
        (implementation,) = document.implementations

        assert implementation.version == LINEAGE_ERA_VERSIONS[document.definition.name]
        assert implementation.environment == RESUME_ERA_GRANTS
        assert (
            content_digest(implementation)
            == LINEAGE_ERA_IMPLEMENTATION_DIGESTS[document.definition.name]
        )


def test_the_resume_revisions_keep_their_ids_grants_and_definitions() -> None:
    for current, shipped in zip(composition_documents(), lineage_era_documents(), strict=True):
        assert current.definition == shipped.definition

        implementation = process_implementation(current)
        (previous,) = shipped.implementations

        assert implementation.id == previous.id
        assert implementation.environment == (
            previous.environment + PROVIDER_GRANTS + TIMEOUT_GRANTS
        )
        assert implementation.timeout_seconds == previous.timeout_seconds
        assert implementation.source is not None
        assert previous.source is not None
        assert "--idempotency-key" in implementation.source
        assert "--idempotency-key" not in previous.source


def test_installing_over_lineage_era_tools_appends_the_resume_revisions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "azathoth.db"

    configure_database(database=path, monkeypatch=monkeypatch)

    for document in lineage_era_documents():
        source = tmp_path / f"{document.definition.name}.json"
        source.write_text(encode_tool_document(document), encoding="utf-8")

        assert import_tool(source) == 0

    capsys.readouterr()

    assert install_standard_tools() == 0
    assert capsys.readouterr().out == UPGRADED

    assert_installed(path, composition_documents())


def test_the_resume_era_documents_are_the_ones_azathoth_1_7_0_shipped() -> None:
    documents = resume_era_documents()

    assert [document.definition.name for document in documents] == list(RESUME_ERA_VERSIONS)

    for document in documents:
        (implementation,) = document.implementations

        assert implementation.version == RESUME_ERA_VERSIONS[document.definition.name]
        assert implementation.environment == RESUME_ERA_GRANTS
        assert (
            content_digest(implementation)
            == RESUME_ERA_IMPLEMENTATION_DIGESTS[document.definition.name]
        )


def test_the_provider_revisions_changed_only_their_grants_and_version() -> None:
    for provided, shipped in zip(provider_era_documents(), resume_era_documents(), strict=True):
        assert provided.definition == shipped.definition
        assert provided.test_cases == shipped.test_cases

        (implementation,) = provided.implementations
        (previous,) = shipped.implementations

        assert implementation.version == PROVIDER_ERA_VERSIONS[provided.definition.name]
        assert (
            implementation.model_copy(
                update={"version": previous.version, "environment": previous.environment}
            )
            == previous
        )
        assert implementation.environment == RESUME_ERA_GRANTS + PROVIDER_GRANTS


def test_installing_over_1_7_0_tools_appends_the_provider_revisions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "azathoth.db"

    configure_database(database=path, monkeypatch=monkeypatch)

    for document in resume_era_documents():
        source = tmp_path / f"{document.definition.name}.json"
        source.write_text(encode_tool_document(document), encoding="utf-8")

        assert import_tool(source) == 0

    capsys.readouterr()

    assert install_standard_tools() == 0
    assert capsys.readouterr().out == UPGRADED.replace(
        "map_workflow@1.0.0 revision 1.", "map_workflow@1.0.0 revision 2."
    )

    assert_installed(path, all_composition_documents())


def test_the_provider_era_documents_are_the_ones_azathoth_1_7_5_shipped() -> None:
    documents = provider_era_documents()

    assert [document.definition.name for document in documents] == list(IN_PROCESS_OPERATIONS)

    for document in documents:
        (implementation,) = document.implementations

        assert implementation.version == PROVIDER_ERA_VERSIONS[document.definition.name]
        assert implementation.environment == RESUME_ERA_GRANTS + PROVIDER_GRANTS
        assert (
            content_digest(implementation)
            == PROVIDER_ERA_IMPLEMENTATION_DIGESTS[document.definition.name]
        )


def test_the_timeout_era_documents_are_the_ones_azathoth_1_7_6_shipped() -> None:
    documents = timeout_era_documents()

    assert [tool_key(document) for document in documents] == list(TIMEOUT_ERA_VERSIONS)

    for document in documents:
        (implementation,) = document.implementations

        assert implementation.version == TIMEOUT_ERA_VERSIONS[tool_key(document)]
        assert implementation.environment == CHILD_GRANTS
        assert (
            content_digest(implementation) == TIMEOUT_ERA_IMPLEMENTATION_DIGESTS[tool_key(document)]
        )


def test_the_timeout_revisions_changed_only_their_grants_and_version() -> None:
    revised = tuple(
        document
        for document in timeout_era_documents()
        if tool_key(document) != ("run_workflow", "1.1.0")
    )

    for revision, shipped in zip(revised, provider_era_documents(), strict=True):
        assert revision.definition == shipped.definition
        assert revision.test_cases == shipped.test_cases

        (implementation,) = revision.implementations
        (previous,) = shipped.implementations

        assert (
            implementation.model_copy(
                update={"version": previous.version, "environment": previous.environment}
            )
            == previous
        )
        assert implementation.environment == previous.environment + TIMEOUT_GRANTS


def test_the_in_process_revisions_add_a_workflow_implementation_and_change_nothing_else() -> None:
    for current, shipped in zip(
        timeout_composition_documents(), timeout_era_documents(), strict=True
    ):
        assert current.definition == shipped.definition
        assert current.test_cases == shipped.test_cases

        (previous,) = shipped.implementations
        process, in_process = current.implementations

        assert undeclared(process, previous.version) == previous
        assert in_process.runtime == WORKFLOW_TOOL_RUNTIME
        assert in_process.entrypoint == IN_PROCESS_OPERATIONS[current.definition.name]
        assert in_process.timeout_seconds == previous.timeout_seconds
        assert in_process.environment == ()
        assert in_process.source is None


def test_installing_over_1_7_2_tools_appends_the_in_process_revisions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "azathoth.db"

    configure_database(database=path, monkeypatch=monkeypatch)

    for document in provider_era_documents():
        source = tmp_path / f"{document.definition.name}.json"
        source.write_text(encode_tool_document(document), encoding="utf-8")

        assert import_tool(source) == 0

    capsys.readouterr()

    assert install_standard_tools() == 0
    assert capsys.readouterr().out == UPGRADED.replace(
        "map_workflow@1.0.0 revision 1.", "map_workflow@1.0.0 revision 2."
    )

    assert_installed(path, timeout_composition_documents())


def test_the_other_standard_tools_documents_are_the_ones_azathoth_1_7_6_shipped() -> None:
    documents = undeclared_documents()

    assert [document.definition.name for document in documents] == list(
        UNDECLARED_IMPLEMENTATION_DIGESTS
    )

    for document in documents:
        (implementation,) = document.implementations

        assert implementation.version == "1.0.0"
        assert (implementation.side_effects, implementation.data_labels) == (None, None)
        assert (
            content_digest(implementation)
            == UNDECLARED_IMPLEMENTATION_DIGESTS[document.definition.name]
        )


def test_the_declared_revisions_change_only_their_version_and_declarations() -> None:
    shipped = timeout_era_documents() + undeclared_documents()
    current_documents = tuple(
        document
        for document in standard_tool_documents()
        if document.definition.name not in SINCE_1_7_2
    )

    for current, previous_document in zip(current_documents, shipped, strict=True):
        assert current.definition == previous_document.definition
        assert current.test_cases == previous_document.test_cases

        implementation = process_implementation(current)
        (previous,) = previous_document.implementations

        assert undeclared(implementation, previous.version) == previous
        assert implementation.version != previous.version

        for each in current.implementations:
            assert each.side_effects is not None, each.id
            assert each.data_labels is not None, each.id


def test_installing_over_1_7_5_tools_appends_the_declared_revisions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "azathoth.db"

    configure_database(database=path, monkeypatch=monkeypatch)

    for document in provider_era_documents() + undeclared_documents():
        source = tmp_path / f"{document.definition.name}.json"
        source.write_text(encode_tool_document(document), encoding="utf-8")

        assert import_tool(source) == 0

    capsys.readouterr()

    assert install_standard_tools() == 0
    assert capsys.readouterr().out == "".join(
        line
        if line.startswith(
            (
                "Installed tool wiki_",
                "Installed tool context_",
                "Installed tool run_workflow@1.1.0 ",
            )
        )
        else line.replace("revision 1.", "revision 2.")
        for line in UPGRADED.splitlines(keepends=True)
    )

    assert_installed(path, standard_tool_documents())


def test_installing_over_1_7_6_tools_appends_the_declared_and_in_process_revisions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "azathoth.db"

    configure_database(database=path, monkeypatch=monkeypatch)

    for index, document in enumerate(timeout_era_documents() + undeclared_documents()):
        source = tmp_path / f"{index}-{document.definition.name}.json"
        source.write_text(encode_tool_document(document), encoding="utf-8")

        assert import_tool(source) == 0

    capsys.readouterr()

    assert install_standard_tools() == 0
    assert capsys.readouterr().out == "".join(
        line
        if line.startswith(("Installed tool wiki_", "Installed tool context_"))
        else line.replace("revision 1.", "revision 2.")
        for line in UPGRADED.splitlines(keepends=True)
    )

    assert_installed(path, standard_tool_documents())
