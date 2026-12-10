"""Both groundline metrics and a built-in DeepEval metric in one `evaluate()`.

Each metric must report only its own evaluator's result for each test case: no
result, error or cached value may pass from one metric or test case to
another.
"""

import inspect
from typing import Any

import pytest
from deepeval import evaluate  # pyright: ignore[reportUnknownVariableType]
from deepeval.evaluate import AsyncConfig, CacheConfig, ErrorConfig
from deepeval.evaluate.types import EvaluationResult
from deepeval.metrics import BaseMetric, ExactMatchMetric
from deepeval.test_case import LLMTestCase
from deepeval.test_run import MetricData
from fake_groundline import (
    COMMISSIONS,
    OMISSIONS,
    URL_VARIABLE,
    FakeGroundline,
    claim,
    commission_reply,
    omission_reply,
)
from groundline_deepeval_client import (
    GroundlineCommissionMetric,
    GroundlineOmissionMetric,
)
from groundline_deepeval_client._base_metric import GroundlineMetric

SECRET_KEY = "test-key-not-a-real-secret"  # betterleaks:allow a dummy value
OMISSION = "Groundline Omission"
COMMISSION = "Groundline Commission"
EXACT_MATCH = "Exact Match"
OMISSION_DISCLAIMER = "The omission evaluator's disclaimer."
COMMISSION_DISCLAIMER = "The commission evaluator's disclaimer."


def results_by_case(evaluation: EvaluationResult) -> dict[str, dict[str, MetricData]]:
    """Map each test case's name to its results, keyed by metric name."""
    return {
        result.name: {data.name: data for data in result.metrics_data or []}
        for result in evaluation.test_results
    }


def make_test_case(name: str, summary: str, expected_output: str) -> LLMTestCase:
    return LLMTestCase(
        name=name,
        input="The prompt.",
        context=["The source."],
        actual_output=summary,
        expected_output=expected_output,
    )


def groundline_metrics(fake: FakeGroundline) -> list[BaseMetric]:
    # The fake server uses http:// on this machine, which the SDK accepts only
    # with allow_insecure_http=True.
    return [
        GroundlineOmissionMetric(
            api_url=fake.url, api_key=SECRET_KEY, allow_insecure_http=True
        ),
        GroundlineCommissionMetric(
            api_url=fake.url, api_key=SECRET_KEY, allow_insecure_http=True
        ),
    ]


@pytest.fixture
def two_cases(fake_groundline: FakeGroundline) -> list[LLMTestCase]:
    """Two test cases on which every metric gets a different result.

    On "A", the omission metric fails, the commission metric passes and Exact
    Match passes. On "B", each gets the opposite. If any result passed to
    another metric or test case, one of these would come out wrong.
    """
    fake_groundline.reply(
        omission_reply(
            flagged=True,
            score=0.25,
            omitted_facts=["Fact A."],
            disclaimer=OMISSION_DISCLAIMER,
        ),
        path=OMISSIONS,
        summary="Summary A.",
    )
    fake_groundline.reply(
        commission_reply(flagged=False, score=1.0, disclaimer=COMMISSION_DISCLAIMER),
        path=COMMISSIONS,
        summary="Summary A.",
    )
    fake_groundline.reply(
        omission_reply(flagged=False, score=0.9, disclaimer=OMISSION_DISCLAIMER),
        path=OMISSIONS,
        summary="Summary B.",
    )
    fake_groundline.reply(
        commission_reply(
            flagged=True,
            score=0.2,
            claims=[claim("Claim B.")],
            disclaimer=COMMISSION_DISCLAIMER,
        ),
        path=COMMISSIONS,
        summary="Summary B.",
    )
    return [
        make_test_case("A", summary="Summary A.", expected_output="Summary A."),
        make_test_case("B", summary="Summary B.", expected_output="Other."),
    ]


def assert_each_metric_has_its_own_results(
    results: dict[str, dict[str, MetricData]],
) -> None:
    a, b = results["A"], results["B"]
    assert (a[OMISSION].success, a[COMMISSION].success) == (False, True)
    assert (b[OMISSION].success, b[COMMISSION].success) == (True, False)
    assert (a[OMISSION].score, a[COMMISSION].score) == (0.25, 1.0)
    assert (b[OMISSION].score, b[COMMISSION].score) == (0.9, 0.2)
    assert "Fact A." in (a[OMISSION].reason or ""), a[OMISSION].reason
    assert a[COMMISSION].reason == (
        "The commission_quick evaluator listed no claims to check."
    )
    assert '"Claim B."' in (b[COMMISSION].reason or ""), b[COMMISSION].reason
    for row in (a, b):
        omission_logs = row[OMISSION].verbose_logs or ""
        commission_logs = row[COMMISSION].verbose_logs or ""
        assert OMISSION_DISCLAIMER in omission_logs, omission_logs
        assert COMMISSION_DISCLAIMER in commission_logs, commission_logs
        assert row[OMISSION].error is None and row[COMMISSION].error is None


