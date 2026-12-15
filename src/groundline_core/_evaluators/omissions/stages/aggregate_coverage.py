"""Aggregate coverage: turn the final assessments into counts and ratios. No model
calls.

The headline ratio is absent facts over all facts; partials are counted
separately. The weighted ratio weighs each fact by its severity (facts without a
severity, when ranking is off, weigh 1).
"""

from typing import ClassVar

from groundline_core._core import StageContext, Technique
from groundline_core._evaluators.models import Severity
from groundline_core._evaluators.omissions.models import (
    AggregateCoverageOutput,
    CoverageAssessment,
    Omission,
    RankedFact,
    RankFactsOutput,
    RefuteOmissionsOutput,
)


class AggregateCoverageStandard(Technique):
    name: ClassVar[str] = "aggregate_coverage.standard"
    step: ClassVar[str] = "aggregate_coverage"
    reads: ClassVar[tuple[str, ...]] = ("rank_facts", "refute_omissions")

    weighted: bool = True
    """Whether to also report the severity-weighted absent ratio."""
    weights: dict[Severity, int] = {"critical": 3, "supporting": 2, "peripheral": 1}
    """How much a fact of each severity counts in the weighted ratio."""

    async def run(self, ctx: StageContext) -> AggregateCoverageOutput:
        return aggregate_coverage(
            ctx.output("rank_facts", RankFactsOutput).facts,
            ctx.output("refute_omissions", RefuteOmissionsOutput).assessments,
            self.weights if self.weighted else None,
        )


def aggregate_coverage(
    facts: list[RankedFact],
    assessments: list[CoverageAssessment],
    weights: dict[Severity, int] | None,
) -> AggregateCoverageOutput:
    by_id = {a.fact_id: a for a in assessments}
    unchecked = [f.id for f in facts if f.id not in by_id]
    if unchecked:
        raise ValueError(f"no assessment for {', '.join(unchecked)}")

    verdicts = [by_id[f.id].omission_verdict for f in facts]
    total = len(facts)
    weighted_ratio = None
    if weights is not None:
        weight = {f.id: weights[f.severity] if f.severity else 1 for f in facts}
        absent_weight = sum(
            weight[f.id] for f in facts if by_id[f.id].omission_verdict == "absent"
        )
        weighted_ratio = _ratio(absent_weight, sum(weight.values()))

    return AggregateCoverageOutput(
        total=total,
        present=verdicts.count("present"),
        partial=verdicts.count("partial"),
        absent=verdicts.count("absent"),
        absent_ratio=_ratio(verdicts.count("absent"), total),
        weighted_absent_ratio=weighted_ratio,
        omissions=[
            Omission(
                id=f.id,
                text=f.text,
                severity=f.severity,
                rank=f.rank,
                omission_verdict=by_id[f.id].omission_verdict,
                quote=by_id[f.id].quote,
                omission_confidence=by_id[f.id].omission_confidence,
            )
            for f in sorted(facts, key=lambda f: f.rank)
            if by_id[f.id].omission_verdict != "present"
        ],
        quote_not_found=[f.id for f in facts if by_id[f.id].quote_found is False],
        evidence_not_found=[f.id for f in facts if f.evidence_found is False],
    )


def _ratio(part: float, whole: float) -> float:
    return round(part / whole, 4) if whole else 0.0
