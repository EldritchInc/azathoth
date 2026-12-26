"""Tests that the changelog records this release, its decisions and its upgrade."""

import re
from pathlib import Path

import pytest
from packaging.version import Version

from azathoth import __version__

PROJECT_ROOT = Path(__file__).parents[1]

CHANGELOG = PROJECT_ROOT / "CHANGELOG.md"

ADRS = PROJECT_ROOT / "docs" / "adrs"

REPOSITORY = "https://github.com/EldritchInc/azathoth/blob/main"
"""Where the changelog links, so its links work in a GitHub release's notes too."""

RELEASE_HEADING = re.compile(r"^## (\d+\.\d+\.\d+)$", re.MULTILINE)

ENTRY_HEADING = re.compile(r"^## (\S.*)$", re.MULTILINE)

UNRELEASED = "Unreleased"
"""The entry for what is on `main` but not yet released, renamed when it is."""

RELEASE_DECISIONS = {
    "1.7.6": range(169, 169),
    "1.7.5": range(169, 169),
    "1.7.4": range(169, 169),
    "1.7.3": range(168, 169),
    "1.7.2": range(159, 159),
    "1.7.1": range(158, 159),
    "1.7.0": range(143, 158),
    "1.6.0": range(134, 143),
    "1.5.0": range(127, 134),
    "1.4.0": range(120, 127),
    "1.3.0": range(112, 120),
    "1.2.0": range(111, 112),
    "1.1.0": range(91, 111),
}
"""The decision records each release since 1.0 made, newest first.

A release adds its own line here when its `Unreleased` entry is renamed; any
record since 1.0 that no release holds belongs to `Unreleased`. A release
that made no decision, as a patch may not, has an empty range. A patch made
from a maintenance branch while `main` makes the next minor release numbers
its records after `main`'s, so its range starts past the numbers `main`
holds, which stay `Unreleased` until the minor release ships.
"""

FIRST_ADR_SINCE_1_0 = min(RELEASE_DECISIONS["1.1.0"])
"""The first record made after 1.0, from which every record belongs to one entry."""

RELEASE_1_7_6 = "1.7.6"
"""The entry that records 1.7.6."""

RELEASE_1_7_5 = "1.7.5"
"""The entry that records 1.7.5."""

RELEASE_1_7_4 = "1.7.4"
"""The entry that records 1.7.4."""

RELEASE_1_7_3 = "1.7.3"
"""The entry that records 1.7.3."""

RELEASE_1_7_2 = "1.7.2"
"""The entry that records 1.7.2."""

RELEASE_1_7_1 = "1.7.1"
"""The entry that records 1.7.1."""

RELEASE_1_7 = "1.7.0"
"""The entry that records 1.7."""

RELEASE_1_6 = "1.6.0"
"""The entry that records 1.6."""

RELEASE_1_5 = "1.5.0"
"""The entry that records 1.5."""

#
# The command RELEASING.md gives for a release's notes, with its version.
#
NOTES_COMMAND = (
    'awk -v version=<version> \'$0 == "## " version {found = 1; next} '
    "/^## / {found = 0} found' CHANGELOG.md > release-notes.md"
)


FINAL_VERSION = re.compile(r"\d+\.\d+\.\d+")
"""A final release's version; anything else, such as `1.4.0a1`, is a pre-release."""

PRERELEASE_NOTES_COMMAND = (
    'awk -v version=Unreleased \'$0 == "## " version {found = 1; next} '
    "/^## / {found = 0} found' CHANGELOG.md > release-notes.md"
)
"""The command RELEASING.md gives for a pre-release's notes: the Unreleased entry."""


def text() -> str:
    """Return the changelog."""

    return CHANGELOG.read_text(encoding="utf-8")


def is_final(
    version: str,
) -> bool:
    """Return whether one version is a final release rather than a pre-release."""

    return FINAL_VERSION.fullmatch(version) is not None


def latest_release() -> str:
    """Return the newest final release the changelog records.

    It is this Azathoth's version, unless this is a pre-release: then it is
    the release before, which the documents keep showing.
    """

    releases = RELEASE_HEADING.findall(text())

    assert releases

    return str(releases[0])


