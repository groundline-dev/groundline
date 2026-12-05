"""The translator: what the metric sends from a DeepEval test case, and how it
turns the adapter's result into DeepEval's pass or fail, score and reason."""

from typing import Any

import deepeval.test_case as test_cases
import groundline_client as sdk
import pytest
from deepeval.test_case import LLMTestCase
from groundline_deepeval_client._adapter import OmissionResult
from groundline_deepeval_client._translator import (
    ChosenSource,
    Outcome,
    choose_source,
    outcome_from,
)


def make_test_case(**fields: Any) -> LLMTestCase:
    fields.setdefault("input", "")
    fields.setdefault("actual_output", "The summary.")
    return LLMTestCase(**fields)


# By default the source comes from the first of these fields that has text,
# so a test case written for FaithfulnessMetric (retrieval_context) or
# HallucinationMetric (context) works unchanged.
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
    ],
    ids=["retrieval_context-first", "empty-list-skipped", "blank-text-skipped"],
)
def test_the_source_comes_from_the_first_context_field_with_text(
    fields: dict[str, Any], expected: ChosenSource
):
    assert choose_source(make_test_case(**fields)) == expected


def test_input_is_not_read_unless_the_metric_is_told_to():
    # input often holds the prompt, and checking a summary against its prompt
    # would give a wrong result with no error.
    with pytest.raises(ValueError) as raised:
        choose_source(make_test_case(input="Summarize this note."))
    message = str(raised.value)
    for named in ("retrieval_context", "context", 'source_field="input"'):
        assert named in message, message


# A test case written for SummarizationMetric keeps its source in input, and
# one shared with other metrics can hold the source in context while
# retrieval_context also has text, so the developer can name the field.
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


def result(flagged: bool, score: float, missing: list[str] | None = None):
    return OmissionResult(
        flagged=flagged,
        score=score,
        missing_facts=missing or [],
        disclaimer="The disclaimer.",
    )


# The pass line is 0.5: a flagged result always scores below it, and one that
# isn't flagged scores 0.5 or above. Each case sits on that boundary.
@pytest.mark.parametrize(
    ("flagged", "score", "success"),
    [(True, 0.4999, False), (False, 0.5, True)],
    ids=["flagged-fails", "not-flagged-passes"],
)
def test_pass_or_fail_follows_flagged(flagged: bool, score: float, success: bool):
    outcome = outcome_from(result(flagged, score))
    assert (outcome.success, outcome.score) == (success, score)


@pytest.mark.parametrize(
    ("flagged", "score"),
    [(True, 0.5), (False, 0.4999)],
    ids=["flagged-at-the-pass-line", "not-flagged-below-it"],
)
def test_a_flag_that_disagrees_with_the_score_raises_an_error_naming_both(
    flagged: bool, score: float
):
    with pytest.raises(sdk.GroundlineError) as raised:
        outcome_from(result(flagged, score))
    message = str(raised.value)
    assert str(flagged) in message and str(score) in message, message


def test_the_reason_lists_the_missing_facts_without_the_disclaimer():
    outcome = outcome_from(result(True, 0.25, ["Penicillin allergy.", "Motrin dose."]))
    assert outcome.reason.startswith("Missing:"), outcome.reason
    assert "Penicillin allergy." in outcome.reason, outcome.reason
    assert "Motrin dose." in outcome.reason, outcome.reason
    assert "The disclaimer." not in outcome.reason, outcome.reason


def test_the_reason_says_so_when_nothing_is_missing():
    assert outcome_from(result(False, 1.0)) == Outcome(
        success=True, score=1.0, reason="No missing facts."
    )
