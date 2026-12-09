"""The omission metric, created by hand and run by DeepEval's `evaluate()`.

`evaluate()` measures a copy of each metric for each test case, never the
object the developer created, so tests of a run read its results.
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
from deepeval.evaluate import AsyncConfig, CacheConfig, ErrorConfig
from deepeval.evaluate.types import EvaluationResult
from deepeval.metrics import ExactMatchMetric
from deepeval.test_case import LLMTestCase
from deepeval.test_run import MetricData
from fake_groundline import (
    API_KEY_VARIABLE,
    DISCLAIMER,
    URL_VARIABLE,
    FakeGroundline,
    finding,
    omission_reply,
)
from groundline_deepeval_client import GroundlineOmissionMetric

# When a test fails, pytest's report prints the value of every fixture the
# test used. If the API key came from a fixture, a failing test's report
# would include the key. The tests in this file check that the key never
# appears in output, so a printed key would look like a leak. Pytest doesn't
# print variables defined at the top of a file, so the key is defined here.
SECRET_KEY = "test-key-not-a-real-secret"  # betterleaks:allow a dummy value


def make_metric(
    fake: FakeGroundline,
    *,
    source_field: Literal["retrieval_context", "context", "input"] | None = None,
    verbose_mode: bool = False,
) -> GroundlineOmissionMetric:
    # The fake server uses http:// on this machine, which the SDK accepts only
    # with allow_insecure_http=True.
    return GroundlineOmissionMetric(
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
        GroundlineOmissionMetric(api_url=api_url, api_key=api_key)
    message = str(raised.value)
    assert named in message and not_named not in message, message
    assert SECRET_KEY not in message, message


def test_the_url_and_key_can_come_from_environment_variables(
    fake_groundline: FakeGroundline, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(URL_VARIABLE, fake_groundline.url)
    monkeypatch.setenv(API_KEY_VARIABLE, SECRET_KEY)

    GroundlineOmissionMetric(allow_insecure_http=True).measure(make_test_case())

    [request] = fake_groundline.requests
    assert request.headers["authorization"] == f"Bearer {SECRET_KEY}"


def test_an_http_url_fails_when_the_metric_is_created_without_the_opt_in(
    fake_groundline: FakeGroundline,
):
    # The SDK sends the API key over http:// only when the code says so, and
    # the metric passes that choice on without turning it on itself.
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        GroundlineOmissionMetric(api_url=fake_groundline.url, api_key=SECRET_KEY)
    assert "allow_insecure_http=True" in str(raised.value), str(raised.value)
    assert fake_groundline.requests == []


def test_measuring_sends_the_test_case_and_sets_the_result_quietly(
    fake_groundline: FakeGroundline, capsys: pytest.CaptureFixture[str]
):
    fake_groundline.reply(
        omission_reply(flagged=True, score=0.25, findings=[finding("Fact A.")])
    )
    metric = make_metric(fake_groundline)

    score = metric.measure(
        make_test_case(summary="The summary.", context=["The note."])
    )

    [request] = fake_groundline.requests
    assert request.body == {"source": "The note.", "summary": "The summary."}
    assert (score, metric.score, metric.success) == (0.25, 0.25, False)
    assert metric.is_successful() is False
    assert metric.reason is not None and "Fact A." in metric.reason, metric.reason
    assert metric.disclaimer == DISCLAIMER
    assert capsys.readouterr().out == ""


def test_an_evaluation_that_fails_leaves_no_result_from_the_one_before_it(
    fake_groundline: FakeGroundline,
):
    # A metric measured by hand can be used again. If the second evaluation
    # raises, its result must not be the first evaluation's pass.
    metric = make_metric(fake_groundline)
    metric.measure(make_test_case())
    assert metric.is_successful() is True

    with pytest.raises(ValueError):
        metric.measure(make_test_case(context=None, input=" "))

    assert (metric.score, metric.success, metric.reason) == (None, None, None)
    assert metric.is_successful() is False


def test_an_error_left_by_an_earlier_run_doesnt_fail_a_later_evaluation(
    fake_groundline: FakeGroundline,
):
    # A synchronous evaluate() with ignore_errors=True measures the developer's
    # own metric, not a copy, and leaves its error on it. A later evaluation that
    # succeeds should report a pass, not that old error.
    metric = make_metric(fake_groundline)
    metric.error = "GroundlineError: an error from an earlier run."

    metric.measure(make_test_case())

    assert metric.error is None
    assert metric.is_successful() is True


def test_an_unknown_source_field_fails_when_the_metric_is_created(
    fake_groundline: FakeGroundline,
):
    with pytest.raises(ValueError) as raised:
        GroundlineOmissionMetric(
            api_url=fake_groundline.url,
            api_key=SECRET_KEY,
            source_field="summary",  # pyright: ignore[reportArgumentType]
        )
    message = str(raised.value)
    for named in ("retrieval_context", "context", "input", "summary"):
        assert named in message, message
    # Tools such as pytest --showlocals, Rich and Sentry print a traceback's
    # local variables. The key there should be hidden, never in plain text.
    with_locals = "".join(
        traceback.TracebackException.from_exception(
            raised.value, capture_locals=True
        ).format()
    )
    assert SECRET_KEY not in with_locals


def test_the_url_and_key_can_only_be_passed_by_name():
    with pytest.raises(TypeError):
        GroundlineOmissionMetric(
            SECRET_KEY,  # pyright: ignore[reportCallIssue]
            "https://groundline.example.com",
        )


@pytest.mark.parametrize("key", [12345, b"bytes-key", object()])
def test_a_key_that_is_not_a_string_fails_naming_api_key(key: object):
    with pytest.raises(sdk.GroundlineSetupError, match="api_key"):
        GroundlineOmissionMetric(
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
    # copy.deepcopy falls back to pickling, which the key's wrapper refuses.
    metric = make_metric(fake_groundline)
    copied = copy.deepcopy(metric)
    assert copied.api_key is metric.api_key
    assert SECRET_KEY not in repr(vars(copied))


def test_verbose_mode_prints_the_disclaimer_and_where_the_source_came_from(
    fake_groundline: FakeGroundline, capsys: pytest.CaptureFixture[str]
):
    metric = make_metric(fake_groundline, verbose_mode=True)

    metric.measure(make_test_case(retrieval_context=["The retrieved note."]))

    printed = capsys.readouterr().out
    assert DISCLAIMER in printed, printed
    assert "retrieval_context" in printed, printed


def test_async_measuring_works_from_separate_event_loops(
    fake_groundline: FakeGroundline,
):
    # A connection kept from one event loop fails in the next with "Event loop
    # is closed", so each evaluation has to open and close its own.
    metric = make_metric(fake_groundline)
    for _ in range(2):
        asyncio.run(metric.a_measure(make_test_case()))
    assert len(fake_groundline.requests) == 2


def results_by_case(evaluation: EvaluationResult) -> dict[str, dict[str, MetricData]]:
    """Map each test case's name to its results, keyed by metric name."""
    return {
        result.name: {data.name: data for data in result.metrics_data or []}
        for result in evaluation.test_results
    }