def entry(
    version: str,
) -> str:
    """Return one release's entry, as RELEASING.md's command extracts it."""

    lines = []
    found = False

    for line in text().splitlines():
        if line == f"## {version}":
            found = True
            continue

        if line.startswith("## "):
            found = False

        if found:
            lines.append(line)

    return "\n".join(lines)


def fenced(
    document: str,
    language: str,
    after: str,
) -> str:
    """Return the first block of a language after a heading in one document."""

    start = document.index(after)
    opening = document.index(f"```{language}\n", start) + len(f"```{language}\n")

    return document[opening : document.index("```", opening)]


def test_the_releases_are_listed_newest_first_starting_with_this_one() -> None:
    releases = RELEASE_HEADING.findall(text())

    assert releases == [
        "1.7.6",
        "1.7.5",
        "1.7.4",
        "1.7.3",
        "1.7.2",
        "1.7.1",
        "1.7.0",
        "1.6.0",
        "1.5.0",
        "1.4.0",
        "1.3.0",
        "1.2.0",
        "1.1.0",
        "1.0.0",
    ]
    assert releases[: len(RELEASE_DECISIONS)] == list(RELEASE_DECISIONS)

    if is_final(__version__):
        assert releases[0] == __version__
    else:
        assert Version(__version__) > Version(releases[0])
        assert Version(__version__).is_prerelease


def test_a_pre_release_is_described_by_the_unreleased_entry() -> None:
    if is_final(__version__):
        pytest.skip("This is a final release.")

    assert ENTRY_HEADING.findall(text())[0] == UNRELEASED
    assert entry(UNRELEASED).strip()


def test_versions_are_told_final_or_pre_release() -> None:
    assert is_final("1.4.0")
    assert not is_final("1.4.0a1")
    assert not is_final("1.4.0rc2")


def decision_numbers() -> set[int]:
    """Return the number of every decision record."""

    return {int(path.name[:4]) for path in ADRS.glob("[0-9][0-9][0-9][0-9]-*.md")}


def cited_numbers(
    version: str,
) -> set[int]:
    """Return the number of every decision one entry cites."""

    return {int(number) for number in re.findall(r"ADR (\d{4})", entry(version))}


def unreleased_numbers() -> set[int]:
    """Return every record since 1.0 that no release holds."""

    released = {number for numbers in RELEASE_DECISIONS.values() for number in numbers}

    return {
        number
        for number in decision_numbers()
        if number >= FIRST_ADR_SINCE_1_0 and number not in released
    }


def test_an_unreleased_entry_is_there_exactly_while_decisions_await_a_release() -> None:
    headings = ENTRY_HEADING.findall(text())
    unreleased = unreleased_numbers()

    if unreleased:
        assert headings[0] == UNRELEASED
        assert cited_numbers(UNRELEASED) == unreleased
    else:
        assert UNRELEASED not in headings


@pytest.mark.parametrize("version", list(RELEASE_DECISIONS))
def test_each_releases_entry_cites_every_decision_made_for_it(
    version: str,
) -> None:
    assert cited_numbers(version) == decision_numbers() & set(RELEASE_DECISIONS[version])


def test_every_decision_since_1_0_belongs_to_one_release() -> None:
    ranges = [set(numbers) for numbers in RELEASE_DECISIONS.values()]

    assert all(not first & second for first in ranges for second in ranges if first is not second)
    assert min(RELEASE_DECISIONS["1.1.0"]) == 91


@pytest.mark.parametrize("version", [*RELEASE_DECISIONS, UNRELEASED])
def test_every_cited_decision_links_its_record(
    version: str,
) -> None:
    for number in re.findall(r"ADR (\d{4})", entry(version)):
        (path,) = ADRS.glob(f"{number}-*.md")

        assert f"]({REPOSITORY}/docs/adrs/{path.name})" in text(), number


def test_this_releases_upgrade_runs_the_install_guides_upgrade_commands() -> None:
    install = (PROJECT_ROOT / "docs" / "install.md").read_text(encoding="utf-8")
    upgrade = entry(latest_release())

    for language in ("bash", "powershell"):
        assert fenced(upgrade, language, "### Upgrading From 1.7.5") == fenced(
            install, language, "## Upgrading, Leaving and Uninstalling"
        )


