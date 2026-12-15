"""Omission detection: which facts a summary leaves out, and how much each matters.

Steps, in order: extract → rank → assess_coverage → refute → score → flagging.
"""

from pydantic import BaseModel

from groundline_core._core import Registry, Technique
from groundline_core._evaluators import define_shared_steps
from groundline_core._evaluators.omissions.models import (
    AssessCoverageOutput,
    ExtractOutput,
    RankOutput,
    RefuteOutput,
    ScoreOutput,
)
from groundline_core._evaluators.omissions.stages import (
    AssessCoverageLLMBatch,
    ExtractLLM,
    FlaggingCriticalMax,
    RankLLM,
    RefuteLLM,
    ScoreBasic,
)

STEPS: dict[str, type[BaseModel]] = {
    "extract": ExtractOutput,
    "rank": RankOutput,
    "assess_coverage": AssessCoverageOutput,
    "refute": RefuteOutput,
    "score": ScoreOutput,
}
"""The steps this evaluator defines. `flagging` is shared with the commission
evaluator, so `define_shared_steps` defines it."""

TECHNIQUES: list[type[Technique]] = [
    ExtractLLM,
    RankLLM,
    AssessCoverageLLMBatch,
    RefuteLLM,
    ScoreBasic,
    FlaggingCriticalMax,
]


def register_omissions(registry: Registry) -> None:
    """Define the omission steps and register their techniques."""
    define_shared_steps(registry)
    for step, output_type in STEPS.items():
        registry.define_step(step, output_type)
    for technique in TECHNIQUES:
        registry.register(technique)
