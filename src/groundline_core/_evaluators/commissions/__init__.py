"""Commission detection: which claims in a summary the source doesn't support.

Steps, in order: commissions_claims → assess_support → commissions_refute →
flagging. Only the lean evaluator uses commissions_claims: its
`assess_support.llm_support` judges the listed claims, where
`assess_support.llm_quick` finds commissions in one call. The flagging step is
shared with omission detection; this evaluator supplies its own implementation.
"""

from pydantic import BaseModel

from groundline_core._core import Implementation, Registry
from groundline_core._evaluators import define_shared_steps
from groundline_core._evaluators.commissions.models import (
    AssessSupportOutput,
    CommissionsClaimsOutput,
    CommissionsRefuteOutput,
)
from groundline_core._evaluators.commissions.stages import (
    AssessSupportLLMQuick,
    AssessSupportLLMSupport,
    CommissionsClaimsLLM,
    CommissionsRefuteLLM,
    CommissionsRefuteLLMFlagged,
    FlaggingCriticalUnsupportedMax,
)

STEPS: dict[str, type[BaseModel]] = {
    "commissions_claims": CommissionsClaimsOutput,
    "assess_support": AssessSupportOutput,
    "commissions_refute": CommissionsRefuteOutput,
}
"""The steps this evaluator defines. `flagging` is shared with the omission
evaluator, so `define_shared_steps` defines it."""

IMPLEMENTATIONS: list[type[Implementation]] = [
    CommissionsClaimsLLM,
    AssessSupportLLMQuick,
    AssessSupportLLMSupport,
    CommissionsRefuteLLM,
    CommissionsRefuteLLMFlagged,
    FlaggingCriticalUnsupportedMax,
]


def register_commissions(registry: Registry) -> None:
    """Define the commission steps and register their implementations."""
    define_shared_steps(registry)
    for step, output_type in STEPS.items():
        registry.define_step(step, output_type)
    for implementation in IMPLEMENTATIONS:
        registry.register(implementation)
