import json

import pytest

from groundline_core._core import EvaluatorConfigError
from groundline_core._evaluators.commissions.models import Commission
from groundline_core._evaluators.commissions.stages.decide_flag import (
    highest_critical_confidence,
)
from groundline_core._evaluators.models import DecideFlagOutput
from tests.commissions_helpers import (
    ALL_STAGES,
    CHECK,
    DOSE,
    EXAM_ISSUE,
    FLAGGING,
    ISSUES,
    REFUTE,
    Script,
    issue,
    issues_reply,
    run,
    support_reply,
)


def found(id: str, severity: str, confidence: float) -> Commission:
    return Commission.model_validate(
        {
            "id": id,
            "quote": "q",
            "commission_verdict": "unsupported",
            "commission_confidence": confidence,
            "severity": severity,
        }
    )


def flag(check: str) -> DecideFlagOutput:
    result, _ = run(ALL_STAGES, Script(assess_support=check))
    return result.output("decide_flag", DecideFlagOutput)


# --- the highest critical confidence ----------------------------------------------


def test_the_highest_critical_confidence_ignores_other_severities():
    commissions = [
        found("q1", "critical", 0.6),
        found("q2", "critical", 0.9),
        found("q3", "supporting", 0.99),
    ]

    assert highest_critical_confidence(commissions) == 0.9


def test_only_critical_commissions_count():
    assert highest_critical_confidence([found("q1", "supporting", 1.0)]) == 0.0
    assert highest_critical_confidence([found("q1", "peripheral", 1.0)]) == 0.0


def test_no_commissions_means_a_confidence_of_zero():
    assert highest_critical_confidence([]) == 0.0


def test_a_contradicted_claim_counts_the_same_as_an_unsupported_one():
    contradicted = found("q1", "critical", 0.8).model_copy(
        update={"commission_verdict": "contradicted"}
    )

    assert highest_critical_confidence([contradicted]) == highest_critical_confidence(
        [found("q1", "critical", 0.8)]
    )


# --- the threshold -------------------------------------------------------------------


def test_the_evaluator_flags_at_0_85():
    out = flag(ISSUES)

    assert (
        out.highest_critical_confidence,
        out.threshold_for_flagging,
        out.flagged,
    ) == (
        0.95,
        0.85,
        True,
    )


def test_a_summary_with_only_a_non_critical_commission_is_not_flagged():
    out = flag(issues_reply(EXAM_ISSUE))

    assert (out.highest_critical_confidence, out.flagged) == (0.0, False)


def test_a_summary_with_no_commissions_is_not_flagged():
    assert flag(issues_reply()).flagged is False


@pytest.mark.parametrize("confidence,flagged", [(84, False), (85, True), (86, True)])
def test_the_summary_is_flagged_at_the_threshold_and_above(
    confidence: int, flagged: bool
):
    out = flag(issues_reply(issue(DOSE, "unsupported", confidence, "critical")))

    assert out.flagged is flagged


def test_a_cleared_critical_commission_no_longer_flags_the_summary():
    script = Script(
        assess_support=ISSUES,
        refute_commissions=support_reply(
            ("q1", True, "take motrin 600 mg every 6 hours")
        ),
    )
    result, _ = run([CHECK, REFUTE, FLAGGING], script)

    out = result.output("decide_flag", DecideFlagOutput)
    assert (out.highest_critical_confidence, out.flagged) == (0.0, False)


def test_a_flag_refute_cannot_clear_still_flags_the_summary():
    script = Script(
        assess_support=ISSUES,
        refute_commissions=support_reply(("q1", False, None)),
    )
    result, _ = run([CHECK, REFUTE, FLAGGING], script)

    assert result.output("decide_flag", DecideFlagOutput).flagged is True


def test_the_threshold_for_flagging_can_be_changed():
    settings = {"threshold_for_flagging": 0.99}
    result, _ = run(
        ALL_STAGES[:-1] + [{**FLAGGING, "settings": settings}],
        Script(assess_support=ISSUES),
    )

    out = result.output("decide_flag", DecideFlagOutput)
    assert (out.threshold_for_flagging, out.flagged) == (0.99, False)


def test_the_old_alarm_step_name_is_rejected_before_any_call():
    old = {"step": "alarm", "technique": "alarm.critical_unsupported_max"}

    with pytest.raises(EvaluatorConfigError, match="alarm"):
        run(ALL_STAGES[:-1] + [old], Script())


def test_the_decide_flag_step_needs_the_refute_step_before_it():
    with pytest.raises(EvaluatorConfigError, match="reads 'refute_commissions'"):
        run([CHECK, FLAGGING], Script(assess_support=ISSUES))


def test_the_flagging_output_survives_json():
    out = flag(ISSUES)

    assert DecideFlagOutput.model_validate(json.loads(out.model_dump_json())) == out
