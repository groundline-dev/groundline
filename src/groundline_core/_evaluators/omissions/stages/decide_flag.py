"""Decide flag: decide whether to flag the summary. No model calls.

The highest critical confidence is the highest omission confidence among critical
facts still flagged after refute, with partials at half weight; 0 if there are
none. The summary is flagged when it reaches the threshold for flagging.

A threshold is only meaningful for the evaluator configuration it was calibrated
on, so it lives there. The all-Opus evaluator's threshold, 0.90, was fixed in
advance on calibration data.
"""

from typing import ClassVar

from groundline_core._core import StageContext
from groundline_core._evaluators.decide_flag import DecideFlagStep
from groundline_core._evaluators.omissions.models import (
    CoverageAssessment,
    RankedFact,
    RankFactsOutput,
    RefuteOmissionsOutput,
)

PARTIAL_WEIGHT = 0.5


class DecideFlagOmissions(DecideFlagStep):
    name: ClassVar[str] = "decide_flag.omissions"
    reads: ClassVar[tuple[str, ...]] = ("rank_facts", "refute_omissions")

    threshold_for_flagging: float = 0.90
    """The highest critical confidence at or above which the summary is flagged.
    Only meaningful for the evaluator configuration it was calibrated on."""

    def highest_critical_confidence(self, ctx: StageContext) -> float:
        return highest_critical_confidence(
            ctx.output("rank_facts", RankFactsOutput).facts,
            ctx.output("refute_omissions", RefuteOmissionsOutput).assessments,
        )


def highest_critical_confidence(
    facts: list[RankedFact], assessments: list[CoverageAssessment]
) -> float:
    critical = {f.id for f in facts if f.severity == "critical"}
    best = 0.0
    for a in assessments:
        if a.fact_id not in critical or a.omission_verdict == "present":
            continue
        p = 1.0 if a.omission_confidence is None else a.omission_confidence
        best = max(best, p if a.omission_verdict == "absent" else PARTIAL_WEIGHT * p)
    return best