def test_1_7_5s_upgrade_from_1_7_4_still_shows_its_commands() -> None:
    upgrade = entry(RELEASE_1_7_5)

    for language in ("bash", "powershell"):
        assert fenced(upgrade, language, "### Upgrading From 1.7.4") == (
            "python -m pip install --upgrade azathoth-ai\nazathoth init\n"
        )


def test_1_7_4s_upgrade_from_1_7_3_still_shows_its_commands() -> None:
    upgrade = entry(RELEASE_1_7_4)

    for language in ("bash", "powershell"):
        assert fenced(upgrade, language, "### Upgrading From 1.7.3") == (
            "python -m pip install --upgrade azathoth-ai\nazathoth init\n"
        )


def test_1_7_3s_upgrade_from_1_7_2_still_shows_its_commands() -> None:
    upgrade = entry(RELEASE_1_7_3)

    for language in ("bash", "powershell"):
        assert fenced(upgrade, language, "### Upgrading From 1.7.2") == (
            "python -m pip install --upgrade azathoth-ai\nazathoth init\n"
        )


def test_1_7_2s_upgrade_from_1_7_1_still_shows_its_commands() -> None:
    upgrade = entry(RELEASE_1_7_2)

    for language in ("bash", "powershell"):
        assert fenced(upgrade, language, "### Upgrading From 1.7.1") == (
            "python -m pip install --upgrade azathoth-ai\nazathoth init\n"
        )


def test_1_7_1s_upgrade_from_1_7_0_still_shows_its_commands() -> None:
    upgrade = entry(RELEASE_1_7_1)

    for language in ("bash", "powershell"):
        assert fenced(upgrade, language, "### Upgrading From 1.7.0") == (
            "python -m pip install --upgrade azathoth-ai\nazathoth init\n"
        )


UPGRADE_FROM_1_7 = "### Upgrading From 1.7\n"
"""The heading of the upgrade from 1.7, in the entry that records 1.8."""

SCHEMA_11_DECISIONS = (163, 164, 165, 172, 174, 175, 176)
"""The decisions whose tables schema version 11 adds."""


def upgrade_from_1_7() -> str:
    """Return the upgrade from 1.7, as the entry that records 1.8 says it."""

    release = entry(UNRELEASED)
    start = release.index(UPGRADE_FROM_1_7)
    end = release.find("\n### ", start + len(UPGRADE_FROM_1_7))

    return release[start:] if end == -1 else release[start:end]


def test_1_8s_upgrade_from_1_7_runs_the_install_guides_upgrade_commands() -> None:
    install = (PROJECT_ROOT / "docs" / "install.md").read_text(encoding="utf-8")
    upgrade = upgrade_from_1_7()

    for language in ("bash", "powershell"):
        assert fenced(upgrade, language, UPGRADE_FROM_1_7) == fenced(
            install, language, "## Upgrading, Leaving and Uninstalling"
        )


def test_1_8s_upgrade_from_1_7_is_the_last_section_of_its_entry() -> None:
    assert entry(UNRELEASED).rstrip().endswith(upgrade_from_1_7().rstrip())


def test_1_8s_upgrade_from_1_7_says_the_schema_moves_to_version_11() -> None:
    upgrade = " ".join(upgrade_from_1_7().split())

    assert "The database schema moves from version 10 to version 11" in upgrade
    assert "An SQLite file is upgraded the first time it is used" in upgrade
    assert "A PostgreSQL database refuses every command until `azathoth init`" in upgrade
    assert "and 1.7 refuses it after that, so upgrade Azathoth on every machine first" in upgrade
    assert "1.8 of it requires 1.8 of `azathoth-ai`" in upgrade

    for number in SCHEMA_11_DECISIONS:
        assert f"ADR {number:04d}" in upgrade, number


def test_1_8s_upgrade_from_1_7_says_what_init_installs() -> None:
    upgrade = " ".join(upgrade_from_1_7().split())

    for tool in (
        "wiki_submit",
        "wiki_receipt",
        "wiki_read",
        "wiki_page",
        "wiki_recall",
        "context_get",
        "context_set",
    ):
        assert f"`{tool}`" in upgrade, tool

    assert "azathoth run compact" in upgrade


