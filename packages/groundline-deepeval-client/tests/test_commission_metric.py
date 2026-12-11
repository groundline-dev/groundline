"""The commission metric, created by hand and run by DeepEval's `evaluate()`.

It is built like the omission metric, so these tests repeat the omission
metric's for the behavior both share, and add the commission metric's own.
`test_both_metrics.py` runs the two metrics together.
"""

import asyncio
import copy
import pickle
import traceback
from pathlib import Path
from typing import Any, Literal

import groundline_client as sdk
import pytest
from deepeval import evaluate  # pyright: ignore[reportUnknownVariableType]
from deepeval.evaluate import AsyncConfig, ErrorConfig
from deepeval.evaluate.types import EvaluationResult
from deepeval.metrics import ExactMatchMetric
from deepeval.test_case import LLMTestCase
from deepeval.test_run import MetricData
from fake_groundline import (
    API_KEY_VARIABLE,
    COMMISSIONS,
    DISCLAIMER,
    URL_VARIABLE,
    FakeGroundline,
    claim,
    commission_reply,
)
from groundline_deepeval_client import GroundlineCommissionMetric

# Defined here, not in a fixture, so a failing test's report can't print it
# (see test_omission_metric.py).
SECRET_KEY = "test-key-not-a-real-secret"  # betterleaks:allow a dummy value
NAME = "Groundline Commission"


def make_metric(
    fake: FakeGroundline,
    *,
    source_field: Literal["retrieval_context", "context", "input"] | None = None,
    verbose_mode: bool = False,
) -> GroundlineCommissionMetric:
    # The fake server uses http:// on this machine, which the SDK accepts only
    # with allow_insecure_http=True.
    return GroundlineCommissionMetric(
        api_url=fake.url,
        api_key=SECRET_KEY,
        source_field=source_field,
        allow_insecure_http=True,
        verbose_mode=verbose_mode,
    )


def make_test_case(
    name: str = "case", summary: str = "The summary.", **fields: Any
) -> LLMTestCase:
    fields.setdefault("input", "The prompt.")
    fields.setdefault("context", ["The source."])
    return LLMTestCase(actual_output=summary, name=name, **fields)


def results_by_case(evaluation: EvaluationResult) -> dict[str, dict[str, MetricData]]:
    """Map each test case's name to its results, keyed by metric name."""
    return {
        result.name: {data.name: data for data in result.metrics_data or []}
        for result in evaluation.test_results
    }


def flagged_reply() -> dict[str, Any]:
    return commission_reply(flagged=True, score=0.2, claims=[claim("Claim A.")])


@pytest.mark.parametrize(
    ("api_url", "api_key", "named", "not_named"),
    [
        (None, SECRET_KEY, URL_VARIABLE, API_KEY_VARIABLE),
        ("https://groundline.example.com", None, API_KEY_VARIABLE, URL_VARIABLE),
    ],
    ids=["no-url", "no-key"],
)
def test_a_missing_setting_fails_when_the_metric_is_created_and_names_it(
    api_url: str | None, api_key: str | None, named: str, not_named: str
):
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        GroundlineCommissionMetric(api_url=api_url, api_key=api_key)
    message = str(raised.value)
    assert named in message and not_named not in message, message
    assert SECRET_KEY not in message, message


