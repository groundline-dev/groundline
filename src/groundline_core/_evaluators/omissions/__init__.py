"""Omission detection: which facts a summary leaves out, and how much each matters.

Steps, in order: extract_facts → rank_facts → assess_coverage → refute_omissions →
aggregate_coverage → decide_flag.
"""

from pydantic import BaseModel

from groundline_core._core import Registry, Technique
from groundline_core._evaluators import define_shared_steps
from groundline_core._evaluators.omissions.models import (
    AggregateCoverageOutput,
    AssessCoverageOutput,
    ExtractFactsOutput,
    RankFactsOutput,
    RefuteOmissionsOutput,
)
from groundline_core._evaluators.omissions.stages import (
    AggregateCoverageStandard,
    AssessCoverageStandard,
    DecideFlagOmissions,
    ExtractFactsStandard,
    RankFactsStandard,
    RefuteOmissionsStandard,
)

STEPS: dict[str, type[BaseModel]] = {
    "extract_facts": ExtractFactsOutput,
    "rank_facts": RankFactsOutput,
    "assess_coverage": AssessCoverageOutput,
    "refute_omissions": RefuteOmissionsOutput,
    "aggregate_coverage": AggregateCoverageOutput,
}
"""The steps this evaluator defines. `decide_flag` is shared with the commission
evaluator, so `define_shared_steps` defines it."""

TECHNIQUES: list[type[Technique]] = [
    ExtractFactsStandard,
    RankFactsStandard,
    AssessCoverageStandard,
    RefuteOmissionsStandard,
    AggregateCoverageStandard,
    DecideFlagOmissions,
]


def register_omissions(registry: Registry) -> None:
    """Define the omission steps and register their techniques."""
    define_shared_steps(registry)
    for step, output_type in STEPS.items():
        registry.define_step(step, output_type)
    for technique in TECHNIQUES:
        registry.register(technique)
