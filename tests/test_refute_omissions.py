import json

import pytest

from groundline_core._evaluators.omissions.models import (
    AssessCoverageOutput,
    RefuteOmissionsOutput,
)
from tests.omission_helpers import (
    CHECK,
    EXTRACT,
    EXTRACTED,
    RANK,
    RANKED,
    REFUTE,
    SUMMARY,
    Script,
    assess_coverage_reply,
    refute_reply,
    run,
)

STAGES = [EXTRACT, RANK, CHECK, REFUTE]
# The check marks f3 present, f1 partial and f2 absent.
CLEAR_F1 = refute_reply(
    ("f1", "full", "She was skiing and hyperextended her right index finger"),
    ("f2", "no", None),
)


def refute(reply: str, enabled: bool = True) -> tuple[RefuteOmissionsOutput, Script]:
    script = Script(
        extract_facts=EXTRACTED,
        rank_facts=RANKED,
        assess_coverage=assess_coverage_reply(),
        refute_omissions=reply,
    )
    result, _ = run([EXTRACT, RANK, CHECK, {**REFUTE, "enabled": enabled}], script)
    return result.output("refute_omissions", RefuteOmissionsOutput), script


def labels(out: RefuteOmissionsOutput) -> dict[str, str]:
    return {v.fact_id: v.omission_verdict for v in out.assessments}


def test_refute_sees_only_flagged_facts():
    _, script = refute(CLEAR_F1)

    (prompt,) = script.prompts["refute_omissions"]
    assert SUMMARY in prompt
    assert "f1: Injured the finger skiing." in prompt
    assert "f2: Pain is worse with movement." in prompt
    assert "f3:" not in prompt  # present: not challenged


def test_refute_clears_a_flag_only_with_a_verified_quote():
    out, _ = refute(CLEAR_F1)

    assert labels(out) == {"f3": "present", "f1": "present", "f2": "absent"}
    log = {entry.id: entry for entry in out.log}
    assert log["f1"].flipped is True and log["f1"].quote_found is True
    assert log["f2"].flipped is False


@pytest.mark.parametrize(
    "found,quote,expected",
    [
        ("full", "the patient has pain on movement", "absent"),  # quote not in summary
        ("full", "Motrin", "absent"),  # too short to verify
        ("partial", "She was skiing and hyperextended", "absent"),  # only clears
        ("no", None, "absent"),
    ],
)
def test_flip_rules(found: str, quote: str | None, expected: str):
    reply = refute_reply(("f1", "no", None), ("f2", found, quote))
    out, _ = refute(reply)

    assert labels(out)["f2"] == expected


def test_refute_never_makes_a_verdict_worse():
    out, _ = refute(refute_reply(("f1", "no", None), ("f2", "no", None)))

    assert labels(out)["f1"] == "partial"


def test_with_nothing_flagged_there_is_no_call():
    all_present = json.loads(assess_coverage_reply())
    for item in all_present["facts"]:
        item.update(verdict="present", quote="Motrin 600 mg every 6 hours")
    script = Script(
        extract_facts=EXTRACTED,
        rank_facts=RANKED,
        assess_coverage=json.dumps(all_present),
    )
    result, _ = run(STAGES, script)

    assert "refute_omissions" not in script.prompts
    assert result.output("refute_omissions", RefuteOmissionsOutput).log == []


def test_switched_off_passes_the_assessment_verdicts_through():
    script = Script(
        extract_facts=EXTRACTED,
        rank_facts=RANKED,
        assess_coverage=assess_coverage_reply(),
    )
    result, _ = run([EXTRACT, RANK, CHECK, {**REFUTE, "enabled": False}], script)

    assert "refute_omissions" not in script.prompts
    assert (
        result.output("refute_omissions", RefuteOmissionsOutput).assessments
        == result.output("assess_coverage", AssessCoverageOutput).assessments
    )