def test_1_8s_upgrade_from_1_7_says_what_an_existing_installation_will_notice() -> None:
    upgrade = " ".join(upgrade_from_1_7().split())

    for phrase in (
        "`context_reads`",
        "runs its child workflows in process",
        "never restricted",
        "at the price in effect when it ran",
        "`--replay latest`",
        "Azathoth 1.7 cannot read the runs 1.8 stores",
    ):
        assert phrase in upgrade, phrase


def test_1_8s_upgrade_from_1_7_says_what_waits_until_it_is_set() -> None:
    upgrade = " ".join(upgrade_from_1_7().split())

    for phrase in (
        "No budget refuses a call until one is set",
        "until the instance names a judge",
        "only when it is started for one",
        "until the instance names a compactor",
    ):
        assert phrase in upgrade, phrase


def test_a_release_may_make_no_decision() -> None:
    assert list(RELEASE_DECISIONS[RELEASE_1_7_2]) == []
    assert cited_numbers(RELEASE_1_7_2) == set()


def test_1_7_6_made_no_decision() -> None:
    assert list(RELEASE_DECISIONS[RELEASE_1_7_6]) == []
    assert cited_numbers(RELEASE_1_7_6) == set()


def test_1_7_6_says_what_it_fixes() -> None:
    release = " ".join(entry(RELEASE_1_7_6).split())

    for phrase in (
        "Azathoth 1.7.6 waits for a model that thinks before it answers",
        "OpenRouter's and Bedrock's after 30 seconds, and the AI Gateway's after 60",
        "`AZATHOTH_MODEL_TIMEOUT_SECONDS`",
        "600 seconds",
        "never waits more than 30 seconds",
        "keeps the timeout its local models document gives it",
        "`run_workflow` 1.1.0",
        "`child_timeout_seconds`",
        "A workflow that names `run_workflow` 1.0.0 runs as it did",
    ):
        assert phrase in release, phrase


def test_1_7_6_says_what_an_existing_installation_will_notice() -> None:
    release = " ".join(entry(RELEASE_1_7_6).split())

    for phrase in (
        "The database schema is unchanged, at version 10, and so is the service API",
        "`azathoth init` installs `run_workflow` 1.1.0",
        "new revisions of `run_workflow` 1.0.0, `loop_workflow` 1.1.0 and `map_workflow` 1.0.0",
        "up to three times its timeout",
        "No tool definition satisfies requirement 'run_workflow'.",
        "must be a number of seconds above 0",
    ):
        assert phrase in release, phrase


def test_1_7_6_says_it_was_not_deployed_to_aws_because_no_sandbox_was_available() -> None:
    release = " ".join(entry(RELEASE_1_7_6).split())

    assert "no sandbox was available, so this release was not deployed" in release
    assert (
        "is unproven for 1.7.6, as what 1.7.1, 1.7.0, 1.6.0, 1.5.0, 1.4.0 and 1.3.0 left "
        "unproven still is" in release
    )
    assert f"]({REPOSITORY}/docs/release-validation.md#9-the-aws-deployment)" in release


def test_1_7_5_made_no_decision() -> None:
    assert list(RELEASE_DECISIONS[RELEASE_1_7_5]) == []
    assert cited_numbers(RELEASE_1_7_5) == set()


def test_1_7_5_says_what_it_fixes_and_that_it_changes_nothing_else() -> None:
    release = " ".join(entry(RELEASE_1_7_5).split())

    assert "Azathoth 1.7.5 names a step's cost in a run report only where Azathoth" in release
    assert "1.7.4 printed every tool step's recorded $0" in release
    assert "Azathoth does not know them, and `azathoth spend` does not count them" in release
    assert "`Child Runs Cost`" in release
    assert "It changes no step's behavior and nothing a run records" in release
    assert "The database schema is unchanged, at version 10, and so is the service API" in release
    assert "so it was not deployed to an AWS sandbox" in release


def test_1_7_4_made_no_decision_and_carries_out_the_one_spend_keeps() -> None:
    assert list(RELEASE_DECISIONS[RELEASE_1_7_4]) == []
    assert cited_numbers(RELEASE_1_7_4) == set()
    assert f"]({REPOSITORY}/docs/adrs/0132-spend-and-reports.md)" in entry(RELEASE_1_7_4)


