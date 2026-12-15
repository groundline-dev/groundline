import json

import pytest

from groundline_core._core import EvaluatorConfigError
from groundline_core._evaluators.models import DecideFlagOutput, Severity
from groundline_core._evaluators.omissions.models import (
    AggregateCoverageOutput,
    CoverageAssessment,
    RankedFact,
)
from groundline_core._evaluators.omissions.stages.aggregate_coverage import (
    aggregate_coverage,
)
from groundline_core._evaluators.omissions.stages.decide_flag import (
    highest_critical_confidence,
)
from tests.omission_helpers import (
    ALL_STAGES,
    EXTRACTED,
    FLAGGING,
    RANKED,
    Script,
    assess_coverage_reply,
    refute_reply,
    run,
)

WEIGHTS: dict[Severity, int] = {"critical": 3, "supporting": 2, "peripheral": 1}


def fact(id: str, severity: Severity | None, rank: int, found: bool = True):
    return RankedFact(
        id=id,
        text=f"Fact {id}.",
        evidence="e",
        evidence_found=found,
        severity=severity,
        rank=rank,
    )


FACTS = [
    fact("f3", "critical", 1),
    fact("f1", "supporting", 2, found=False),
    fact("f2", "supporting", 3),
    fact("f4", "peripheral", 4),
]
ASSESSMENTS = [
    CoverageAssessment(
        fact_id="f3", omission_verdict="partial", quote="Motrin", quote_found=True
    ),
    CoverageAssessment(
        fact_id="f1", omission_verdict="present", quote="not in note", quote_found=False
    ),
    CoverageAssessment(fact_id="f2", omission_verdict="absent"),
    CoverageAssessment(
        fact_id="f4", omission_verdict="present", quote="x", quote_found=True
    ),
]


# --- score ----------------------------------------------------------------------


def test_counts_and_headline_ratio():
    s = aggregate_coverage(FACTS, ASSESSMENTS, None)

    assert (s.total, s.present, s.partial, s.absent) == (4, 2, 1, 1)
    assert s.absent_ratio == 0.25  # absent / total
    assert s.weighted_absent_ratio is None


def test_missing_facts_are_those_not_present_in_rank_order():
    s = aggregate_coverage(FACTS, ASSESSMENTS, None)

    assert [(m.id, m.omission_verdict) for m in s.omissions] == [
        ("f3", "partial"),
        ("f2", "absent"),
    ]
    first = s.omissions[0]
    assert (first.text, first.severity, first.rank, first.quote) == (
        "Fact f3.",
        "critical",
        1,
        "Motrin",
    )


def test_quote_and_evidence_flags():
    s = aggregate_coverage(FACTS, ASSESSMENTS, None)

    assert (s.quote_not_found, s.evidence_not_found) == (["f1"], ["f1"])


def test_weighted_ratio():
    # absent weight 2 (f2) over total 3 + 2 + 2 + 1 = 8
    assert aggregate_coverage(FACTS, ASSESSMENTS, WEIGHTS).weighted_absent_ratio == 0.25


def test_weighted_with_ranking_off_weighs_every_fact_one():
    unranked = [fact(f.id, None, f.rank) for f in FACTS]
    s = aggregate_coverage(unranked, ASSESSMENTS, WEIGHTS)

    assert s.weighted_absent_ratio == s.absent_ratio


def test_every_fact_needs_an_assessment():
    with pytest.raises(ValueError, match="f4"):
        aggregate_coverage(FACTS, ASSESSMENTS[:3], None)


def test_no_facts_scores_zero():
    s = aggregate_coverage([], [], WEIGHTS)

    assert (s.total, s.absent_ratio, s.weighted_absent_ratio) == (0, 0.0, 0.0)


# --- flagging ----------------------------------------------------------------------


def test_highest_critical_confidence_uses_critical_facts_only():
    facts = [
        fact("f1", "critical", 1),
        fact("f2", "critical", 2),
        fact("f3", "supporting", 3),
    ]
    assessments = [
        CoverageAssessment(
            fact_id="f1", omission_verdict="partial", omission_confidence=0.8
        ),
        CoverageAssessment(
            fact_id="f2", omission_verdict="present", omission_confidence=0.1
        ),
        CoverageAssessment(
            fact_id="f3", omission_verdict="absent", omission_confidence=0.99
        ),
    ]
    assert highest_critical_confidence(facts, assessments) == pytest.approx(
        0.4
    )  # partial: half weight

    assessments[1] = CoverageAssessment(
        fact_id="f2", omission_verdict="absent", omission_confidence=0.7
    )
    assert highest_critical_confidence(facts, assessments) == pytest.approx(0.7)

    only_supporting = [
        CoverageAssessment(
            fact_id="f3", omission_verdict="absent", omission_confidence=1.0
        )
    ]
    assert highest_critical_confidence(facts, only_supporting) == 0.0


# --- the whole pipeline ------------------------------------------------------------


def run_all(
    check: str, refute: str | None = None
) -> tuple[AggregateCoverageOutput, DecideFlagOutput]:
    script = Script(
        extract_facts=EXTRACTED,
        rank_facts=RANKED,
        assess_coverage=check,
        refute_omissions=refute or refute_reply(("f1", "no", None), ("f2", "no", None)),
    )
    result, _ = run(ALL_STAGES, script)
    return result.output("aggregate_coverage", AggregateCoverageOutput), result.output(
        "decide_flag", DecideFlagOutput
    )


def test_pipeline_flags_a_confidently_missing_critical_fact():
    # f3 is the critical fact. The check says it's absent at 95% confidence and
    # refute doesn't find it, so it reaches the omission check's threshold of 0.90.
    check = json.loads(assess_coverage_reply({"f3": 95}))
    check["facts"][0].update(verdict="absent", quote=None)
    refute = refute_reply(("f3", "no", None), ("f1", "no", None), ("f2", "no", None))

    score, flagging = run_all(json.dumps(check), refute)

    assert (score.total, score.absent) == (3, 2)
    assert (
        flagging.highest_critical_confidence,
        flagging.threshold_for_flagging,
        flagging.flagged,
    ) == (
        0.95,
        0.90,
        True,
    )


def test_pipeline_does_not_flag_when_critical_facts_are_present():
    _, flagging = run_all(assess_coverage_reply())

    assert (flagging.highest_critical_confidence, flagging.flagged) == (0.0, False)


def test_a_source_with_no_facts_finishes_without_further_model_calls():
    result, _ = run(ALL_STAGES, Script(extract_facts=json.dumps({"facts": []})))

    score = result.output("aggregate_coverage", AggregateCoverageOutput)
    flagging = result.output("decide_flag", DecideFlagOutput)
    assert (score.total, score.omissions) == (0, [])
    assert (flagging.highest_critical_confidence, flagging.flagged, flagging.score) == (
        0.0,
        False,
        1.0,
    )
    assert [c.step for c in result.calls] == ["extract_facts"]


@pytest.mark.parametrize("setting", [{"level": "strict"}, {"thresholds": {}}])
def test_the_old_threshold_level_settings_are_rejected(setting: dict[str, object]):
    stages = ALL_STAGES[:-1] + [{**FLAGGING, "settings": setting}]

    with pytest.raises(EvaluatorConfigError, match=next(iter(setting))):
        run(stages, Script())
