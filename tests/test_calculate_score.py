"""The score: the highest critical confidence turned around and rescaled so that
higher is better. A summary is flagged below 0.5; 0.5 and up is not flagged.
The worked examples are from the omission pipeline's DeepEval scoring notes."""

import asyncio
import math
from typing import ClassVar, cast

import pytest

from groundline_core import builtin_evaluators, load_builtin_config
from groundline_core._core import StageContext
from groundline_core._evaluators.decide_flag import DecideFlagStep, calculate_score
from groundline_core._evaluators.models import DecideFlagOutput
from tests import commissions_helpers as commissions
from tests import omission_helpers as omissions

SHIPPED_THRESHOLDS = sorted(
    {
        stage.settings["threshold_for_flagging"]
        for name in builtin_evaluators()
        for stage in load_builtin_config(name).stages
        if stage.step == "decide_flag"
    }
)


class FixedDecideFlag(DecideFlagStep):
    """A real decide_flag step whose highest critical confidence is given rather than
    calculated."""

    name: ClassVar[str] = "decide_flag.fixed"
    reads: ClassVar[tuple[str, ...]] = ()

    fixed_confidence: float

    def highest_critical_confidence(self, ctx: StageContext) -> float:
        return self.fixed_confidence


def outcome(confidence: float, threshold: float) -> DecideFlagOutput:
    stage = FixedDecideFlag(
        fixed_confidence=confidence, threshold_for_flagging=threshold
    )
    return asyncio.run(stage.run(cast(StageContext, None)))


# --- the formula ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("confidence", "threshold", "expected"),
    [
        (0.0, 0.90, 1.0),
        (0.425, 0.90, 0.7639),  # the handoff's "moderate is score threshold 0.764"
        (0.475, 0.90, 0.7361),
        (0.90, 0.90, 0.4999),
        (0.95, 0.90, 0.25),
        (0.97, 0.90, 0.15),
        (1.0, 0.90, 0.0),
        (0.0, 0.85, 1.0),
        (0.50, 0.85, 0.7059),
        (0.85, 0.85, 0.4999),
        (0.95, 0.85, 0.1667),
        (1.0, 0.85, 0.0),
    ],
)
def test_the_formula_on_worked_examples(
    confidence: float, threshold: float, expected: float
):
    assert calculate_score(confidence, threshold) == pytest.approx(expected, abs=1e-4)


@pytest.mark.parametrize("threshold", [0.90, 0.85])
def test_the_score_just_below_the_threshold_still_passes(threshold: float):
    assert calculate_score(math.nextafter(threshold, 0.0), threshold) == 0.5


@pytest.mark.parametrize("threshold", [0.90, 0.85])
def test_the_score_just_above_the_threshold_is_capped_below_one_half(threshold: float):
    score = calculate_score(math.nextafter(threshold, 1.0), threshold)

    assert score == 0.4999


def test_a_threshold_of_one_never_divides_by_zero():
    assert calculate_score(1.0, 1.0) == 0.0


# --- the score and the flag ---------------------------------------------------------


@pytest.mark.parametrize("threshold", SHIPPED_THRESHOLDS)
def test_the_score_and_the_flag_agree_at_every_shipped_threshold(threshold: float):
    confidences = [i / 100 for i in range(101)] + [
        threshold,
        math.nextafter(threshold, 0.0),
        math.nextafter(threshold, 1.0),
    ]

    for confidence in confidences:
        result = outcome(confidence, threshold)
        assert result.flagged == (result.score < 0.5), confidence
        # The form deepeval and promptfoo use: they pass at score >= threshold.
        assert (not result.flagged) == (result.score >= 0.5), confidence


@pytest.mark.parametrize("threshold", SHIPPED_THRESHOLDS)
def test_at_the_tie_the_score_is_below_one_half_and_the_summary_is_flagged(
    threshold: float,
):
    result = outcome(threshold, threshold)

    assert result.score == 0.4999
    assert result.flagged is True


@pytest.mark.parametrize(
    ("confidence", "threshold", "flagged"),
    [
        (0.0, 0.90, False),
        (0.8999, 0.90, False),
        (0.90, 0.90, True),
        (0.9001, 0.90, True),
        (1.0, 0.90, True),
        (0.0, 0.85, False),
        (0.8499, 0.85, False),
        (0.85, 0.85, True),
        (0.8501, 0.85, True),
        (1.0, 0.85, True),
    ],
)
def test_the_decide_flag_step_decides_as_it_always_did(
    confidence: float, threshold: float, flagged: bool
):
    result = outcome(confidence, threshold)

    assert result.model_dump(exclude={"score"}) == {
        "highest_critical_confidence": confidence,
        "threshold_for_flagging": threshold,
        "flagged": flagged,
    }


def test_at_a_threshold_of_one_only_a_certain_problem_is_flagged():
    below = outcome(math.nextafter(1.0, 0.0), 1.0)
    at = outcome(1.0, 1.0)

    assert (below.flagged, below.score) == (False, 0.5)
    assert (at.flagged, at.score) == (True, 0.0)


# --- what a pipeline run returns ----------------------------------------------------


def test_an_omission_run_has_the_score_and_no_extra_model_calls():
    result, _ = omissions.run(omissions.ALL_STAGES, omissions.flagged_script())

    flagging = result.output("decide_flag", DecideFlagOutput)
    assert flagging.score == pytest.approx(0.25)
    assert [c.step for c in result.calls] == [
        "extract_facts",
        "rank_facts",
        "assess_coverage",
        "refute_omissions",
    ]


def test_a_commission_run_has_the_score_and_no_extra_model_calls():
    script = commissions.Script(assess_support=commissions.ISSUES)

    result, _ = commissions.run(commissions.ALL_STAGES, script)

    flagging = result.output("decide_flag", DecideFlagOutput)
    assert flagging.score == pytest.approx(0.1667, abs=1e-4)
    assert [c.step for c in result.calls] == ["assess_support"]