# A synchronous evaluate() measures the metric objects passed to it, one test
# case after another, so any result left on a metric would show up there.
@pytest.mark.parametrize("run_async", [True, False], ids=["async", "sync"])
def test_both_metrics_and_a_built_in_one_each_report_their_own_results(
    fake_groundline: FakeGroundline, two_cases: list[LLMTestCase], run_async: bool
):
    async_config = AsyncConfig(run_async=run_async)

    alone = results_by_case(
        evaluate(two_cases, [ExactMatchMetric()], async_config=async_config)
    )
    together = results_by_case(
        evaluate(
            two_cases,
            [ExactMatchMetric(), *groundline_metrics(fake_groundline)],
            async_config=async_config,
        )
    )

    assert_each_metric_has_its_own_results(together)
    for name in ("A", "B"):
        assert vars(together[name][EXACT_MATCH]) == vars(alone[name][EXACT_MATCH])
    # One evaluation per metric per test case.
    assert len(fake_groundline.requests_to(OMISSIONS)) == 2
    assert len(fake_groundline.requests_to(COMMISSIONS)) == 2


@pytest.mark.parametrize("run_async", [True, False], ids=["async", "sync"])
def test_an_error_in_one_metric_leaves_the_other_untouched(
    fake_groundline: FakeGroundline, run_async: bool
):
    bad: dict[str, Any] = commission_reply(flagged=False, score="high")
    fake_groundline.reply(bad, path=COMMISSIONS)
    fake_groundline.reply(omission_reply(flagged=False, score=0.9), path=OMISSIONS)
    case = make_test_case("case", summary="The summary.", expected_output="x")

    evaluation = evaluate(
        [case],
        groundline_metrics(fake_groundline),
        async_config=AsyncConfig(run_async=run_async),
        error_config=ErrorConfig(ignore_errors=True),
    )

    row = results_by_case(evaluation)["case"]
    assert "score" in (row[COMMISSION].error or ""), row[COMMISSION].error
    assert (row[OMISSION].success, row[OMISSION].error) == (True, None)
    assert row[OMISSION].score == 0.9


def test_a_cached_rerun_gives_each_metric_its_own_saved_result(
    fake_groundline: FakeGroundline, two_cases: list[LLMTestCase]
):
    # DeepEval's cache finds a saved result by the metric's name and settings.
    # The two metrics have the same settings, so with the same name, the
    # rerun would give one metric's saved result to both.
    cache = CacheConfig(use_cache=True, write_cache=True)

    first, second = (
        results_by_case(
            evaluate(two_cases, groundline_metrics(fake_groundline), cache_config=cache)
        )
        for _ in range(2)
    )

    assert len(fake_groundline.requests) == 4  # the first run only
    assert_each_metric_has_its_own_results(second)
    for name in ("A", "B"):
        for metric in (OMISSION, COMMISSION):
            assert (second[name][metric].score, second[name][metric].reason) == (
                first[name][metric].score,
                first[name][metric].reason,
            )


def test_both_metrics_take_the_same_arguments():
    # Both are built on one base class, so a setting added to one metric is
    # added to the other.
    assert inspect.signature(GroundlineOmissionMetric) == inspect.signature(
        GroundlineCommissionMetric
    )


@pytest.mark.parametrize(
    "metric_class", [GroundlineOmissionMetric, GroundlineCommissionMetric]
)
def test_the_evaluation_model_names_the_server_and_source_field(
    metric_class: type[GroundlineMetric[Any]], monkeypatch: pytest.MonkeyPatch
):
    named = metric_class(
        api_url="https://groundline.example.com/v1",
        api_key=SECRET_KEY,
        source_field="context",
    )
    assert named.evaluation_model == (
        "groundline at groundline.example.com, source: context"
    )

    # Without api_url, the label follows the environment variable when DeepEval
    # reads it, as the SDK does when it connects.
    monkeypatch.setenv(URL_VARIABLE, "https://first.example.com")
    from_environment = metric_class(api_key=SECRET_KEY)
    monkeypatch.setenv(URL_VARIABLE, "https://second.example.com:8443")
    assert from_environment.evaluation_model == (
        "groundline at second.example.com:8443, source: auto"
    )


@pytest.mark.parametrize("rerun_with", ["another-server", "another-source-field"])
def test_a_cached_rerun_with_another_server_or_source_field_evaluates_again(
    fake_groundline: FakeGroundline, rerun_with: str
):
    first: dict[str, Any] = {"api_url": fake_groundline.url}
    if rerun_with == "another-server":
        # 127.0.0.1 and localhost reach the same fake server under two names,
        # the way staging and production are two servers.
        second: dict[str, Any] = {
            "api_url": fake_groundline.url.replace("127.0.0.1", "localhost")
        }
    else:
        second = {**first, "source_field": "context"}
    case = LLMTestCase(
        name="A", input="The prompt.", context=["The source."], actual_output="S."
    )

    for settings in (first, second):
        metric = GroundlineCommissionMetric(
            **settings, api_key=SECRET_KEY, allow_insecure_http=True
        )
        evaluate(
            [case], [metric], cache_config=CacheConfig(use_cache=True, write_cache=True)
        )

    assert len(fake_groundline.requests) == 2
