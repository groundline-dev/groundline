import json
from typing import Any

import pytest

from groundline_core._core import ModelFailureError
from groundline_core._evaluators.omissions.models import (
    AssessCoverageOutput,
    CoverageAssessment,
)
from tests.omission_helpers import (
    CHECK,
    EXTRACT,
    EXTRACTED,
    RANK,
    RANKED,
    SUMMARY,
    Script,
    assess_coverage_reply,
    run,
)

STAGES = [EXTRACT, RANK, CHECK]


def assessments(check: str | list[str]) -> list[CoverageAssessment]:
    result, _ = run(
        STAGES,
        Script(extract_facts=EXTRACTED, rank_facts=RANKED, assess_coverage=check),
    )
    return result.output("assess_coverage", AssessCoverageOutput).assessments


def test_makes_one_call_and_keeps_rank_order():
    script = Script(
        extract_facts=EXTRACTED,
        rank_facts=RANKED,
        assess_coverage=assess_coverage_reply(),
    )
    result, _ = run(STAGES, script)

    assert len(script.prompts["assess_coverage"]) == 1
    out = result.output("assess_coverage", AssessCoverageOutput).assessments
    assert [v.fact_id for v in out] == ["f3", "f1", "f2"]
    assert [v.omission_verdict for v in out] == ["present", "partial", "absent"]


def test_prompt_has_the_summary_and_every_fact_in_rank_order():
    script = Script(
        extract_facts=EXTRACTED,
        rank_facts=RANKED,
        assess_coverage=assess_coverage_reply(),
    )
    run(STAGES, script)

    (prompt,) = script.prompts["assess_coverage"]
    assert SUMMARY in prompt
    assert (
        "<facts>\nf3: Motrin 600 mg every 6 hours for a week.\n"
        "f1: Injured the finger skiing.\nf2: Pain is worse with movement.\n</facts>"
    ) in prompt
    assert "{note}" not in prompt and "{facts}" not in prompt


def test_uses_medium_effort_by_default():
    _, client = run(
        STAGES,
        Script(
            extract_facts=EXTRACTED,
            rank_facts=RANKED,
            assess_coverage=assess_coverage_reply(),
        ),
    )

    assert client.requests[-1].effort == "medium"


def test_confidence_becomes_the_score_and_quotes_are_verified():
    out = assessments(assess_coverage_reply())

    assert [v.omission_confidence for v in out] == [0.05, 0.6, 0.95]
    assert out[0].quote_found is True
    assert out[2].quote is None and out[2].quote_found is None


def test_a_reply_missing_a_fact_is_retried_then_fails():
    short = json.loads(assess_coverage_reply())
    short["facts"] = short["facts"][:2]

    with pytest.raises(ModelFailureError, match="no verdict for f2"):
        assessments([json.dumps(short)] * 2)


@pytest.mark.parametrize("bad", [-1, 101, "high", None, True])
def test_confidence_must_be_0_to_100(bad: Any):
    with pytest.raises(ModelFailureError, match="missing_confidence"):
        assessments([assess_coverage_reply({"f1": bad})] * 2)


def test_a_present_or_partial_verdict_needs_a_quote():
    reply = json.loads(assess_coverage_reply())
    reply["facts"][0]["quote"] = None

    with pytest.raises(
        ModelFailureError, match='f3: a "present" verdict needs a quote'
    ):
        assessments([json.dumps(reply)] * 2)
