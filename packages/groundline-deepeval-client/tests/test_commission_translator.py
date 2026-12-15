"""The translator's commission outcome: DeepEval's pass or fail, score and
reason for a commission result."""

from groundline_deepeval_client._adapter import (
    Commission,
    CommissionEvaluationResult,
    CommissionVerdict,
    Severity,
)
from groundline_deepeval_client._translator import Outcome, commission_outcome_from


def commission(
    claim: str,
    severity: Severity | None = "critical",
    commission_verdict: CommissionVerdict = "contradicted",
) -> Commission:
    return Commission(
        claim=claim, severity=severity, commission_verdict=commission_verdict
    )


def result(
    *commissions: Commission, flagged: bool, score: float
) -> CommissionEvaluationResult:
    return CommissionEvaluationResult(
        flagged=flagged,
        score=score,
        commissions=list(commissions),
        pipeline="commission_quick",
        disclaimer="The disclaimer.",
    )


def test_a_flagged_result_fails_and_lists_each_claim_with_the_needs_a_look_note():
    outcome = commission_outcome_from(
        result(
            commission("Motrin 800 mg every 6 hours for a week"),
            commission("The patient has a fever", "supporting", "unsupported"),
            flagged=True,
            score=0.1667,
        )
    )

    assert outcome == Outcome(
        success=False,
        score=0.1667,
        reason=(
            "The commission_quick evaluator couldn't find 2 claims in the "
            "source, most important first:\n"
            '1. (critical, contradicted) "Motrin 800 mg every 6 hours for a week"\n'
            '2. (supporting, unsupported) "The patient has a fever"\n'
            "A flag means the summary needs a look, not that a statement is wrong."
        ),
    )


def test_a_passing_result_still_lists_its_claims_without_the_note():
    # Only critical claims count toward flagging, so a summary can pass with
    # claims the evaluator couldn't find in the source.
    outcome = commission_outcome_from(
        result(
            commission("Seen on Tuesday", "peripheral", "unsupported"),
            flagged=False,
            score=1.0,
        )
    )

    assert outcome == Outcome(
        success=True,
        score=1.0,
        reason=(
            "The commission_quick evaluator couldn't find 1 claim in the "
            "source, most important first:\n"
            '1. (peripheral, unsupported) "Seen on Tuesday"'
        ),
    )


def test_a_result_with_no_claims_says_there_are_none_to_check():
    outcome = commission_outcome_from(result(flagged=False, score=1.0))

    assert outcome == Outcome(
        success=True,
        score=1.0,
        reason="The commission_quick evaluator listed no claims to check.",
    )


def test_a_claim_without_a_severity_is_shown_as_ungraded():
    outcome = commission_outcome_from(
        result(commission("Claim A.", None, "unsupported"), flagged=False, score=1.0)
    )

    assert '1. (ungraded, unsupported) "Claim A."' in outcome.reason, outcome.reason


def test_each_claim_stays_on_its_own_line_when_it_spans_lines():
    # A line break inside a claim would look like the start of another one.
    outcome = commission_outcome_from(
        result(commission("Motrin 800 mg\n  every 6 hours"), flagged=False, score=1.0)
    )

    assert outcome.reason.splitlines()[1:] == [
        '1. (critical, contradicted) "Motrin 800 mg every 6 hours"'
    ]


def test_characters_deepeval_misreads_are_replaced_in_each_claim():
    # DeepEval's table drops "[per chart]", "[/day]" stops the run with an
    # error, and "|" ends the reason's cell in DeepEval's Markdown export.
    outcome = commission_outcome_from(
        result(
            commission("Ibuprofen 400 mg [per chart] 3 times [/day] | as needed"),
            flagged=True,
            score=0.2,
        )
    )
    assert "Ibuprofen 400 mg (per chart) 3 times (/day) / as needed" in outcome.reason
    assert not {"[", "]", "|"} & set(outcome.reason), outcome.reason