def test_evaluate_reports_the_metric_the_way_it_reports_a_built_in_one(
    fake_groundline: FakeGroundline, capsys: pytest.CaptureFixture[str]
):
    fake_groundline.reply(
        omission_reply(
            flagged=True,
            score=0.25,
            evaluator="omission_all_opus",
            findings=[
                finding("Fact A.", severity="critical", verdict="absent"),
                finding("Fact B.", severity="supporting", verdict="partial"),
            ],
        )
    )
    case = make_test_case(summary="Same.", expected_output="Same.")

    # Our metric fills verbose_logs on every evaluation, as SummarizationMetric
    # does. ExactMatchMetric fills it only with verbose_mode on, so it's on here.
    evaluation = evaluate(
        [case], [make_metric(fake_groundline), ExactMatchMetric(verbose_mode=True)]
    )

    row = results_by_case(evaluation)["case"]
    ours, built_in = row["Groundline Omission"], row["Exact Match"]
    assert (ours.score, ours.threshold, ours.success, ours.error) == (
        0.25,
        0.5,
        False,
        None,
    )
    # DeepEval keeps the reason's line breaks in the result it saves.
    assert ours.reason == (
        "The omission_all_opus evaluator found 2 omissions, most important first:\n"
        "1. (critical, absent) Fact A.\n"
        "2. (supporting, partial) Fact B."
    ), ours.reason
    # DeepEval shows a metric's evaluation_model in its report, and prints
    # "using None" when it's empty. ExactMatchMetric leaves it empty because it
    # calls no model.
    assert (ours.evaluation_model, built_in.evaluation_model) == ("groundline", None)
    # DeepEval builds each row of its report from these result fields. This
    # check passes when our metric leaves empty the same fields as the
    # built-in metric, apart from evaluation_model. If ours left out another
    # field the built-in metric fills in, or filled in one it leaves out, our
    # row would look different.
    empty = {name for name, value in vars(ours).items() if value is None}
    built_in_empty = {name for name, value in vars(built_in).items() if value is None}
    assert empty == built_in_empty - {"evaluation_model"}
    assert "Groundline Omission" in capsys.readouterr().out


