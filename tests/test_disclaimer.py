"""The disclaimer's wording, and the READMEs that repeat it."""

from pathlib import Path

import pytest

from groundline_core._core import DomainProfile
from groundline_core._disclaimer import (
    OPENING_SENTENCE,
    REST_OF_DISCLAIMER,
    SHORT_DISCLAIMER,
    full_disclaimer,
)
from groundline_core.profiles import load_builtin_profile
from tests.disclaimer_helpers import clinical_disclaimer, one_line

ROOT = Path(__file__).resolve().parents[1]
# Every package's README repeats the disclaimer. The tests find each one in
# packages/, so a new package's README is checked as soon as it's added.
READMES = [ROOT / "README.md", *sorted((ROOT / "packages").glob("*/README.md"))]


def finance(sentence: str) -> DomainProfile:
    return DomainProfile(name="finance", disclaimer_sentence=sentence, texts={})


def test_a_profiles_disclaimer_sentence_follows_the_lead():
    assert full_disclaimer(finance("They aren't financial advice.")) == (
        f"{OPENING_SENTENCE} They aren't financial advice. {REST_OF_DISCLAIMER}"
    )


@pytest.mark.parametrize(
    "profile",
    [None, finance(""), finance("  \n ")],
    ids=["no profile", "none", "blank"],
)
def test_without_a_disclaimer_sentence_the_disclaimer_is_the_core(
    profile: DomainProfile | None,
):
    assert full_disclaimer(profile) == f"{OPENING_SENTENCE} {REST_OF_DISCLAIMER}"


@pytest.mark.parametrize(
    ("written", "added"),
    [
        ("They aren't\n  financial advice.\n", "They aren't financial advice."),
        ("They aren't financial advice", "They aren't financial advice."),
        ("Is this financial advice?", "Is this financial advice?"),
        ('They aren\'t "financial advice."', 'They aren\'t "financial advice."'),
        ("They aren't advice (see our terms.)", "They aren't advice (see our terms.)"),
    ],
    ids=[
        "over several lines",
        "without a period",
        "ending in a question mark",
        "ending in a quote",
        "ending in a bracket",
    ],
)
def test_a_disclaimer_sentence_is_one_line_ending_in_punctuation(
    written: str, added: str
):
    assert (
        full_disclaimer(finance(written))
        == f"{OPENING_SENTENCE} {added} {REST_OF_DISCLAIMER}"
    )


def test_every_readme_carries_the_core_and_the_clinical_sentence():
    clinical = load_builtin_profile("clinical").disclaimer_sentence
    for readme in READMES:
        text = one_line(readme.read_text())
        assert f"{OPENING_SENTENCE} {REST_OF_DISCLAIMER}" in text, (
            f"{readme} lacks the disclaimer's core"
        )
        assert clinical in text, f"{readme} lacks the clinical sentence {clinical!r}"


def test_the_readmes_example_reports_end_with_the_clinical_disclaimer():
    text = one_line((ROOT / "README.md").read_text())

    assert clinical_disclaimer() in text, "the example reports' disclaimer drifted"


def test_the_short_disclaimer_links_to_the_readmes_disclaimer_section():
    assert "https://github.com/groundline-dev/groundline#disclaimer" in SHORT_DISCLAIMER
    headings = (ROOT / "README.md").read_text().splitlines()
    assert "## Disclaimer" in headings


def test_the_readme_has_one_disclaimer_section():
    lines = (ROOT / "README.md").read_text().splitlines()

    assert lines.count("## Disclaimer") == 1, "a second copy came back"
