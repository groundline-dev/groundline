"""Evaluators: each detects one kind of error in a summary against its source."""

from groundline_core._core import Registry
from groundline_core._evaluators.models import DECIDE_FLAG_STEP, DecideFlagOutput


def define_shared_steps(registry: Registry) -> None:
    """Define the steps every evaluator uses, if they aren't defined yet.

    Each evaluator's `register_*` function calls this, so evaluators can be
    registered in any order, or alone."""
    if DECIDE_FLAG_STEP not in registry.steps():
        registry.define_step(DECIDE_FLAG_STEP, DecideFlagOutput)
