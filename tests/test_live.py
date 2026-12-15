"""Live smoke tests: the evaluators against the real Anthropic API.

Cost money (about $0.04 each for the omission evaluator and the omissions endpoint,
and under a cent each for the commission evaluator and the commissions endpoint, on
these short examples), so they're excluded
from the default `pytest` run. Run it with `uv run pytest -m live -s` from the repo
root, with ANTHROPIC_API_KEY in the environment or `.env`.

Model output varies between runs, so this checks that every stage ran and
produced well-formed output, not which facts were found.
"""

import pytest
from fastapi.testclient import TestClient

from groundline_core import (
    DEFAULT_COMMISSIONS_EVALUATOR,
    evaluate_sync,
    load_builtin_config,
)
from groundline_core._evaluators.commissions.models import AssessSupportOutput
from groundline_core._evaluators.models import DecideFlagOutput
from groundline_core._evaluators.omissions.models import (
    AggregateCoverageOutput,
    AssessCoverageOutput,
    RankFactsOutput,
)
from groundline_core._settings import ENV_FILE
from groundline_core.app import app
from tests.auth_helpers import HEADERS, FakeKeys
from tests.commissions_helpers import SUMMARY as SUMMARY_WITH_ERRORS
from tests.omission_helpers import SOURCE, SUMMARY

pytestmark = pytest.mark.live


def test_the_all_opus_evaluator_runs_end_to_end():
    result = evaluate_sync(SOURCE, SUMMARY, env_file=ENV_FILE)

    usage = result.run.usage
    print(
        f"\nlive run: {usage.calls} calls, {usage.input_tokens:,} input / "
        f"{usage.output_tokens:,} output tokens, ${usage.cost_usd:.4f}"
    )

    assert result.matching_builtin_evaluator == "omission_all_opus"
    assert {step: s.status for step, s in result.run.stages.items()} == {
        "extract_facts": "ran",
        "rank_facts": "ran",
        "assess_coverage": "ran",
        "refute_omissions": "ran",
        "aggregate_coverage": "ran",
        "decide_flag": "ran",
    }
    facts = result.run.output("rank_facts", RankFactsOutput).facts
    assert facts, "extract found no facts"
    assert all(f.severity is not None for f in facts)
    assessments = result.run.output("assess_coverage", AssessCoverageOutput).assessments
    assert [v.fact_id for v in assessments] == [f.id for f in facts]
    assert result.run.output(
        "aggregate_coverage", AggregateCoverageOutput
    ).total == len(facts)
    assert (
        0.0
        <= result.run.output(
            "decide_flag", DecideFlagOutput
        ).highest_critical_confidence
        <= 1.0
    )

    assert {c.model for c in result.run.calls} == {"claude-opus-5-5"}
    assert usage.cost_usd > 0 and not usage.unpriced_models


def test_the_quick_commission_evaluator_runs_end_to_end():
    config = load_builtin_config(DEFAULT_COMMISSIONS_EVALUATOR)
    result = evaluate_sync(
        SOURCE, SUMMARY_WITH_ERRORS, config=config, env_file=ENV_FILE
    )

    usage = result.run.usage
    print(
        f"\nlive run: {usage.calls} calls, {usage.input_tokens:,} input / "
        f"{usage.output_tokens:,} output tokens, ${usage.cost_usd:.4f}"
    )

    assert result.matching_builtin_evaluator == "commission_quick"
    assert {step: s.status for step, s in result.run.stages.items()} == {
        "assess_support": "ran",
        "refute_commissions": "disabled",
        "decide_flag": "ran",
    }
    found = result.run.output("assess_support", AssessSupportOutput).commissions
    assert all(0.0 <= c.commission_confidence <= 1.0 for c in found)
    assert (
        0.0
        <= result.run.output(
            "decide_flag", DecideFlagOutput
        ).highest_critical_confidence
        <= 1.0
    )

    assert {c.model for c in result.run.calls} == {"claude-haiku-5-5"}
    assert usage.cost_usd > 0 and not usage.unpriced_models


@pytest.fixture
def http(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """A client with an accepted API key: real auth with fake storage, since the
    database tests cover real keys."""
    monkeypatch.setattr(app.state, "api_keys", FakeKeys(), raising=False)
    return TestClient(app, headers=HEADERS)


def test_the_omissions_endpoint_runs_end_to_end(http: TestClient):
    response = http.post(
        "/v1/omissions",
        json={"source": SOURCE, "summary": SUMMARY},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    usage = body["metadata"]["usage"]
    print(f"\nlive API run: {usage}")

    assert body["metadata"]["evaluator"] == "omission_all_opus"
    assert usage["calls"] >= 3 and usage["cost_usd"] > 0
    assert body["counts"]["total"] > 0
    assert 0.0 <= body["metadata"]["flagging"]["highest_critical_confidence"] <= 1.0


def test_the_commissions_endpoint_runs_end_to_end(http: TestClient):
    response = http.post(
        "/v1/commissions",
        json={"source": SOURCE, "summary": SUMMARY_WITH_ERRORS},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    usage = body["metadata"]["usage"]
    print(f"\nlive API run: {usage}")

    assert body["metadata"]["evaluator"] == "commission_quick"
    assert usage["calls"] >= 1 and usage["cost_usd"] > 0
    assert body["counts"] is None
    assert 0.0 <= body["metadata"]["flagging"]["highest_critical_confidence"] <= 1.0
    assert all(0.0 <= f["confidence"] <= 1.0 for f in body["findings"])
