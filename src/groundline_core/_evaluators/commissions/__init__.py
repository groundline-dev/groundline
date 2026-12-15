"""Commission detection: which claims in a summary the source doesn't support.

Steps, in order: extract_claims → assess_support → refute_commissions →
decide_flag. Only the lean evaluator uses extract_claims: its
`assess_support.judge_each_claim` judges the listed claims, where
`assess_support.list_unsupported` finds commissions in one call. The decide_flag step is
shared with omission detection; this evaluator supplies its own technique.
"""

from pydantic import BaseModel

from groundline_core._core import Registry, Technique
from groundline_core._evaluators import define_shared_steps
from groundline_core._evaluators.commissions.models import (
    AssessSupportOutput,
    ExtractClaimsOutput,
    RefuteCommissionsOutput,
)
from groundline_core._evaluators.commissions.stages import (
    AssessSupportJudgeEachClaim,
    AssessSupportListUnsupported,
    DecideFlagCommissions,
    ExtractClaimsStandard,
    RefuteCommissionsAllFlagged,
    RefuteCommissionsCriticalOnly,
)

STEPS: dict[str, type[BaseModel]] = {
    "extract_claims": ExtractClaimsOutput,
    "assess_support": AssessSupportOutput,
    "refute_commissions": RefuteCommissionsOutput,
}
"""The steps this evaluator defines. `decide_flag` is shared with the omission
evaluator, so `define_shared_steps` defines it."""

TECHNIQUES: list[type[Technique]] = [
    ExtractClaimsStandard,
    AssessSupportListUnsupported,
    AssessSupportJudgeEachClaim,
    RefuteCommissionsCriticalOnly,
    RefuteCommissionsAllFlagged,
    DecideFlagCommissions,
]


def register_commissions(registry: Registry) -> None:
    """Define the commission steps and register their techniques."""
    define_shared_steps(registry)
    for step, output_type in STEPS.items():
        registry.define_step(step, output_type)
    for technique in TECHNIQUES:
        registry.register(technique)