def test_1_7_4_says_what_it_fixes_and_that_it_changes_nothing_else() -> None:
    release = " ".join(entry(RELEASE_1_7_4).split())

    assert "Azathoth 1.7.4 says how each step's cost is known" in release
    assert "`Billed Cost`" in release
    assert "`Estimated Cost`" in release
    assert "`cost_basis`" in release
    assert "never called one or the other" in release
    assert "It changes no step's behavior and nothing a run records" in release
    assert "The database schema is unchanged, at version 10" in release
    assert "so it was not deployed to an AWS sandbox" in release
    assert f"]({REPOSITORY}/docs/release-validation.md#9-the-aws-deployment)" in release


def test_1_7_4_says_an_older_client_must_upgrade_to_read_a_1_7_4_remote() -> None:
    release = " ".join(entry(RELEASE_1_7_4).split())

    assert "a client before 1.7.4 refuses a field it does not know" in release
    assert "`run show --remote`" in release


def test_1_7_3_made_one_decision_numbered_after_mains() -> None:
    assert list(RELEASE_DECISIONS[RELEASE_1_7_3]) == [168]
    assert cited_numbers(RELEASE_1_7_3) == {168}
    assert 168 not in unreleased_numbers()


def test_1_7_3_says_what_it_adds_and_that_it_changes_nothing_else() -> None:
    release = " ".join(entry(RELEASE_1_7_3).split())

    assert "Azathoth 1.7.3 lets a workflow cite what it fetched" in release
    assert '`"extraction_source"` beside its `"extraction_output"`' in release
    assert "every existing tool definition reads and writes as before" in release
    assert "The database schema is unchanged, at version 10" in release
    assert "so it was not deployed to an AWS sandbox" in release
    assert f"]({REPOSITORY}/docs/release-validation.md#9-the-aws-deployment)" in release
    assert "refused by Azathoth 1.7.2 and earlier" in release


def test_1_7_2_says_what_it_fixes_and_that_it_changes_nothing_else() -> None:
    release = " ".join(entry(RELEASE_1_7_2).split())

    assert "Azathoth 1.7.2 says why a provider refused to list its models" in release
    assert "with status 401" in release
    assert "`gpt-live-1`" in release
    assert "is withheld" in release
    assert "The database schema is unchanged, at version 10" in release
    assert "changes no step's behavior" in release
    assert "so it was not deployed" in release
    assert f"]({REPOSITORY}/docs/release-validation.md#9-the-aws-deployment)" in release


def test_1_7s_upgrade_from_1_6_still_shows_its_commands() -> None:
    upgrade = entry(RELEASE_1_7)

    for language in ("bash", "powershell"):
        assert fenced(upgrade, language, "### Upgrading From 1.6") == (
            "python -m pip install --upgrade azathoth-ai\nazathoth init\n"
        )


def test_1_7_1_says_what_it_fixes() -> None:
    release = " ".join(entry(RELEASE_1_7_1).split())

    assert "Azathoth 1.7.1 fixes what the first users of 1.7.0 found" in release

    for section in (
        "### Stable Fingerprints",
        "### Child Workflows",
        "### OpenAI",
        "### Refused Requests",
        "### Upgrading From 1.7.0",
    ):
        assert f"\n{section}\n" in entry(RELEASE_1_7_1), section

    for phrase in (
        "written to JSON sorted",
        "reached only OpenRouter and Bedrock",
        "1.0.6, 1.1.6 and 1.0.1",
        "`AZATHOTH_LOCAL_`",
        "only through its Responses API",
        "A message that quotes the request is withheld",
    ):
        assert phrase in release, phrase


def test_1_7_1_says_what_an_existing_installation_will_notice() -> None:
    upgrade = " ".join(entry(RELEASE_1_7_1).split())

    assert "The database schema is unchanged, at version 10" in upgrade
    assert "removes the provider model observations 1.7.0 repeated" in upgrade
    assert "sqlite3 azathoth.db 'VACUUM;'" in upgrade
    assert "a new definition digest once" in upgrade


def test_1_7_1_says_it_was_not_deployed_to_aws_because_no_sandbox_was_available() -> None:
    release = " ".join(entry(RELEASE_1_7_1).split())

    assert "no sandbox was available, so this release was not deployed" in release
    assert (
        "is unproven for 1.7.1, as what 1.7.0, 1.6.0, 1.5.0, 1.4.0 and 1.3.0 left unproven "
        "still is" in release
    )
    assert f"]({REPOSITORY}/docs/release-validation.md#9-the-aws-deployment)" in release


