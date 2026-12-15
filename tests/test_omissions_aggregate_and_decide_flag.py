import json

import pytest

from groundline_core._core import EvaluatorConfigError
from groundline_core._evaluators.models import DecideFlagOutput, Severity
from groundline_core._evaluators.omissions.models import (
    AggregateCoverageOutput,
    RankedFact,
    Verdict,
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
        fact=f"Fact {id}.",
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
VERDICTS = [
    Verdict(fact_id="f3", label="partial", quote="Motrin", quote_found=True),
    Verdict(fact_id="f1", label="present", quote="not in note", quote_found=False),
    Verdict(fact_id="f2", label="absent"),
    Verdict(fact_id="f4", label="present", quote="x", quote_found=True),
]


# --- score ----------------------------------------------------------------------


def test_counts_and_headline_ratio():
    s = aggregate_coverage(FACTS, VERDICTS, None)

    assert (s.total, s.present, s.partial, s.absent) == (4, 2, 1, 1)
    assert s.missing_ratio == 0.25  # absent / total
    assert s.weighted_missing_ratio is None


def test_missing_facts_are_those_not_present_in_rank_order():
    s = aggregate_coverage(FACTS, VERDICTS, None)

    assert [(m.id, m.verdict) for m in s.missing_facts] == [
        ("f3", "partial"),
        ("f2", "absent"),
    ]
    first = s.missing_facts[0]
    assert (first.fact, first.severity, first.rank, first.quote) == (
        "Fact f3.",
        "critical",
        1,
        "Motrin",
    )


def test_quote_and_evidence_flags():
    s = aggregate_coverage(FACTS, VERDICTS, None)

    assert (s.quote_not_found, s.evidence_not_found) == (["f1"], ["f1"])


def test_weighted_ratio():
    # absent weight 2 (f2) over total 3 + 2 + 2 + 1 = 8
    assert aggregate_coverage(FACTS, VERDICTS, WEIGHTS).weighted_missing_ratio == 0.25


def test_weighted_with_ranking_off_weighs_every_fact_one():
    unranked = [fact(f.id, None, f.rank) for f in FACTS]
    s = aggregate_coverage(unranked, VERDICTS, WEIGHTS)

    assert s.weighted_missing_ratio == s.missing_ratio


def test_every_fact_needs_a_verdict():
    with pytest.raises(ValueError, match="f4"):
        aggregate_coverage(FACTS, VERDICTS[:3], None)


def test_no_facts_scores_zero():
    s = aggregate_coverage([], [], WEIGHTS)

    assert (s.total, s.missing_ratio, s.weighted_missing_ratio) == (0, 0.0, 0.0)


# --- flagging ----------------------------------------------------------------------


def test_highest_critical_confidence_uses_critical_facts_only():
    facts = [
        fact("f1", "critical", 1),
        fact("f2", "critical", 2),
        fact("f3", "supporting", 3),
    ]
    verdicts = [
        Verdict(fact_id="f1", label="partial", score=0.8),
        Verdict(fact_id="f2", label="present", score=0.1),
        Verdict(fact_id="f3", label="absent", score=0.99),
    ]
    assert highest_critical_confidence(facts, verdicts) == pytest.approx(
        0.4
    )  # partial: half weight

    verdicts[1] = Verdict(fact_id="f2", label="absent", score=0.7)
    assert highest_critical_confidence(facts, verdicts) == pytest.approx(0.7)

    only_supporting = [Verdict(fact_id="f3", label="absent", score=1.0)]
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
    assert (score.total, score.missing_facts) == (0, [])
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
