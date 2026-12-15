import pytest

from groundline_core._core import ModelFailureError
from groundline_core._evaluators.commissions.models import AssessSupportOutput
from tests.commissions_helpers import (
    CHECK,
    DOSE,
    DOSE_ISSUE,
    DOSE_SOURCE,
    EXAM,
    EXAM_ISSUE,
    ISSUES,
    SUMMARY,
    Script,
    issue,
    issues_reply,
    run,
)
from tests.omission_helpers import SOURCE


def assess(reply: str | list[str]) -> tuple[AssessSupportOutput, Script]:
    script = Script(assess_support=reply)
    result, _ = run([CHECK], script)
    return result.output("assess_support", AssessSupportOutput), script


def test_one_call_sees_the_source_and_the_summary():
    _, script = assess(ISSUES)

    (prompt,) = script.prompts["assess_support"]
    assert SOURCE in prompt
    assert SUMMARY in prompt
    assert "{transcript}" not in prompt and "{note}" not in prompt


def test_calls_haiku_at_medium_effort():
    script = Script(assess_support=ISSUES)
    _, client = run([CHECK], script)

    (request,) = client.requests
    assert (request.model, request.effort) == ("claude-haiku-5-5", "medium")


def test_lists_each_commission_with_its_details():
    out, _ = assess(ISSUES)

    dose, exam = out.commissions
    assert (dose.id, dose.quote, dose.commission_verdict) == (
        "q1",
        DOSE,
        "contradicted",
    )
    assert (dose.commission_confidence, dose.severity) == (0.95, "critical")
    assert (dose.evidence, dose.evidence_found) == (DOSE_SOURCE, True)
    assert (exam.id, exam.commission_verdict, exam.severity) == (
        "q2",
        "unsupported",
        "supporting",
    )
    assert exam.commission_confidence == 0.7
    assert (exam.evidence, exam.evidence_found) == (None, None)


def test_a_summary_with_no_problems_has_no_commissions():
    out, _ = assess(issues_reply())

    assert out.commissions == []


def test_evidence_that_is_not_in_the_source_is_kept_and_marked():
    made_up = issue(DOSE, "contradicted", 90, "critical", "the doctor said 400 mg")
    out, _ = assess(issues_reply(made_up))

    (only,) = out.commissions
    assert only.commission_verdict == "contradicted"
    assert (only.evidence, only.evidence_found) == ("the doctor said 400 mg", False)


def test_evidence_matches_the_source_word_for_word_ignoring_punctuation():
    punctuated = issue(DOSE, "contradicted", 90, "critical", "Take Motrin, 600 mg")
    out, _ = assess(issues_reply(punctuated))

    assert out.commissions[0].evidence_found is True


def test_a_blank_evidence_counts_as_none_quoted():
    blank = issue(DOSE, "contradicted", 90, "critical", "   ")
    out, _ = assess(issues_reply(blank))

    assert (out.commissions[0].evidence, out.commissions[0].evidence_found) == (
        None,
        None,
    )


def test_a_quote_that_is_not_in_the_summary_gets_one_retry():
    invented = issue("She has a fever", "unsupported", 80, "critical")
    out, script = assess([issues_reply(invented), ISSUES])

    assert len(script.prompts["assess_support"]) == 2
    assert "quote is not in the note" in script.prompts["assess_support"][1]
    assert [i.quote for i in out.commissions] == [DOSE, EXAM]


def test_an_unusable_reply_after_the_retry_is_an_error():
    with pytest.raises(ModelFailureError, match="assess_support"):
        assess("not json")


def test_commissions_are_kept_in_the_order_listed():
    out, _ = assess(issues_reply(EXAM_ISSUE, DOSE_ISSUE))

    assert [i.id for i in out.commissions] == ["q1", "q2"]
    assert [i.quote for i in out.commissions] == [EXAM, DOSE]
