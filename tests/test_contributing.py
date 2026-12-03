"""Tests that CONTRIBUTING says where to ask, where to start, and where to hire help."""

from pathlib import Path

PROJECT_ROOT = Path(__file__).parents[1]

CONTRIBUTING = PROJECT_ROOT / "CONTRIBUTING.md"

RELEASE_VALIDATION = PROJECT_ROOT / "docs" / "release-validation.md"

DISCUSSIONS = "https://github.com/EldritchInc/azathoth/discussions"

GOOD_FIRST_ISSUES = (
    "https://github.com/EldritchInc/azathoth/issues"
    "?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22"
)

WORK_WITH_US = "https://eldritchinc.com/workwithus/"


def getting_involved() -> str:
    """Return CONTRIBUTING's Getting Involved section."""

    text = CONTRIBUTING.read_text(encoding="utf-8")
    start = text.index("\n## Getting Involved\n")

    return text[start : text.index("\n## ", start + 1)]


def test_getting_involved_comes_before_the_development_guide() -> None:
    text = CONTRIBUTING.read_text(encoding="utf-8")

    assert text.index("\n## Getting Involved\n") < text.index("\n## Development Environment\n")


def test_it_links_discussions_good_first_issues_and_commercial_help() -> None:
    section = getting_involved()

    for link in (DISCUSSIONS, GOOD_FIRST_ISSUES, WORK_WITH_US):
        assert f"]({link})" in section, link


def test_a_release_requires_discussions_and_good_first_issues_to_exist() -> None:
    checklist = RELEASE_VALIDATION.read_text(encoding="utf-8")

    assert "[ ] Discussions are enabled, and open good first issues are labeled\n" in checklist


def section(
    heading: str,
) -> str:
    """Return one of CONTRIBUTING's sections, its lines joined."""

    text = CONTRIBUTING.read_text(encoding="utf-8")
    start = text.index(f"\n## {heading}\n")

    return " ".join(text[start : text.index("\n## ", start + 1)].split())


def test_it_says_what_signing_off_certifies_and_how_to_sign_off() -> None:
    signing_off = section("Signing Off")

    for words in (
        "](https://developercertificate.org/)",
        "git commit -s",
        "git commit --amend -s --no-edit",
        "git rebase --signoff main",
        "git push --force-with-lease",
        "`sign-off` job",
        "ADR 0156",
    ):
        assert words in signing_off, words
    assert "(#signing-off)" in getting_involved()


def test_a_pull_request_is_checked_for_sign_offs_before_it_is_opened() -> None:
    assert "python .github/scripts/check_sign_off.py main..HEAD" in section(
        "Before Opening a Pull Request"
    )


def test_the_changelog_records_adr_0156() -> None:
    changelog = (PROJECT_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    entry = changelog.split("\n## Unreleased\n", 1)[1].split("\n## ", 1)[0]

    assert "\n### Contributing\n" in entry
    assert (
        "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/0156-signing-off-every-commit.md"
    ) in entry