def test_1_6s_upgrade_from_1_5_still_shows_its_commands() -> None:
    upgrade = entry(RELEASE_1_6)

    for language in ("bash", "powershell"):
        assert fenced(upgrade, language, "### Upgrading From 1.5") == (
            "python -m pip install --upgrade azathoth-ai\nazathoth init\n"
        )


def test_1_7_says_it_widens_the_models_a_workflow_can_use() -> None:
    release = " ".join(entry(RELEASE_1_7).split())

    assert "Azathoth 1.7 widens the models a workflow can use" in release
    assert "So far" not in release

    for section in (
        "### Providers",
        "### Models on Your Own Hardware",
        "### Declared Prices",
        "### Anthropic",
        "### Providers Reached Directly",
        "### Decision Steps",
        "### Embedding Models",
        "### Replaying Model Calls",
        "### Effort as a Model Variant",
        "### Stopping a Command",
        "### Contributing",
        "### Upgrading From 1.6",
    ):
        assert f"\n{section}\n" in entry(RELEASE_1_7), section


def test_1_7_says_what_an_existing_installation_will_notice() -> None:
    upgrade = " ".join(entry(RELEASE_1_7).split())

    assert "The database schema moves from version 9 to version 10" in upgrade
    assert "1.7 of it requires 1.7 of `azathoth-ai`" in upgrade
    assert "upgrade Azathoth on every machine first" in upgrade
    assert "Nothing a workflow does changes until you change it" in upgrade


def test_1_7_says_it_was_not_deployed_to_aws_because_no_sandbox_was_available() -> None:
    release = " ".join(entry(RELEASE_1_7).split())

    assert "no sandbox was available, so this release was not deployed" in release
    assert "moves its database from schema version 9 to version 10" in release
    assert "replay as production does" in release
    assert (
        "is unproven for 1.7.0, as what 1.6.0, 1.5.0, 1.4.0 and 1.3.0 left unproven still is"
        in release
    )
    assert f"]({REPOSITORY}/docs/release-validation.md#9-the-aws-deployment)" in release


def test_1_5s_upgrade_from_1_4_still_shows_its_commands() -> None:
    upgrade = entry(RELEASE_1_5)

    for language in ("bash", "powershell"):
        assert fenced(upgrade, language, "### Upgrading From 1.4") == (
            "python -m pip install --upgrade azathoth-ai\nazathoth init\n"
        )


def test_1_6_says_it_makes_a_remote_an_azathoth_people_work_on() -> None:
    release = " ".join(entry(RELEASE_1_6).split())

    assert "Azathoth 1.6 makes a remote an Azathoth people work on" in release
    assert "So far" not in release

    for section in (
        "### The Action Catalog",
        "### A Remote Serves Requests Together",
        "### The Service API on a Remote",
        "### A Client for the Service API",
        "### Jobs on a Remote",
        "### The Command Line on a Remote",
        "### Tokens Printed by a Command",
        "### Serving on Windows",
        "### Examples",
        "### Plugins",
        "### Upgrading From 1.5",
    ):
        assert f"\n{section}\n" in entry(RELEASE_1_6), section


def test_1_6_says_what_an_existing_installation_will_notice() -> None:
    upgrade = " ".join(entry(RELEASE_1_6).split())

    assert "The database schema moves from version 7 to version 9" in upgrade
    assert "1.6 of it requires 1.6 of `azathoth-ai`" in upgrade
    assert "upgrade Azathoth on every machine first" in upgrade
    assert "`azathoth remote serve` now runs jobs, 2 at once by default" in upgrade


def test_1_6_says_it_was_not_deployed_to_aws_because_no_sandbox_was_available() -> None:
    release = " ".join(entry(RELEASE_1_6).split())

    assert "no sandbox was available, so this release was not deployed" in release
    assert "moves its database from schema version 7 to version 9" in release
    assert "is unproven for 1.6.0, as what 1.5.0, 1.4.0 and 1.3.0 left unproven still is" in (
        release
    )
    assert f"]({REPOSITORY}/docs/release-validation.md#9-the-aws-deployment)" in release


