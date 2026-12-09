"""The translator: how it reads the source and summary from a DeepEval test
case, and turns groundline's result into DeepEval's pass or fail, score and
reason."""

from typing import Any

import deepeval.test_case as test_cases
import pytest
from deepeval.test_case import LLMTestCase
from groundline_deepeval_client._adapter import Omission, OmissionEvaluationResult
from groundline_deepeval_client._translator import (
    ChosenSource,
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
    # Later DeepEval 4 releases added these labelled items (4.0.0 doesn't have
    # them); DeepEval 3.7 has only strings.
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


def result(
    flagged: bool = True, score: float = 0.25, omissions: list[Omission] | None = None
) -> OmissionEvaluationResult:
    return OmissionEvaluationResult(
        flagged=flagged,
        score=score,
        evaluator="omission_all_opus",
        omissions=omissions or [],
        disclaimer="The disclaimer.",
    )


def omission(fact: str, severity: str | None, verdict: str) -> Omission:
    return Omission(omitted_fact=fact, severity=severity, omission_verdict=verdict)  # pyright: ignore[reportArgumentType]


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


ALLERGY = "The patient is allergic to penicillin."
DISCHARGE = "Patient is being discharged home today, on day 3."


# The reason starts with a line naming the evaluator and the number of
# omissions, then gives each omission its own numbered line, in the order the
# API sent them. The labels go in parentheses, because DeepEval 4's terminal
# report drops text in square brackets. When any omission has no severity, the
# evaluator didn't rank them, and the first line says so. The disclaimer is
# never in the reason.
@pytest.mark.parametrize(
    ("omissions", "expected"),
    [
        pytest.param(
            [
                omission(ALLERGY, "critical", "absent"),
                omission(DISCHARGE, "supporting", "partial"),
            ],
            "The omission_all_opus evaluator found 2 omissions, most important first:\n"
            f"1. (critical, absent) {ALLERGY}\n"
            f"2. (supporting, partial) {DISCHARGE}",
            id="several-ranked",
        ),
        pytest.param(
            [omission(ALLERGY, "critical", "absent")],
            "The omission_all_opus evaluator found 1 omission:\n"
            f"1. (critical, absent) {ALLERGY}",
            id="one",
        ),
        pytest.param(
            [],
            "The omission_all_opus evaluator found no omissions.",
            id="none",
        ),
        pytest.param(
            [
                omission(ALLERGY, None, "absent"),
                omission(DISCHARGE, None, "partial"),
            ],
            "The omission_all_opus evaluator found 2 omissions, not ranked by "
            "importance:\n"
            f"1. (absent) {ALLERGY}\n"
            f"2. (partial) {DISCHARGE}",
            id="not-ranked",
        ),
        pytest.param(
            [
                omission(ALLERGY, "critical", "absent"),
                omission(DISCHARGE, None, "partial"),
            ],
            "The omission_all_opus evaluator found 2 omissions, not ranked by "
            "importance:\n"
            f"1. (critical, absent) {ALLERGY}\n"
            f"2. (partial) {DISCHARGE}",
            id="some-without-severity",
        ),
    ],
)
def test_the_reason_lists_each_omission_on_its_own_line(
    omissions: list[Omission], expected: str
):
    assert outcome_from(result(omissions=omissions)).reason == expected


# Each fact is written as the API sent it, except for whitespace, square
# brackets and pipes: a line break inside a fact would start a line that looks
# like a separate omission, DeepEval 4.3.7's terminal report reads square
# brackets as style tags, and its Markdown export reads a pipe as the end of a
# table cell.
@pytest.mark.parametrize(
    ("fact", "line"),
    [
        pytest.param(
            "  The patient is allergic\nto  penicillin.\t\n",
            "The patient is allergic to penicillin.",
            id="spans-lines",
        ),
        # Nothing on the server makes a fact end with a full stop, and the
        # metric doesn't add one.
        pytest.param(
            "Allergic to penicillin", "Allergic to penicillin", id="no-full-stop"
        ),
        # DeepEval 4.3.7 would drop "[per chart]" from its table, and stop the
        # whole run at "[/day]". Escaping the brackets instead would show
        # backslashes in .deepeval/, the Markdown export and Confident AI.
        pytest.param(
            "Dose [per chart] 600 mg.", "Dose (per chart) 600 mg.", id="square-brackets"
        ),
        pytest.param(
            "Fluids 2 L [/day].", "Fluids 2 L (/day).", id="closing-tag-brackets"
        ),
        # A Markdown viewer would drop everything after the pipe, including
        # the omissions on the lines below.
        pytest.param(
            "Dose 600 mg | twice daily.", "Dose 600 mg / twice daily.", id="pipe"
        ),
    ],
)
def test_each_fact_is_written_on_one_line_as_sent(fact: str, line: str):
    reason = outcome_from(
        result(omissions=[omission(fact, "critical", "absent")])
    ).reason
    assert reason.splitlines()[1:] == [f"1. (critical, absent) {line}"], reason


def test_the_evaluator_name_is_written_on_the_first_line():
    # The name is cleaned like a fact, so a line break in it can't start a
    # line that looks like an omission.
    evaluation = OmissionEvaluationResult(
        flagged=False,
        score=1.0,
        evaluator="omission_all_opus\n1. (critical, absent) Not an omission.",
        omissions=[],
        disclaimer="The disclaimer.",
    )
    reason = outcome_from(evaluation).reason
    assert reason == (
        "The omission_all_opus 1. (critical, absent) Not an omission. evaluator "
        "found no omissions."
    ), reason
