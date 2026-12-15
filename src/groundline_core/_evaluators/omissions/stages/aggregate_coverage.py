"""Aggregate coverage: turn the final verdicts into counts and ratios. No model calls.

The headline ratio is absent facts over all facts; partials are counted
separately. The weighted ratio weighs each fact by its severity (facts without a
severity, when ranking is off, weigh 1).
"""

from typing import ClassVar

from groundline_core._core import StageContext, Technique
from groundline_core._evaluators.models import Severity
from groundline_core._evaluators.omissions.models import (
    AggregateCoverageOutput,
    MissingFact,
    RankedFact,
    RankFactsOutput,
    RefuteOmissionsOutput,
    Verdict,
)


class AggregateCoverageStandard(Technique):
    name: ClassVar[str] = "aggregate_coverage.standard"
    step: ClassVar[str] = "aggregate_coverage"
    reads: ClassVar[tuple[str, ...]] = ("rank_facts", "refute_omissions")

    weighted: bool = True
    """Whether to also report the severity-weighted missing ratio."""
    weights: dict[Severity, int] = {"critical": 3, "supporting": 2, "peripheral": 1}
    """How much a fact of each severity counts in the weighted ratio."""

    async def run(self, ctx: StageContext) -> AggregateCoverageOutput:
        return aggregate_coverage(
            ctx.output("rank_facts", RankFactsOutput).facts,
            ctx.output("refute_omissions", RefuteOmissionsOutput).verdicts,
            self.weights if self.weighted else None,
        )


def aggregate_coverage(
    facts: list[RankedFact],
    verdicts: list[Verdict],
    weights: dict[Severity, int] | None,
) -> AggregateCoverageOutput:
    by_id = {v.fact_id: v for v in verdicts}
    unchecked = [f.id for f in facts if f.id not in by_id]
    if unchecked:
        raise ValueError(f"no verdict for {', '.join(unchecked)}")

    labels = [by_id[f.id].label for f in facts]
    total = len(facts)
    weighted_ratio = None
    if weights is not None:
        weight = {f.id: weights[f.severity] if f.severity else 1 for f in facts}
        absent_weight = sum(
            weight[f.id] for f in facts if by_id[f.id].label == "absent"
        )
        weighted_ratio = _ratio(absent_weight, sum(weight.values()))

    return AggregateCoverageOutput(
        total=total,
        present=labels.count("present"),
        partial=labels.count("partial"),
        absent=labels.count("absent"),
        missing_ratio=_ratio(labels.count("absent"), total),
        weighted_missing_ratio=weighted_ratio,
        missing_facts=[
            MissingFact(
                id=f.id,
                fact=f.fact,
                severity=f.severity,
                rank=f.rank,
                verdict=by_id[f.id].label,
                quote=by_id[f.id].quote,
                score=by_id[f.id].score,
            )
            for f in sorted(facts, key=lambda f: f.rank)
            if by_id[f.id].label != "present"
        ],
        quote_not_found=[f.id for f in facts if by_id[f.id].quote_found is False],
        evidence_not_found=[f.id for f in facts if f.evidence_found is False],
    )


def _ratio(part: float, whole: float) -> float:
    return round(part / whole, 4) if whole else 0.0
