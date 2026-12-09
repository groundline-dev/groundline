"""The translator: how it reads the source and summary from a DeepEval test
case, and turns groundline's result into DeepEval's pass or fail, score and
reason."""

from typing import Any

import deepeval.test_case as test_cases
import pytest
from deepeval.test_case import LLMTestCase
from groundline_deepeval_client._adapter import OmissionResult
from groundline_deepeval_client._translator import (
    ChosenSource,
    Outcome,
    choose_source,
    choose_summary,
    outcome_from,
)


def make_test_case(**fields: Any) -> LLMTestCase:
    fields.setdefault("input", "")
    fields.setdefault("actual_output", "The summary.")
    return LLMTestCase(**fields)


# Without source_field, the source is the first of these fields that has text.
# Test cases for FaithfulnessMetric use retrieval_context, for
# HallucinationMetric context, and for SummarizationMetric input, so all three
# work unchanged. input is last because the first two keep a prompt there.
@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        (
            {"retrieval_context": ["R"], "context": ["C"]},
            ChosenSource(field="retrieval_context", text="R"),
        ),
        (
            {"retrieval_context": [], "context": ["C"]},
            ChosenSource(field="context", text="C"),
        ),
        (
            {"retrieval_context": ["  ", "\n"], "context": ["C"]},
            ChosenSource(field="context", text="C"),
        ),
        (
            {"context": ["C"], "input": "I"},
            ChosenSource(field="context", text="C"),
        ),
        (
            {"retrieval_context": [], "context": [" "], "input": "I"},
            ChosenSource(field="input", text="I"),
        ),
    ],
    ids=[
        "retrieval_context-first",
        "empty-list-skipped",
        "blank-text-skipped",
        "context-before-input",
        "input-last",
    ],
)
def test_the_source_comes_from_the_first_field_with_text(
    fields: dict[str, Any], expected: ChosenSource
):
    assert choose_source(make_test_case(**fields)) == expected


def test_a_test_case_with_no_source_raises_an_error_naming_the_fields():
    with pytest.raises(ValueError) as raised:
        choose_source(make_test_case(retrieval_context=[], context=[], input=" "))
    message = str(raised.value)
    for named in ("retrieval_context", "context", "input"):
        assert named in message, message


# A test case shared with other metrics can hold the source in a later field
# while an earlier one also has text, so the developer can name the field.
@pytest.mark.parametrize(
    ("field", "expected"),
    [("input", "I"), ("context", "C")],
)
def test_a_named_source_field_is_the_only_one_read(field: str, expected: str):
    test_case = make_test_case(retrieval_context=["R"], context=["C"], input="I")
    assert choose_source(test_case, field) == ChosenSource(field=field, text=expected)


def test_an_empty_named_source_field_raises_an_error_naming_it():
    with pytest.raises(ValueError) as raised:
        choose_source(make_test_case(context=["C"], input=" "), "input")
    assert "input" in str(raised.value), str(raised.value)


def test_several_items_are_joined_with_a_blank_line():
    chosen = choose_source(make_test_case(context=["First note.", "Second note."]))
    assert chosen.text == "First note.\n\nSecond note."


def test_retrieved_context_data_items_give_their_text():
    # DeepEval 4.0 added these labelled items; DeepEval 3.7 has only strings.
    retrieved_context_data = getattr(test_cases, "RetrievedContextData", None)
    if retrieved_context_data is None:
        pytest.skip("this DeepEval has no RetrievedContextData")
    retrieved = retrieved_context_data(context="Labelled text.", source="note.txt")
    chosen = choose_source(make_test_case(retrieval_context=[retrieved, "Plain text."]))
    assert chosen.text == "Labelled text.\n\nPlain text."


@pytest.mark.parametrize("summary", [None, "  "], ids=["none", "blank"])
def test_a_test_case_without_a_summary_raises_an_error_naming_actual_output(
    summary: str | None,
):
    # DeepEval allows a test case without actual_output, and the API can't
    # check a summary that isn't there.
    with pytest.raises(ValueError) as raised:
        choose_summary(make_test_case(context=["C"], actual_output=summary))
    assert "actual_output" in str(raised.value), str(raised.value)


def result(flagged: bool, score: float, omitted_facts: list[str] | None = None):
    return OmissionResult(
        flagged=flagged,
        score=score,
        omitted_facts=omitted_facts or [],
        disclaimer="The disclaimer.",
    )


# A flagged result scores below 0.5 and fails; an unflagged one scores 0.5 or
# more and passes. Each case sits right at that boundary.
@pytest.mark.parametrize(
    ("flagged", "score", "success"),
    [(True, 0.4999, False), (False, 0.5, True)],
    ids=["flagged-fails", "not-flagged-passes"],
)
def test_pass_or_fail_follows_flagged(flagged: bool, score: float, success: bool):
    outcome = outcome_from(result(flagged, score))
    assert (outcome.success, outcome.score) == (success, score)


def test_the_reason_lists_the_omitted_facts_without_the_disclaimer():
    outcome = outcome_from(result(True, 0.25, ["Penicillin allergy.", "Motrin dose."]))
    assert outcome.reason.startswith("Omitted:"), outcome.reason
    assert "Penicillin allergy." in outcome.reason, outcome.reason
    assert "Motrin dose." in outcome.reason, outcome.reason
    assert "The disclaimer." not in outcome.reason, outcome.reason


def test_the_reason_says_so_when_there_are_no_omissions():
    assert outcome_from(result(False, 1.0)) == Outcome(
        success=True, score=1.0, reason="No omissions."
    )
