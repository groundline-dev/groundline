"""The names of the fields inside results.

Each parser reads the model's reply keys (`fact`, `verdict`, `label`,
`missing_confidence`, `confidence`, ...) into the result field names, and the
prompts that ask for those keys are unchanged.
"""

import importlib
import json
from pathlib import Path
from typing import Any

import pytest

from groundline_core._evaluators.commissions.models import Claim
from groundline_core._evaluators.commissions.stages import (
    judge_each_claim,
    list_unsupported,
    refute_commissions,
)
from groundline_core._evaluators.omissions.models import RankedFact
from groundline_core._evaluators.omissions.stages import (
    assess_coverage,
    extract_facts,
    refute_omissions,
)

PROMPTS = (
    Path(__file__).parent.parent
    / "src"
    / "groundline_core"
    / "profiles"
    / "clinical"
    / "prompts"
)

SUMMARY = "She was skiing and hyperextended her right index finger."
SOURCE = "i was skiing over the weekend and it bent back"
QUOTE = "She was skiing and hyperextended"


def reply(key: str, *items: dict[str, Any]) -> str:
    return json.dumps({key: list(items)})


def ranked(id: str = "f1") -> RankedFact:
    return RankedFact(
        id=id,
        text="Injured the finger skiing.",
        evidence="e",
        severity="critical",
        rank=1,
    )


# --- the parsers read the model's reply keys into the new names ------------------


def test_extracted_fact_text_comes_from_the_replys_fact_key():
    out = extract_facts.parse_facts(
        reply("facts", {"id": "f1", "fact": " A fact. ", "evidence": SOURCE}), SOURCE
    )

    assert out.facts[0].text == "A fact."


def test_coverage_assessment_reads_verdict_and_missing_confidence():
    out = assess_coverage.parse_batch_assessments(
        reply(
            "facts",
            {
                "id": "f1",
                "verdict": "partial",
                "quote": QUOTE,
                "missing_confidence": 60,
            },
        ),
        [ranked()],
        SUMMARY,
    )

    (assessment,) = out.assessments
    assert assessment.omission_verdict == "partial"
    assert assessment.omission_confidence == 0.6
    assert assessment.quote_found is True


def test_omission_refutation_reads_found_and_quote():
    answers = refute_omissions.parse_omission_refutation(
        reply("facts", {"id": "f1", "found": "full", "quote": QUOTE}), ["f1"]
    )

    assert answers["f1"].found == "full"
    assert answers["f1"].quote == QUOTE


def test_refutation_log_names_the_omission_verdict_it_changed():
    assessment = assess_coverage.parse_batch_assessments(
        reply(
            "facts",
            {"id": "f1", "verdict": "absent", "quote": None, "missing_confidence": 90},
        ),
        [ranked()],
        SUMMARY,
    ).assessments
    answers = refute_omissions.parse_omission_refutation(
        reply("facts", {"id": "f1", "found": "full", "quote": QUOTE}), ["f1"]
    )

    out = refute_omissions.apply_omission_refutation(assessment, answers, SUMMARY)

    (entry,) = out.log
    assert (entry.from_omission_verdict, entry.to_omission_verdict) == (
        "absent",
        "present",
    )
    assert out.assessments[0].omission_verdict == "present"
    assert out.assessments[0].omission_confidence == 0.9


def test_listed_commission_reads_label_and_confidence():
    out = list_unsupported.parse_commissions(
        reply(
            "issues",
            {
                "quote": QUOTE,
                "label": "unsupported",
                "confidence": 70,
                "importance": "critical",
                "evidence": None,
            },
        ),
        summary=SUMMARY,
        source=SOURCE,
    )

    (commission,) = out.commissions
    assert commission.commission_verdict == "unsupported"
    assert commission.commission_confidence == 0.7


def test_judged_commission_reads_label_and_not_supported_confidence():
    claim = Claim(id="c1", text="She skied.", quote=QUOTE)

    out = judge_each_claim.parse_support_assessment(
        reply(
            "claims",
            {
                "id": "c1",
                "label": "contradicted",
                "evidence": SOURCE,
                "not_supported_confidence": 95,
                "importance": "critical",
            },
        ),
        [claim],
        SOURCE,
    )

    (commission,) = out.commissions
    assert commission.commission_verdict == "contradicted"
    assert commission.commission_confidence == 0.95