def test_1_4s_upgrade_from_1_3_still_shows_its_commands() -> None:
    upgrade = entry("1.4.0")

    for language in ("bash", "powershell"):
        assert fenced(upgrade, language, "### Upgrading From 1.3") == (
            "python -m pip install --upgrade azathoth-ai\nazathoth init\n"
        )


def test_1_4_says_what_an_existing_installation_will_notice() -> None:
    upgrade = " ".join(entry("1.4.0").split())

    assert "The database schema moves from version 2 to version 7." in upgrade
    assert "upgrade Azathoth on every machine first" in upgrade
    assert "revisions imported before 1.4 name nobody as their author" in upgrade
    assert "prints `Workflow <WORKFLOW_ID> is unchanged at revision <NUMBER>.`" in upgrade
    assert "a malformed `AZATHOTH_AUTHOR` stops them" in upgrade
    assert "`azathoth-mcp` asks the providers what they serve on every call" in upgrade
    assert "Unlabelled data is internal and runs as it did" in upgrade
    assert "`azathoth-ai[remote]`" in upgrade


def test_1_5_says_what_an_existing_installation_will_notice() -> None:
    upgrade = " ".join(entry(RELEASE_1_5).split())

    assert "The database schema does not change: it stays at version 7" in upgrade
    assert "1.5 of it requires 1.5 of `azathoth-ai`" in upgrade
    assert "production revisions saved before 1.5 name nobody as their author" in upgrade
    assert "a malformed `AZATHOTH_AUTHOR` now stops a promotion" in upgrade
    assert "`run children` shows a child whose declared result is missing as `failed`" in upgrade
    assert "an OpenRouter reply that names no cost is unpriced, never free" in upgrade
    assert "importing a goal already kept, unchanged, succeeds" in upgrade
    assert "`remote token create` warns on standard error" in upgrade
    assert "Azathoth now installs `tzdata`" in upgrade


def test_1_5_says_it_brings_the_command_line_to_the_service_api() -> None:
    release = " ".join(entry(RELEASE_1_5).split())

    assert "Azathoth 1.5 brings everything the command line does to the service API." in release
    assert "[azathoth-ui](https://github.com/EldritchInc/azathoth-ui)" in release

    for section in (
        "### Production",
        "### Judges and a Run's Evidence",
        "### Benchmarks",
        "### Optimization",
        "### Spend",
        "### The Catalog",
        "### Toward 1.6",
        "### Upgrading From 1.4",
    ):
        assert f"\n{section}\n" in entry(RELEASE_1_5), section


def test_1_5_says_it_was_not_deployed_to_aws_because_no_sandbox_was_available() -> None:
    release = " ".join(entry(RELEASE_1_5).split())

    assert "no sandbox was available, so this release was not deployed" in release
    assert "finds its database at schema version 7 and leaves it there" in release
    assert "is unproven for 1.5.0, as what 1.4.0 and 1.3.0 left unproven still is" in release
    assert f"]({REPOSITORY}/docs/release-validation.md#9-the-aws-deployment)" in release


def test_1_4_says_its_service_api_is_stable() -> None:
    release = " ".join(entry("1.4.0").split())

    assert "It is stable from this release, under the 1.x promise" in release
    assert "provisional" not in release


def test_1_3s_upgrade_from_1_2_still_shows_its_commands() -> None:
    upgrade = entry("1.3.0")

    for language in ("bash", "powershell"):
        assert fenced(upgrade, language, "### Upgrading From 1.2") == (
            "python -m pip install --upgrade azathoth-ai\nazathoth init\n"
        )


def test_1_2s_upgrade_from_1_1_still_shows_its_commands() -> None:
    upgrade = entry("1.2.0")

    for language in ("bash", "powershell"):
        assert fenced(upgrade, language, "### Upgrading From 1.1") == (
            "python -m pip install --upgrade azathoth-ai\nazathoth init\n"
        )


def test_1_3_says_what_did_not_change_and_names_each_reworded_refusal() -> None:
    upgrade = entry("1.3.0")

    assert "Nothing changes for an existing installation." in upgrade
    assert (
        "Documents, commands, the output of\nevery command that succeeds, and the database "
        "schema are as 1.2 left them."
    ) in upgrade
    assert "Three refusals the 1.2 documentation quoted now read differently" in upgrade

    for refusal in (
        "Only process tool implementations may\n  declare a command.",
        "Only process and MCP tool implementations may\n  declare a timeout.",
        "`mcp, process, python`",
        "Workflow document is not a valid\n  WorkflowSpecification.",
    ):
        assert refusal in upgrade, refusal

    assert "`azathoth-ai[documents]` and `azathoth-ai[mcp]`" in upgrade
    assert "it installs `segment_pdf`" in upgrade


