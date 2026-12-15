"""Turning an evaluation's run into what its result reports: the findings, and the
fact counts.

A finding's explanation is a fixed sentence for its type and verdict. It never
holds text from the source or summary, so it is safe to log and to show anywhere;
the details are in the finding's other fields.

The docs say when each evidence field is set, so the builders enforce it: the
model is asked to leave an evidence field empty when it doesn't apply, but a
reply that strays from that is not passed on.
"""

from groundline_core._core import EvaluatorConfig, EvaluatorConfigError, RunResult
from groundline_core._evaluators.commissions.models import (
    Commission,
    RefuteCommissionsOutput,
    ranked,
)
from groundline_core._evaluators.models import DECIDE_FLAG_STEP
from groundline_core._evaluators.omissions.models import (
    AggregateCoverageOutput,
    Omission,
    RankedFact,
    RankFactsOutput,
)
from groundline_core._result import Counts, ErrorType, Finding

DETECTION_STEPS: dict[ErrorType, tuple[str, ...]] = {
    "omissions": ("aggregate_coverage", "rank_facts"),
    "commissions": ("refute_commissions",),
}
"""The steps each kind of detection reads its findings from. Every detection also
needs the decide_flag step, which decides the flag."""

DETECTION_NAMES: dict[ErrorType, str] = {
    "omissions": "omission detection",
    "commissions": "commission detection",
}
"""What each kind of detection is called in messages."""

EXPLANATIONS = {
    ("omission", "absent"): "The summary does not record this fact.",
    ("omission", "partial"): "The summary only partly records this fact.",
    ("commission", "unsupported"): "The source does not mention this claim.",
    ("commission", "contradicted"): "The source says something different.",
}


def omission_finding(omission: Omission, fact: RankedFact) -> Finding:
    """A fact the summary leaves out or only partly records. `fact` is the same
    fact as the extract and rank steps made it, which holds its source passage.
    Only a partial fact has summary evidence: for an absent one there is nothing
    in the summary to point at."""
    if omission.omission_verdict == "present":
        raise ValueError("a fact the summary records is not a finding")
    return Finding(
        type="omission",
        severity=omission.severity,
        verdict=omission.omission_verdict,
        confidence=omission.omission_confidence,
        statement=omission.text,
        source_evidence=fact.evidence,
        summary_evidence=(
            omission.quote if omission.omission_verdict == "partial" else None
        ),
        evidence_found=fact.evidence_found,
        explanation=EXPLANATIONS["omission", omission.omission_verdict],
    )


def commission_finding(commission: Commission) -> Finding:
    """A claim in the summary that the source doesn't support. Only a contradicted
    claim has source evidence: for an unsupported one the source says nothing."""
    contradicted = commission.commission_verdict == "contradicted"
    return Finding(
        type="commission",
        severity=commission.severity,
        verdict=commission.commission_verdict,
        confidence=commission.commission_confidence,
        statement=commission.quote,
        source_evidence=commission.evidence if contradicted else None,
        summary_evidence=None,
        evidence_found=commission.evidence_found if contradicted else None,
        explanation=EXPLANATIONS["commission", commission.commission_verdict],
    )


def detects_of(config: EvaluatorConfig) -> ErrorType:
    """Which kind of detection a configuration performs, from its steps. It is an error
    when its result would have no flag, score or findings to report (no flagging
    step, or not every step one kind of detection reads its findings from), or when
    it has the steps of both kinds, since a result reports one."""
    steps = {stage.step for stage in config.stages}
    kinds: list[ErrorType] = [
        kind for kind, needed in DETECTION_STEPS.items() if steps.issuperset(needed)
    ]
    missing: list[str] = []
    if DECIDE_FLAG_STEP not in steps:
        missing.append(f"the {DECIDE_FLAG_STEP} step")
    partial_detections: dict[ErrorType, list[str]] = {
        kind: [step for step in needed if step not in steps]
        for kind, needed in DETECTION_STEPS.items()
        if steps.intersection(needed)
    }
    if not kinds and len(partial_detections) == 1:
        kind, absent = next(iter(partial_detections.items()))
        plural = "s" if len(absent) > 1 else ""
        missing.append(
            f"the {DETECTION_NAMES[kind]}'s {' and '.join(absent)} step{plural}"
        )
    elif not kinds:
        missing.append(
            "the steps of a detection: aggregate_coverage and rank_facts (omissions), "
            "or refute_commissions (commissions)"
        )
    if missing:
        raise EvaluatorConfigError(
            [
                f"evaluator configuration '{config.name}' doesn't make a complete "
                "detection, so it has no result to report: it needs "
                f"{' and '.join(missing)}"
            ]
        )
    if len(kinds) > 1:
        raise EvaluatorConfigError(
            [
                f"evaluator configuration '{config.name}' has the steps of both kinds "
                "of detection, but a result reports one: run omissions and "
                "commissions separately"
            ]
        )
    return kinds[0]


def findings_and_counts(
    run: RunResult, detects: ErrorType
) -> tuple[list[Finding], Counts | None]:
    """What the evaluation found, most important first, and for omission detection how
    many of the source's facts the summary records."""
    if detects == "omissions":
        coverage = run.output("aggregate_coverage", AggregateCoverageOutput)
        facts = {f.id: f for f in run.output("rank_facts", RankFactsOutput).facts}
        findings = [omission_finding(m, facts[m.id]) for m in coverage.omissions]
        counts = Counts(
            total=coverage.total,
            present=coverage.present,
            partial=coverage.partial,
            absent=coverage.absent,
        )
        return findings, counts
    # The commissions still flagged after refute; quick switches refute off.
    found = run.output("refute_commissions", RefuteCommissionsOutput)
    return [commission_finding(c) for c in ranked(found.commissions)], None
