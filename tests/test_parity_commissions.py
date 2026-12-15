"""Parity with the measured quick commission evaluator.

One recorded run of the quick check on a note with a planted commission (a hedged
"presumptive diagnosis, to be excluded" turned into a firm "confirmed diagnosis")
is replayed through groundline's `commission_quick` evaluator. The recorded prompt
was built from omission-pipeline's own prompt file, not by groundline. groundline
must send it byte for byte, with the same model and effort, and reach the same
commission and flagging from the recorded reply. If this passes, the measured results
apply to groundline's evaluator. See the fixture's ATTRIBUTION.md.

The expected results were checked by hand against the transcript. They come from
groundline's own parsing of the recorded reply, not from omission-pipeline.

The model's source quote for the contradiction is kept but marked as not found: the
transcript marks the word "is" as `<UNSURE>is</UNSURE>`, so the quote doesn't match
word for word. The commission is still flagged.
"""

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from groundline_core import (
    DEFAULT_COMMISSIONS_EVALUATOR,
    EvaluationResult,
    evaluate,
    load_builtin_config,
)
from groundline_core._evaluators.commissions.models import RefuteCommissionsOutput
from groundline_core._evaluators.models import DecideFlagOutput
from tests.fakes import FakeClient

FIXTURE = (
    Path(__file__).parent
    / "fixtures"
    / "parity"
    / "primock__day2_consultation05__change"
)
RECORDED: dict[str, Any] = json.loads((FIXTURE / "recorded.json").read_text())
EXPECTED: dict[str, Any] = RECORDED["expected"]


@pytest.fixture(scope="module")
def replay() -> tuple[EvaluationResult, FakeClient]:
    client = FakeClient([call["reply"] for call in RECORDED["calls"]])
    result = asyncio.run(
        evaluate(
            (FIXTURE / "source.txt").read_text(),
            (FIXTURE / "summary.txt").read_text(),
            config=load_builtin_config(DEFAULT_COMMISSIONS_EVALUATOR),
            client=client,
        )
    )
    return result, client


def test_sends_the_same_prompt(replay: tuple[EvaluationResult, FakeClient]):
    _, client = replay

    assert len(client.requests) == len(RECORDED["calls"]) == 1
    assert client.requests[0].prompt == RECORDED["calls"][0]["prompt"]


def test_uses_the_same_model_effort_and_token_limit(
    replay: tuple[EvaluationResult, FakeClient],
):
    _, client = replay

    request = client.requests[0]
    assert (request.model, request.effort, request.max_tokens) == (
        "claude-haiku-5-5",
        "medium",
        16000,
    )


def test_reaches_the_same_issues(replay: tuple[EvaluationResult, FakeClient]):
    result, _ = replay

    refute = result.run.output("refute_commissions", RefuteCommissionsOutput)
    assert [i.model_dump() for i in refute.commissions] == EXPECTED["commissions"]
    assert refute.cleared == []


def test_flags_the_note_at_0_85(
    replay: tuple[EvaluationResult, FakeClient],
):
    result, _ = replay

    flagging = result.run.output("decide_flag", DecideFlagOutput)
    # The recorded run predates the score, which has its own tests.
    assert flagging.model_dump(exclude={"score"}) == EXPECTED["flagging"]
    assert result.matching_builtin_evaluator == "commission_quick"