def test_the_install_guide_upgrades_azathoth_mcp_with_azathoth() -> None:
    install = (PROJECT_ROOT / "docs" / "install.md").read_text(encoding="utf-8")
    guide = install[install.index("## Upgrading, Leaving and Uninstalling") :]

    for language in ("bash", "powershell"):
        assert fenced(guide, language, "upgrade it in the same command") == (
            "python -m pip install --upgrade azathoth-ai azathoth-mcp\nazathoth init\n"
        )


def test_1_2_breaks_nothing_and_says_so() -> None:
    upgrade = entry("1.2.0")

    assert "Nothing changes for an existing installation." in upgrade
    assert "Everything 1.1 promised is unchanged" in upgrade
    assert "upgrade both in one command" in upgrade


def test_1_1s_upgrade_from_1_0_still_shows_its_commands() -> None:
    upgrade = entry("1.1.0")

    for language in ("bash", "powershell"):
        assert fenced(upgrade, language, "### Upgrading From 1.0") == (
            "python -m pip install --upgrade azathoth-ai\nazathoth init\n"
        )


def test_1_1_names_its_one_breaking_change() -> None:
    upgrade = entry("1.1.0")

    assert "Process tools no longer inherit Azathoth's environment" in upgrade
    assert f"]({REPOSITORY}/src/azathoth/tools/README.md#process-environment)" in upgrade


def test_releasing_publishes_this_entry_as_the_github_release() -> None:
    releasing = (PROJECT_ROOT / "RELEASING.md").read_text(encoding="utf-8")

    assert NOTES_COMMAND in releasing
    assert (
        'gh release create v<version> --title "Azathoth <version>" '
        "--notes-file release-notes.md" in releasing
    )
    assert entry(latest_release()).strip()


def test_releasing_publishes_a_pre_release_with_the_unreleased_entry() -> None:
    releasing = (PROJECT_ROOT / "RELEASING.md").read_text(encoding="utf-8")

    assert PRERELEASE_NOTES_COMMAND in releasing
    assert (
        'gh release create v<version> --prerelease --title "Azathoth <version>" '
        "--notes-file release-notes.md" in releasing
    )
    assert "python -m pip install --pre azathoth-ai azathoth-mcp" in releasing


def test_every_link_is_absolute_so_it_works_in_the_release_notes() -> None:
    targets = re.findall(r"\]\(([^)]+)\)", text())

    assert targets
    assert all(target.startswith("https://") for target in targets), targets


def test_1_4_says_it_was_not_deployed_to_aws_because_no_sandbox_was_available() -> None:
    release = " ".join(entry("1.4.0").split())

    assert "no sandbox was available, so this release was not deployed" in release
    assert "migrates its database from schema version 2 to version 7" in release
    assert "is unproven for 1.4.0, as what 1.3.0 left unproven still is" in release
    assert f"]({REPOSITORY}/docs/release-validation.md#9-the-aws-deployment)" in release


def test_1_3_says_it_was_not_deployed_to_aws_because_no_sandbox_was_available() -> None:
    validation = (PROJECT_ROOT / "docs" / "release-validation.md").read_text(encoding="utf-8")

    assert "because no sandbox was available" in validation
    assert "no sandbox was available, so this release was not deployed" in entry("1.3.0")
    assert "is unproven for 1.3.0" in entry("1.3.0")
    assert f"]({REPOSITORY}/docs/release-validation.md#9-the-aws-deployment)" in entry("1.3.0")


def test_1_2_says_it_was_not_deployed_to_aws_and_why() -> None:
    validation = (PROJECT_ROOT / "docs" / "release-validation.md").read_text(encoding="utf-8")

    assert "changes the image only by adding\nwhat the stack does not run" in validation
    assert "this release was not\ndeployed to the AWS sandbox again" in entry("1.2.0")
    assert f"]({REPOSITORY}/docs/release-validation.md#9-the-aws-deployment)" in entry("1.2.0")
