"""Data shared by every evaluator: severity, and the decide_flag step's output.

Each evaluator keeps its own data in its own package, such as
`evaluators/omissions/models.py`. What it shares with the others lives here, so
the evaluators don't depend on each other.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict

Severity = Literal["critical", "supporting", "peripheral"]
SEVERITIES: dict[str, Severity] = {
    "critical": "critical",
    "supporting": "supporting",
    "peripheral": "peripheral",
}
"""Severity names, most important first. A dict so a reply's text can be looked
up and come back typed."""


DECIDE_FLAG_STEP = "decide_flag"
"""The step every evaluator ends with. It decides whether to flag the summary,
and its output is a `DecideFlagOutput`."""


class Frozen(BaseModel):
    """The base for evaluator data: immutable, and strict about its fields."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class DecideFlagOutput(Frozen):
    """Whether to flag the summary: the highest critical confidence, and the
    threshold for flagging it met or missed."""

    highest_critical_confidence: float
    """The highest confidence among the summary's critical findings, as each
    evaluator defines it; 0 if there are none."""
    threshold_for_flagging: float
    flagged: bool
    score: float
    """`highest_critical_confidence` turned around and rescaled from 0 to 1, for
    evaluation tools: higher is better, and the summary is flagged exactly when
    this is below 0.5. It only means something alongside the evaluator and
    threshold that produced it."""
