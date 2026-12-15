"""The response both checks share: the same top-level fields, and findings that
mean the same thing whichever check made them."""

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from groundline_core import evaluate_sync, load_builtin_config
from groundline_core._findings import EXPLANATIONS
from groundline_core.app import app
from tests.api_helpers import isolated as isolated
from tests.api_helpers import use_client
from tests.auth_helpers import HEADERS
from tests.commissions_helpers import (
    DOSE_COMMISSION,
    DOSE_ISSUE,
    DOSE_SOURCE,
    EXAM,
    EXAM_COMMISSION,
    EXAM_ISSUE,
    issue,
    issues_reply,
)
from tests.commissions_helpers import SUMMARY as COMMISSION_SUMMARY
from tests.commissions_helpers import Script as CommissionScript
from tests.disclaimer_helpers import clinical_disclaimer
from tests.fakes import FakeClient
from tests.omission_helpers import (
    MISSING_DOSE,
    SOURCE,
    SUMMARY,
    Script,
    assess_coverage_reply,
    flagged_script,
)

http = TestClient(app, headers=HEADERS)

TOP_LEVEL = {"detects", "flagged", "score", "findings", "counts", "metadata"}
FINDING = {
    "type",
    "severity",
    "verdict",
    "confidence",
    "statement",
    "source_evidence",
    "summary_evidence",
    "evidence_found",
    "explanation",
}
SECRET = "patient is HIV positive and takes tenofovir"


def omissions(script: Script | None = None, **body: str) -> dict[str, Any]:
    use_client(script or flagged_script())
    response = http.post(
        "/v1/omissions", json={"source": SOURCE, "summary": SUMMARY, **body}
    )
    assert response.status_code == 200, response.text
    return response.json()


def commissions(*issues: dict[str, Any], **body: str) -> dict[str, Any]:
    use_client(CommissionScript(assess_support=issues_reply(*issues)))
    response = http.post(
        "/v1/commissions",
        json={"source": SOURCE, "summary": COMMISSION_SUMMARY, **body},
    )
    assert response.status_code == 200, response.text
    return response.json()


def without_usage(metadata: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in metadata.items() if key != "usage"}


# --- one structure --------------------------------------------------------------


def test_both_evaluators_answer_with_the_same_top_level_fields():
    assert set(omissions()) == set(commissions(DOSE_ISSUE)) == TOP_LEVEL


def test_each_evaluator_names_what_it_detects():
    assert omissions()["detects"] == "omissions"
    assert commissions(DOSE_ISSUE)["detects"] == "commissions"


def test_usage_is_in_the_metadata_for_both_evaluators():
    assert omissions()["metadata"]["usage"]["calls"] == 4
    assert commissions(DOSE_ISSUE)["metadata"]["usage"]["calls"] == 1
    assert set(commissions(DOSE_ISSUE)["metadata"]["usage"]) == {
        "calls",
        "input_tokens",
        "output_tokens",
        "cost_usd",
    }


# --- the agreed body ------------------------------------------------------------


@pytest.mark.parametrize(
    ("confidence", "flagged"),
    [(84, False), (85, True), (86, True)],
    ids=["just below", "at", "just above"],
)
def test_python_and_http_agree_around_the_threshold_for_flagging(
    confidence: int, flagged: bool
):
    found = issue(EXAM, "unsupported", confidence, "critical")
    script = CommissionScript(assess_support=issues_reply(found))

    body = commissions(found)
    result = evaluate_sync(
        SOURCE,
        COMMISSION_SUMMARY,
        config=load_builtin_config("commission_quick"),
        client=FakeClient(script),
    )

    assert body["metadata"]["flagging"] == result.flagging.model_dump()
    assert (body["flagged"], body["score"]) == (result.flagged, result.score)
    assert result.flagged is flagged


def critical_fact_absent_at(confidence: int) -> Script:
    """A run where the one critical fact (f3) is absent at the given confidence."""
    script = flagged_script()
    checked = json.loads(script.replies["assess_coverage"][0])
    checked["facts"][0]["missing_confidence"] = confidence
    script.replies["assess_coverage"] = [json.dumps(checked)]
    return script


@pytest.mark.parametrize(
    ("confidence", "flagged"),
    [(89, False), (90, True), (91, True)],
    ids=["just below", "at", "just above"],
)
def test_python_and_http_agree_around_the_omission_threshold_for_flagging(
    confidence: int, flagged: bool
):
    body = omissions(critical_fact_absent_at(confidence))
    result = evaluate_sync(
        SOURCE,
        SUMMARY,
        client=FakeClient(critical_fact_absent_at(confidence)),
    )

    assert body["metadata"]["flagging"] == result.flagging.model_dump()
    assert (body["flagged"], body["score"]) == (result.flagged, result.score)
    assert result.flagged is flagged