def test_commission_refutation_reads_supported_and_evidence():
    found = refute_commissions.parse_commission_refutation(
        reply("claims", {"id": "q1", "supported": True, "evidence": SOURCE}),
        ["q1"],
        source=SOURCE,
    )

    assert found == {"q1": SOURCE}


def test_the_commission_verdicts_are_unsupported_and_contradicted():
    models = importlib.import_module("groundline_core._evaluators.commissions.models")

    assert list(models.COMMISSION_VERDICTS) == ["unsupported", "contradicted"]


def test_the_omission_verdicts_are_present_partial_and_absent():
    models = importlib.import_module("groundline_core._evaluators.omissions.models")

    assert list(models.OMISSION_VERDICTS) == ["present", "partial", "absent"]


# --- the prompts keep asking for the model's own reply keys ----------------------

REPLY_KEYS = {
    "extract_facts_coarse_v1.txt": ['"fact"'],
    "assess_coverage_v1.txt": ['"verdict"', '"missing_confidence"'],
    "assess_support_list_unsupported_v1.txt": ['"label"', '"confidence"'],
    "assess_support_judge_each_claim_v1.txt": ['"label"', '"not_supported_confidence"'],
}
NEW_NAMES = [
    "omission_verdict",
    "omission_confidence",
    "commission_verdict",
    "commission_confidence",
    "absent_ratio",
]


@pytest.mark.parametrize(("prompt", "keys"), REPLY_KEYS.items())
def test_prompts_still_ask_for_the_models_reply_keys(prompt: str, keys: list[str]):
    text = (PROMPTS / prompt).read_text()

    for key in keys:
        assert key in text


@pytest.mark.parametrize("prompt", sorted(p.name for p in PROMPTS.glob("*.txt")))
def test_prompts_never_use_the_result_field_names(prompt: str):
    text = (PROMPTS / prompt).read_text()

    assert [name for name in NEW_NAMES if name in text] == []


# --- the old names are gone ------------------------------------------------------

OLD_NAMES = [
    ("omissions.models", "Verdict"),
    ("omissions.models", "VerdictLabel"),
    ("omissions.models", "VERDICT_LABELS"),
    ("omissions.models", "MissingFact"),
    ("omissions.models", "RefuteEntry"),
    ("omissions.stages.assess_coverage", "parse_batch_verdicts"),
    ("commissions.models", "SupportVerdict"),
    ("commissions.models", "SUPPORT_VERDICTS"),
    ("omissions.stages.refute_omissions", "RefuteAnswer"),
    ("omissions.stages.refute_omissions", "parse_refute"),
    ("omissions.stages.refute_omissions", "apply_refute"),
    ("commissions.stages.refute_commissions", "parse_support"),
    ("commissions.stages.refute_commissions", "apply_support"),
]


@pytest.mark.parametrize(("module", "name"), OLD_NAMES)
def test_the_old_names_no_longer_exist(module: str, name: str):
    imported = importlib.import_module(f"groundline_core._evaluators.{module}")

    assert not hasattr(imported, name)


OLD_FIELDS = [
    ("omissions.models", "Fact", "fact"),
    ("omissions.models", "Verdict", "label"),
    ("omissions.models", "AggregateCoverageOutput", "missing_facts"),
    ("omissions.models", "AggregateCoverageOutput", "missing_ratio"),
    ("omissions.models", "AggregateCoverageOutput", "weighted_missing_ratio"),
    ("omissions.models", "AssessCoverageOutput", "verdicts"),
    ("omissions.models", "RefuteOmissionsOutput", "verdicts"),
    ("commissions.models", "Commission", "support_verdict"),
    ("commissions.models", "Commission", "unsupported_confidence"),
]


@pytest.mark.parametrize(("module", "model", "field"), OLD_FIELDS)
def test_the_old_fields_no_longer_exist(module: str, model: str, field: str):
    imported = importlib.import_module(f"groundline_core._evaluators.{module}")

    class_ = getattr(imported, model, None)
    assert class_ is None or field not in class_.model_fields
