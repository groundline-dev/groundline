"""The omission check: which facts a summary leaves out, and how much each matters.

Steps, in order: extract → rank → check → refute → score → flagging.
"""

from pydantic import BaseModel

from groundline_core._core import Implementation, Registry
from groundline_core._evaluators import define_shared_steps
from groundline_core._evaluators.omissions.models import (
    CheckOutput,
    ExtractOutput,
    RankOutput,
    RefuteOutput,
    ScoreOutput,
)
from groundline_core._evaluators.omissions.stages import (
    CheckLLMBatch,
    ExtractLLM,
    FlaggingCriticalMax,
    RankLLM,
    RefuteLLM,
    ScoreBasic,
)

STEPS: dict[str, type[BaseModel]] = {
    "extract": ExtractOutput,
    "rank": RankOutput,
    "check": CheckOutput,
    "refute": RefuteOutput,
    "score": ScoreOutput,
}
"""The steps this check defines. `flagging` is shared with the commission check, so
`define_shared_steps` defines it."""

IMPLEMENTATIONS: list[type[Implementation]] = [
    ExtractLLM,
    RankLLM,
    CheckLLMBatch,
    RefuteLLM,
    ScoreBasic,
    FlaggingCriticalMax,
]


def register_omissions(registry: Registry) -> None:
    """Define the omission steps and register their implementations."""
    define_shared_steps(registry)
    for step, output_type in STEPS.items():
        registry.define_step(step, output_type)
    for implementation in IMPLEMENTATIONS:
        registry.register(implementation)