def test_a_built_in_metric_gets_the_same_results_beside_this_one(
    fake_groundline: FakeGroundline,
):
    # The fake API flags the summary "Flagged." and not the summary "Not
    # flagged.", so our metric fails the first test case and passes the
    # second. ExactMatchMetric gives the opposite results, because only the
    # first test case's summary matches its expected output. evaluate() makes
    # a separate copy of our metric for each test case. If the copies shared
    # their results, one test case would show the other's pass or fail, and
    # the last two assertions would fail.
    fake_groundline.reply(omission_reply(flagged=True, score=0.25), summary="Flagged.")
    fake_groundline.reply(
        omission_reply(flagged=False, score=0.9), summary="Not flagged."
    )
    cases = [
        make_test_case("flagged", summary="Flagged.", expected_output="Flagged."),
        make_test_case("not flagged", summary="Not flagged.", expected_output="Other."),
    ]

    alone = results_by_case(evaluate(cases, [ExactMatchMetric()]))
    together = results_by_case(
        evaluate(cases, [ExactMatchMetric(), make_metric(fake_groundline)])
    )

    for name in ("flagged", "not flagged"):
        assert vars(together[name]["Exact Match"]) == vars(alone[name]["Exact Match"])
    assert together["flagged"]["Groundline Omission"].success is False
    assert together["not flagged"]["Groundline Omission"].success is True


def test_every_copy_evaluate_makes_reads_the_named_source_field(
    fake_groundline: FakeGroundline,
):
    # evaluate() builds each copy from the arguments the metric was created
    # with, so a copy that lost source_field would read retrieval_context, and
    # one that lost allow_insecure_http would refuse the fake's http:// URL.
    case = make_test_case(retrieval_context=["Retrieved."], context=["The note."])

    evaluation = evaluate(
        [case], [make_metric(fake_groundline, source_field="context")]
    )

    assert results_by_case(evaluation)["case"]["Groundline Omission"].error is None
    [request] = fake_groundline.requests
    assert request.body == {"source": "The note.", "summary": "The summary."}


