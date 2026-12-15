"""Commissions flagging: decide whether to flag the summary. No model calls.

The highest critical confidence is the highest unsupported confidence among the
critical commissions still flagged after refute; 0 if there are none. The summary
is flagged when it reaches the threshold for flagging.

A threshold is only meaningful for the evaluator configuration it was calibrated
on, so it lives there. The quick evaluator's threshold, 0.85, was fixed in
advance on development pairs.
"""

from typing import ClassVar

from groundline_core._core import StageContext
from groundline_core._evaluators.commissions.models import (
    Commission,
    CommissionsRefuteOutput,
)
from groundline_core._evaluators.flagging import FlaggingStep


class FlaggingCriticalUnsupportedMax(FlaggingStep):
    name: ClassVar[str] = "flagging.critical_unsupported_max"
    reads: ClassVar[tuple[str, ...]] = ("commissions_refute",)

    threshold_for_flagging: float = 0.85
    """The highest critical confidence at or above which the summary is flagged.
    Only meaningful for the evaluator configuration it was calibrated on."""

    def highest_critical_confidence(self, ctx: StageContext) -> float:
        return highest_critical_confidence(
            ctx.output("commissions_refute", CommissionsRefuteOutput).commissions
        )


def highest_critical_confidence(commissions: list[Commission]) -> float:
    return max(
        (c.unsupported_confidence for c in commissions if c.severity == "critical"),
        default=0.0,
    )