def test_the_url_and_key_can_come_from_environment_variables(
    fake_groundline: FakeGroundline, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(URL_VARIABLE, fake_groundline.url)
    monkeypatch.setenv(API_KEY_VARIABLE, SECRET_KEY)

    GroundlineCommissionMetric(allow_insecure_http=True).measure(make_test_case())

    [request] = fake_groundline.requests
    assert request.headers["authorization"] == f"Bearer {SECRET_KEY}"


def test_an_http_url_fails_when_the_metric_is_created_without_the_opt_in(
    fake_groundline: FakeGroundline,
):
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        GroundlineCommissionMetric(api_url=fake_groundline.url, api_key=SECRET_KEY)
    assert "allow_insecure_http=True" in str(raised.value), str(raised.value)
    assert fake_groundline.requests == []


def test_measuring_sends_the_test_case_and_sets_the_result_quietly(
    fake_groundline: FakeGroundline, capsys: pytest.CaptureFixture[str]
):
    fake_groundline.reply(flagged_reply(), path=COMMISSIONS)
    metric = make_metric(fake_groundline)

    score = metric.measure(
        make_test_case(summary="The summary.", context=["The note."])
    )

    [request] = fake_groundline.requests
    assert request.path == COMMISSIONS
    assert request.body == {"source": "The note.", "summary": "The summary."}
    assert (score, metric.score, metric.success) == (0.2, 0.2, False)
    assert metric.is_successful() is False
    assert metric.reason is not None, metric.reason
    assert '1. (critical, contradicted) "Claim A."' in metric.reason, metric.reason
    assert "needs a look" in metric.reason, metric.reason
    assert metric.disclaimer == DISCLAIMER
    assert capsys.readouterr().out == ""


def test_an_evaluation_that_fails_leaves_no_result_from_the_one_before_it(
    fake_groundline: FakeGroundline,
):
    metric = make_metric(fake_groundline)
    metric.measure(make_test_case())
    assert metric.is_successful() is True

    with pytest.raises(ValueError):
        metric.measure(make_test_case(context=None, input=" "))

    assert (metric.score, metric.success, metric.reason) == (None, None, None)
    assert (metric.disclaimer, metric.verbose_logs) == (None, None)
    assert metric.is_successful() is False


def test_an_error_left_by_an_earlier_run_doesnt_fail_a_later_evaluation(
    fake_groundline: FakeGroundline,
):
    # A synchronous evaluate() with ignore_errors=True leaves its error on the
    # developer's own metric.
    metric = make_metric(fake_groundline)
    metric.error = "GroundlineError: an error from an earlier run."

    metric.measure(make_test_case())

    assert metric.error is None
    assert metric.is_successful() is True


def test_an_unknown_source_field_fails_when_the_metric_is_created(
    fake_groundline: FakeGroundline,
):
    with pytest.raises(ValueError) as raised:
        GroundlineCommissionMetric(
            api_url=fake_groundline.url,
            api_key=SECRET_KEY,
            source_field="summary",  # pyright: ignore[reportArgumentType]
        )
    message = str(raised.value)
    for named in ("retrieval_context", "context", "input", "summary"):
        assert named in message, message
    with_locals = "".join(
        traceback.TracebackException.from_exception(
            raised.value, capture_locals=True
        ).format()
    )
    assert SECRET_KEY not in with_locals


def test_an_unknown_source_field_is_reported_before_a_missing_key():
    # The same order as the omission metric: the source field is checked
    # before the URL and key.
    with pytest.raises(ValueError) as raised:
        GroundlineCommissionMetric(
            api_url=None,
            api_key=None,
            source_field="summary",  # pyright: ignore[reportArgumentType]
        )
    # GroundlineSetupError is a ValueError too, so check it isn't that one.
    assert not isinstance(raised.value, sdk.GroundlineSetupError), raised.value
    assert "source_field" in str(raised.value), str(raised.value)


def test_the_url_and_key_can_only_be_passed_by_name():
    with pytest.raises(TypeError):
        GroundlineCommissionMetric(
            SECRET_KEY,  # pyright: ignore[reportCallIssue]
            "https://groundline.example.com",
        )


@pytest.mark.parametrize("key", [12345, b"bytes-key", object()])
def test_a_key_that_is_not_a_string_fails_naming_api_key(key: object):
    with pytest.raises(sdk.GroundlineSetupError, match="api_key"):
        GroundlineCommissionMetric(
            api_url="https://groundline.example.com",
            api_key=key,  # pyright: ignore[reportArgumentType]
        )


def test_the_threshold_is_fixed_at_the_pass_line(fake_groundline: FakeGroundline):
    metric = make_metric(fake_groundline)
    assert metric.threshold == 0.5
    with pytest.raises(AttributeError) as raised:
        metric.threshold = 0.8
    assert "0.5" in str(raised.value), str(raised.value)
    assert metric.threshold == 0.5


def test_a_metric_can_be_deep_copied_without_copying_the_key_out(
    fake_groundline: FakeGroundline,
):
    metric = make_metric(fake_groundline)
    copied = copy.deepcopy(metric)
    assert copied.api_key is metric.api_key
    assert SECRET_KEY not in repr(vars(copied))


def test_verbose_mode_prints_the_reason_disclaimer_and_source_field(
    fake_groundline: FakeGroundline, capsys: pytest.CaptureFixture[str]
):
    fake_groundline.reply(flagged_reply(), path=COMMISSIONS)
    metric = make_metric(fake_groundline, verbose_mode=True)

    metric.measure(make_test_case(retrieval_context=["The retrieved note."]))

    printed = capsys.readouterr().out
    for expected in (NAME, DISCLAIMER, "retrieval_context", '"Claim A."'):
        assert expected in printed, printed


def test_async_measuring_works_from_separate_event_loops(
    fake_groundline: FakeGroundline,
):
    metric = make_metric(fake_groundline)
    for _ in range(2):
        asyncio.run(metric.a_measure(make_test_case()))
    assert len(fake_groundline.requests_to(COMMISSIONS)) == 2


def test_evaluate_reports_the_metric_the_way_it_reports_a_built_in_one(
    fake_groundline: FakeGroundline, capsys: pytest.CaptureFixture[str]
):
    fake_groundline.reply(flagged_reply(), path=COMMISSIONS)
    case = make_test_case(summary="Same.", expected_output="Same.")

    evaluation = evaluate(
        [case], [make_metric(fake_groundline), ExactMatchMetric(verbose_mode=True)]
    )

    row = results_by_case(evaluation)["case"]
    ours, built_in = row[NAME], row["Exact Match"]
    assert (ours.score, ours.threshold, ours.success, ours.error) == (
        0.2,
        0.5,
        False,
        None,
    )
    assert ours.reason is not None and '"Claim A."' in ours.reason, ours.reason
    empty = {name for name, value in vars(ours).items() if value is None}
    built_in_empty = {name for name, value in vars(built_in).items() if value is None}
    # Ours also names where it ran in `evaluation_model`, as DeepEval's metrics
    # that call a model do. ExactMatchMetric calls none, so it leaves it empty.
    assert empty == built_in_empty - {"evaluation_model"}
    assert ours.evaluation_model == (
        f"groundline at {fake_groundline.url.removeprefix('http://')}, source: auto"
    )
    assert NAME in capsys.readouterr().out


def test_a_claim_with_square_brackets_doesnt_stop_the_printed_report(
    fake_groundline: FakeGroundline, capsys: pytest.CaptureFixture[str]
):
    # DeepEval prints the reason in its results table, which reads "[/day]" as
    # a closing tag. Left as it is, it raises an error after the evaluation.
    reply = commission_reply(flagged=True, score=0.2, claims=[claim("5 mg [/day]")])
    fake_groundline.reply(reply, path=COMMISSIONS)

    evaluation = evaluate([make_test_case()], [make_metric(fake_groundline)])

    [data] = results_by_case(evaluation)["case"].values()
    assert data.reason is not None and '"5 mg (/day)"' in data.reason, data.reason
    out = capsys.readouterr().out
    assert "(/day)" in out, out


def test_every_copy_evaluate_makes_reads_the_named_source_field(
    fake_groundline: FakeGroundline,
):
    case = make_test_case(retrieval_context=["Retrieved."], context=["The note."])

    evaluation = evaluate(
        [case], [make_metric(fake_groundline, source_field="context")]
    )

    assert results_by_case(evaluation)["case"][NAME].error is None
    [request] = fake_groundline.requests
    assert request.body == {"source": "The note.", "summary": "The summary."}


def test_every_result_evaluate_returns_carries_the_disclaimer(
    fake_groundline: FakeGroundline,
):
    evaluation = evaluate([make_test_case()], [make_metric(fake_groundline)])

    logs = results_by_case(evaluation)["case"][NAME].verbose_logs
    assert logs is not None and DISCLAIMER in logs, logs
    assert "Source read from: context" in logs, logs


@pytest.mark.parametrize("run_async", [True, False], ids=["async", "sync"])
def test_a_claim_the_evaluator_didnt_grade_goes_through_evaluate(
    fake_groundline: FakeGroundline, run_async: bool
):
    # A missing severity is a valid answer. If the reason couldn't handle it,
    # a TypeError would make DeepEval pay for the evaluation a second time.
    fake_groundline.reply(
        commission_reply(
            flagged=False,
            score=1.0,
            claims=[claim("Claim A.", severity=None, verdict="unsupported")],
        ),
        path=COMMISSIONS,
    )

    evaluation = evaluate(
        [make_test_case()],
        [make_metric(fake_groundline)],
        async_config=AsyncConfig(run_async=run_async),
    )

    result = results_by_case(evaluation)["case"][NAME]
    assert (result.success, result.error) == (True, None)
    assert result.reason is not None, result.reason
    assert '1. (ungraded, unsupported) "Claim A."' in result.reason, result.reason
    assert len(fake_groundline.requests) == 1


@pytest.mark.parametrize("run_async", [True, False], ids=["async", "sync"])
def test_a_test_case_without_a_summary_is_skipped_when_asked(
    fake_groundline: FakeGroundline, run_async: bool
):
    evaluation = evaluate(
        [make_test_case(summary="")],
        [make_metric(fake_groundline)],
        async_config=AsyncConfig(run_async=run_async),
        error_config=ErrorConfig(skip_on_missing_params=True),
    )

    assert fake_groundline.requests == []
    assert NAME not in results_by_case(evaluation).get("case", {})


@pytest.mark.parametrize(
    ("field", "value"),
    [("severity", "high"), ("verdict", "partial"), ("statement", None)],
    ids=str,
)
def test_an_answer_it_cant_use_is_recorded_as_an_error_after_one_paid_call(
    fake_groundline: FakeGroundline, field: str, value: object
):
    reply = flagged_reply()
    reply["findings"][0][field] = value
    fake_groundline.reply(reply, path=COMMISSIONS)

    evaluation = evaluate(
        [make_test_case()],
        [make_metric(fake_groundline)],
        error_config=ErrorConfig(ignore_errors=True),
    )

    assert len(fake_groundline.requests) == 1
    result = results_by_case(evaluation)["case"][NAME]
    assert result.success is False
    assert result.error is not None and field in result.error, result.error


def test_the_api_key_stays_out_of_the_metric_and_the_report(
    fake_groundline: FakeGroundline, capsys: pytest.CaptureFixture[str]
):
    metric = make_metric(fake_groundline, verbose_mode=True)
    assert SECRET_KEY not in repr(metric)
    assert SECRET_KEY not in str(metric)
    assert SECRET_KEY not in repr(vars(metric))
    try:
        pickled = pickle.dumps(metric)
    except TypeError:
        pass
    else:
        assert SECRET_KEY.encode() not in pickled

    evaluation = evaluate([make_test_case()], [metric])

    assert SECRET_KEY not in repr(evaluation)
    captured = capsys.readouterr()
    assert SECRET_KEY not in captured.out + captured.err
    for path in Path.cwd().rglob("*"):
        if path.is_file():
            assert SECRET_KEY not in path.read_text(errors="replace"), path


def test_an_error_from_the_api_does_not_contain_the_api_key(
    fake_groundline: FakeGroundline,
):
    fake_groundline.reply({"detail": "Invalid API key."}, status=401, path=COMMISSIONS)

    with pytest.raises(sdk.AuthenticationError) as raised:
        make_metric(fake_groundline).measure(make_test_case())

    assert SECRET_KEY not in str(raised.value)
    assert SECRET_KEY not in repr(raised.value)