def test_a_cached_rerun_reuses_the_result_without_calling_the_api(
    fake_groundline: FakeGroundline,
):
    # With the cache on, a rerun doesn't measure the test case again: DeepEval
    # copies the saved result onto the metric, including its threshold of 0.5.
    # A metric that refused that assignment stopped the run.
    fake_groundline.reply(omission_reply(flagged=True, score=0.25))
    cache = CacheConfig(use_cache=True, write_cache=True)

    first, second = (
        results_by_case(
            evaluate(
                [make_test_case()], [make_metric(fake_groundline)], cache_config=cache
            )
        )["case"]["Groundline Omission"]
        for _ in range(2)
    )

    assert len(fake_groundline.requests) == 1
    assert (second.score, second.success, second.error) == (0.25, False, None)
    assert (first.score, first.success) == (second.score, second.success)


def test_every_result_evaluate_returns_carries_the_disclaimer(
    fake_groundline: FakeGroundline,
):
    # DeepEval returns, saves and uploads each metric's verbose_logs, but not
    # the metric's own disclaimer attribute. Without verbose_mode the console
    # doesn't show the disclaimer, so a reader of the saved results would see
    # it only here.
    evaluation = evaluate([make_test_case()], [make_metric(fake_groundline)])

    logs = results_by_case(evaluation)["case"]["Groundline Omission"].verbose_logs
    assert logs is not None and DISCLAIMER in logs, logs
    assert "Source read from: context" in logs, logs


@pytest.mark.parametrize("run_async", [True, False], ids=["async", "sync"])
def test_a_test_case_without_a_summary_is_skipped_when_asked(
    fake_groundline: FakeGroundline, run_async: bool
):
    # With skip_on_missing_params=True, DeepEval's own metrics skip a test
    # case that lacks a field they need. When this metric raised a plain
    # ValueError instead, the run stopped.
    evaluation = evaluate(
        [make_test_case(summary="")],
        [make_metric(fake_groundline)],
        async_config=AsyncConfig(run_async=run_async),
        error_config=ErrorConfig(skip_on_missing_params=True),
    )

    assert fake_groundline.requests == []
    assert "Groundline Omission" not in results_by_case(evaluation).get("case", {})


def test_a_malformed_answer_is_recorded_as_an_error_after_one_paid_call(
    fake_groundline: FakeGroundline,
):
    # With ignore_errors=True, a bad answer should cost one evaluation and
    # show as an error on its test case. When the metric raised a TypeError
    # instead, DeepEval called it a second time (a second paid evaluation),
    # and the second TypeError stopped the run.
    reply = omission_reply(flagged=True, score=0.25, findings=[finding("Fact A.")])
    reply["findings"][0]["statement"] = None
    fake_groundline.reply(reply)

    evaluation = evaluate(
        [make_test_case()],
        [make_metric(fake_groundline)],
        error_config=ErrorConfig(ignore_errors=True),
    )

    assert len(fake_groundline.requests) == 1
    result = results_by_case(evaluation)["case"]["Groundline Omission"]
    assert result.success is False
    assert result.error is not None and "statement" in result.error, result.error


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
        # A metric that can't be pickled can't put the key into pickled
        # bytes, so refusing is as safe as leaving the key out.
        pass
    else:
        assert SECRET_KEY.encode() not in pickled

    evaluation = evaluate([make_test_case()], [metric])

    assert SECRET_KEY not in repr(evaluation)
    captured = capsys.readouterr()
    assert SECRET_KEY not in captured.out + captured.err
    # DeepEval saves each run's results under .deepeval/ in the current folder.
    for path in Path.cwd().rglob("*"):
        if path.is_file():
            assert SECRET_KEY not in path.read_text(errors="replace"), path


def test_an_error_from_the_api_does_not_contain_the_api_key(
    fake_groundline: FakeGroundline,
):
    fake_groundline.reply({"detail": "Invalid API key."}, status=401)

    with pytest.raises(sdk.AuthenticationError) as raised:
        make_metric(fake_groundline).measure(make_test_case())

    assert SECRET_KEY not in str(raised.value)
    assert SECRET_KEY not in repr(raised.value)
