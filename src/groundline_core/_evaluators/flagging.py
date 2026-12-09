"""The flagging step every evaluator shares: flag the summary when its highest
critical confidence reaches the threshold for flagging. No model calls.

A threshold is only meaningful for the pipeline it was calibrated on, so it lives
in the pipeline config. Each evaluator subclasses `FlaggingStep` with its own highest
critical confidence and its own calibrated default threshold.
"""

from abc import abstractmethod
from typing import ClassVar

from groundline_core._core import Implementation, StageContext
from groundline_core._evaluators.models import FLAGGING_STEP, FlaggingOutput

FLAGGED_SCORE_CAP = 0.4999
"""The highest score a flagged summary can have. Evaluation tools such as deepeval
pass a score at or above their cut of 0.5, and the flagging step flags at or above
its threshold, so a summary on the threshold has to land below 0.5."""


def calculate_score(
    highest_critical_confidence: float, threshold_for_flagging: float
) -> float:
    """The highest critical confidence turned around and rescaled from 0 to 1, so
    that higher is better and a summary is flagged exactly when its score is below
    0.5. Rounded to four decimals, which can't move a score across 0.5."""
    confidence, threshold = highest_critical_confidence, threshold_for_flagging
    if confidence < threshold:
        score = 0.5 + 0.5 * (threshold - confidence) / threshold
    elif confidence >= 1:  # also keeps a threshold of 1 from dividing by zero
        score = 0.0
    else:
        score = min(0.5 * (1 - confidence) / (1 - threshold), FLAGGED_SCORE_CAP)
    return round(score, 4)


class FlaggingStep(Implementation):
    """Subclasses set `name` and `reads`, declare `threshold_for_flagging` with
    its calibrated default, and implement `highest_critical_confidence`."""

    step: ClassVar[str] = FLAGGING_STEP
    calibrated_settings: ClassVar[tuple[str, ...]] = ("threshold_for_flagging",)

    threshold_for_flagging: float

    @abstractmethod
    def highest_critical_confidence(self, ctx: StageContext) -> float:
        """The highest confidence among the summary's critical findings, as this
        evaluator defines it; 0 if there are none."""

    async def run(self, ctx: StageContext) -> FlaggingOutput:
        confidence = self.highest_critical_confidence(ctx)
        threshold = self.threshold_for_flagging
        return FlaggingOutput(
            highest_critical_confidence=confidence,
            threshold_for_flagging=threshold,
            flagged=confidence >= threshold,
            score=calculate_score(confidence, threshold),
        )