def test_a_flagged_omission_evaluation_reports_its_score_findings_and_metadata():
    body = omissions()

    assert body["flagged"] is True
    assert body["score"] == pytest.approx(0.25)
    assert body["counts"] == {"total": 3, "present": 0, "partial": 1, "absent": 2}
    assert without_usage(body["metadata"]) == {
        "evaluator": "omission_all_opus",
        "flagging": {
            "highest_critical_confidence": 0.95,
            "threshold_for_flagging": 0.9,
        },
        "disclaimer": clinical_disclaimer(),
    }
    first, second, third = body["findings"]
    assert first == MISSING_DOSE
    assert second["verdict"] == "partial"
    assert second["statement"] == "Injured the finger skiing."
    assert second["summary_evidence"] == (
        "She was skiing and hyperextended her right index finger"
    )
    assert second["explanation"] == EXPLANATIONS["omission", "partial"]
    assert third["statement"] == "Pain is worse with movement."


def test_a_flagged_commission_evaluation_reports_its_score_findings_and_metadata():
    body = commissions(EXAM_ISSUE, DOSE_ISSUE)

    assert body["flagged"] is True
    assert body["score"] == pytest.approx(0.1667, abs=1e-4)
    assert body["counts"] is None
    assert without_usage(body["metadata"]) == {
        "evaluator": "commission_quick",
        "flagging": {
            "highest_critical_confidence": 0.95,
            "threshold_for_flagging": 0.85,
        },
        "disclaimer": clinical_disclaimer(),
    }
    contradicted, unsupported = body["findings"]
    assert contradicted == DOSE_COMMISSION
    assert unsupported == EXAM_COMMISSION


def test_every_finding_has_the_same_fields_whichever_evaluator_made_it():
    findings = omissions()["findings"] + commissions(EXAM_ISSUE, DOSE_ISSUE)["findings"]

    assert findings
    assert all(set(finding) == FINDING for finding in findings)


def test_an_evaluation_with_nothing_to_report_scores_one_and_has_no_findings():
    no_facts = omissions(Script(extract_facts='{"facts": []}'))
    no_claims = commissions()

    for body in (no_facts, no_claims):
        assert body["flagged"] is False
        assert body["score"] == 1.0
        assert body["findings"] == []
    assert no_facts["counts"] == {"total": 0, "present": 0, "partial": 0, "absent": 0}
    assert no_claims["counts"] is None


# --- findings a program can use -------------------------------------------------


def test_a_quote_the_model_gives_for_an_absent_fact_is_not_reported():
    check = json.loads(assess_coverage_reply({"f3": 95}))
    check["facts"][0].update(verdict="absent", quote="Motrin 600 mg every 6 hours")
    script = flagged_script()
    script.replies["assess_coverage"] = [json.dumps(check)]

    absent = omissions(script)["findings"][0]

    assert absent["verdict"] == "absent"
    assert absent["summary_evidence"] is None


def test_evidence_the_model_gives_for_an_unsupported_claim_is_not_reported():
    stray = issue(EXAM, "unsupported", 70, "supporting", DOSE_SOURCE)

    unsupported = commissions(stray)["findings"][0]

    assert unsupported["verdict"] == "unsupported"
    assert unsupported["source_evidence"] is None
    assert unsupported["evidence_found"] is None


def test_each_explanation_is_one_of_the_fixed_sentences():
    findings = omissions()["findings"] + commissions(EXAM_ISSUE, DOSE_ISSUE)["findings"]

    for finding in findings:
        assert (
            finding["explanation"] == EXPLANATIONS[finding["type"], finding["verdict"]]
        )


def test_an_explanation_never_repeats_the_source_or_the_summary():
    body = omissions(source=SOURCE + "\n" + SECRET, summary=SUMMARY + "\n" + SECRET)

    explanations = " ".join(f["explanation"] for f in body["findings"])
    assert "tenofovir" not in explanations
    assert "Motrin" not in explanations


# --- the meanings are written in the docs ---------------------------------------


@pytest.mark.parametrize("model", ["OmissionsResponse", "CommissionsResponse"])
def test_the_flag_is_defined_in_the_docs(model: str):
    schemas = app.openapi()["components"]["schemas"]

    description = schemas[model]["properties"]["flagged"]["description"]

    assert "highest critical confidence" in description
    assert "threshold for flagging" in description


def test_every_finding_field_is_described_in_the_docs():
    finding = app.openapi()["components"]["schemas"]["Finding"]

    assert set(finding["properties"]) == FINDING
    for name, field in finding["properties"].items():
        assert field.get("description"), name
    assert finding["properties"]["type"]["enum"] == ["omission", "commission"]
    assert finding["properties"]["verdict"]["enum"] == [
        "partial",
        "absent",
        "unsupported",
        "contradicted",
    ]
