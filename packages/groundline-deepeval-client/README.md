# groundline-deepeval-client

Two [DeepEval](https://github.com/confident-ai/deepeval) metrics that send each
test case's summary and source to a groundline deployment:

- `GroundlineOmissionMetric` reports omissions: facts the summary leaves out or
  only partly includes.
- `GroundlineCommissionMetric` reports the claims in the summary that groundline
  couldn't find in the source (see [The commission metric](#the-commission-metric)).

They appear in your `evaluate()` report next to your other metrics, and you can
use either one or both.

## Disclaimer

groundline's results help a person review a summary. A summary that isn't
flagged can still leave out or misstate important facts, so check it before
relying on it. You're responsible for any decision made using groundline's
results. groundline is provided "as is", and its authors accept no liability for
outcomes from its use (see sections 7 and 8 of the Apache License 2.0).

The API's built-in clinical profile adds a disclaimer sentence after the first
one: "They aren't medical advice or a clinical decision." See
[The disclaimer](#the-disclaimer) for where the metrics show the full text.

## Install

You need Python 3.13 or later and DeepEval 3.7 or later, below 5. The package
and the groundline SDK (`groundline-client`) it uses aren't on PyPI yet, so
install them from a checkout of the groundline repository. Replace
`path/to/groundline` with the folder you cloned it into.

With pip, in the environment that has DeepEval, name both folders:

<!-- not run: installs the package -->
```sh
pip install path/to/groundline/packages/groundline-client path/to/groundline/packages/groundline-deepeval-client
```

or, in a project managed with uv, which finds the SDK in the same checkout:

<!-- not run: installs the package -->
```sh
uv add path/to/groundline/packages/groundline-deepeval-client
```

Either way, your DeepEval stays as it is. If DeepEval is missing or its version
isn't supported, importing the package raises an `ImportError` that gives this
command:

<!-- not run: installs DeepEval -->
```sh
pip install "deepeval>=3.7,<5"
```

DeepEval 3.7.0 to 4.1.6 fail on import when `sentry-sdk` 3 is installed
(`TypeError: Unknown option 'profiles_sample_rate'`). Set
`DEEPEVAL_TELEMETRY_OPT_OUT=1` or install `sentry-sdk<3`.

## Connect

Set your deployment's URL and API key as environment variables:

<!-- not run: sets your own values -->
```sh
export GROUNDLINE_API_URL="https://groundline.example.com"
export GROUNDLINE_API_KEY="..."
```

You can also pass them as `api_url=` and `api_key=` when you create a metric;
those take precedence over the variables. If either is missing or unusable,
creating the metric raises the SDK's `GroundlineSetupError`, which names it.

Read the key from your secret store or environment, and keep it out of your code
and command line, where it would end up in git or your shell history. In CI,
pass it to the job as `GROUNDLINE_API_KEY` from your CI's secret store. The
metric never shows the key in DeepEval's report, saved results or error
messages.

### A server on your machine

To use a groundline server running on your own machine over `http://`, create
each metric with `allow_insecure_http=True`:

<!-- not run: needs a groundline server on your machine -->
```python
GroundlineOmissionMetric(allow_insecure_http=True)
GroundlineCommissionMetric(allow_insecure_http=True)
```

The metric then accepts an `http://` URL whose host is `localhost`, `127.0.0.1`
or `[::1]`. Without the argument, creating the metric with an `http://` URL
raises `GroundlineSetupError`. No environment variable can turn this on, so
anyone reading your code can see the choice.

`http://` sends your API key unencrypted, so a server on any other host needs
`https://`, even with the argument. That includes `host.docker.internal`, so
DeepEval running in a container can't reach a server on its host over
`http://`. The SDK guide has the details:
[HTTP for a server on your machine](../groundline-client/README.md#http-for-a-server-on-your-machine).

## Run an evaluation

<!-- not run: needs a groundline deployment -->
```python
from deepeval import evaluate
from deepeval.test_case import LLMTestCase
from groundline_deepeval_client import GroundlineOmissionMetric

# What your app summarized: here, a scribe's visit transcript.
transcript = (
    "Doctor: You can go home today, on day 3. "
    "You're allergic to penicillin, so don't take amoxicillin."
)

test_case = LLMTestCase(
    input=transcript,  # the text your app summarized
    actual_output="Patient discharged on day 3.",  # the summary your app wrote
)

evaluate([test_case], [GroundlineOmissionMetric()])
```

The report shows a "Groundline Omission" row with a score, the threshold, PASS
or FAIL, and the omitted facts, such as "Omitted: The patient is allergic to
penicillin."

This test case is set up the way DeepEval's `SummarizationMetric` expects, so
you can add `GroundlineOmissionMetric()` to test cases you already run with it.

Each metric usually runs one paid evaluation on your groundline deployment for
each test case. It can run up to 3 when the deployment takes too long to answer
(a 504): the SDK tries the request again, and each attempt pays for the model
calls again (see
[Retries and time limits](../groundline-client/README.md#retries-and-time-limits)).
The metrics don't let you change the SDK's retry settings yet.

`evaluate()` runs up to 20 test cases at once by default. To run fewer at a
time, for example to stay under your deployment's rate limit, pass
`async_config=AsyncConfig(max_concurrent=5)`, with `AsyncConfig` imported from
`deepeval.evaluate`. With fewer at a time, the run takes longer, so check
that it still fits in DeepEval's [time limits](#time-limits).

DeepEval keeps copies of your test cases and results in these places:

- `.deepeval/` in the folder you run from, after every run. It holds each test
  case's fields, including the source and summary, and each metric's reason,
  which for these metrics lists the omitted facts or the claims not found in
  the source, with words from the summary.
- Your terminal, and so your CI logs. DeepEval 4.3.7 prints the `input` and
  `actual_output` of each failing test case, and DeepEval 3.7 prints every
  field of every test case.
- Any HTML or Markdown report you ask for with
  `DisplayConfig(file_output_dir=...)`.
- Confident AI, if you're logged in there.

Use test data you're allowed to store in all of these places.

## Where the source comes from

The summary is the test case's `actual_output`. The source is read from the
first of these fields that has text:

1. `retrieval_context`, which `FaithfulnessMetric` reads
2. `context`, which `HallucinationMetric` reads
3. `input`, which `SummarizationMetric` reads

A test case written for any of those metrics works as it is. Several items in
one field are joined into one source. If the summary or the source is empty,
the metric raises an error that says which field is empty. With
`ErrorConfig(skip_on_missing_params=True)`, DeepEval skips that test case
instead, as it does for its own metrics.

Test cases for `FaithfulnessMetric` and `HallucinationMetric` keep a prompt in
`input`. If such a test case has nothing in its context fields, the metric
checks the summary against the prompt, so put the source in `context` for
those test cases.

To read only one field, name it with `source_field`, which both metrics take:

<!-- not run: a fragment -->
```python
GroundlineOmissionMetric(source_field="context")
```

`source_field` takes `"retrieval_context"`, `"context"` or `"input"`.

Each metric's "evaluation model" in DeepEval's report names the server and the
source field, such as `groundline at api.example.com, source: context`.
DeepEval's cache (`use_cache=True`) compares it too, so a rerun after changing
the server or `source_field` runs new evaluations instead of showing the old
results.

## Pass or fail

For both metrics, a test case passes when groundline doesn't flag its summary. The score runs from
0 to 1, higher is better, and a flagged summary scores below 0.5.

The report's Threshold column shows 0.50 for these metrics, the score that
separates flagged summaries from the rest. You can't change it: any other value
would pass or fail summaries differently from groundline's own decision.
groundline flags a summary using its own threshold for flagging.

## The commission metric

`GroundlineCommissionMetric` reports the claims in each summary that
groundline's commission evaluator couldn't find in the source. It takes the same settings as
`GroundlineOmissionMetric`, reads the source and summary from the same fields,
passes or fails the same way and raises the same errors. To run both on the
same test cases:

<!-- not run: needs a groundline deployment -->
```python
from groundline_deepeval_client import (
    GroundlineCommissionMetric,
    GroundlineOmissionMetric,
)

evaluate(test_cases, [GroundlineOmissionMetric(), GroundlineCommissionMetric()])
```

Each metric gets its own row and runs its own evaluation for each test case. The
commission metric runs the API's default commission preset, `commission_quick`,
and doesn't let you choose another one yet.

The report's "Groundline Commission" row gives a reason like this one:

<!-- not run: an example reason -->
```text
The commission_quick evaluator couldn't find 2 claims in the source, most important first:
1. (critical, contradicted) "Motrin 800 mg every 6 hours for a week"
2. (supporting, unsupported) "The patient has a fever"
A flag means the summary needs a look, not that a statement is wrong.
```

- Each claim is quoted from the summary, on its own line, most important
  first. Square brackets in a claim are shown as round ones and `|` as `/`,
  because DeepEval's report would otherwise misread them.
- The first word in parentheses is the claim's severity: critical, supporting
  or peripheral, or `ungraded` if the evaluator didn't grade it. Only critical
  claims count toward flagging, so a summary can pass and still list claims.
  Its reason then leaves out the last line.
- The second is its commission verdict: `unsupported` when the evaluator
  didn't find the claim in the source, and `contradicted` when it read the
  source as saying otherwise. Neither means the claim is wrong, so check both
  kinds the same way.
- "The commission_quick evaluator listed no claims to check." means the
  evaluator listed none. It lists only the claims it couldn't find, so this
  doesn't mean the source supports every statement.

## The disclaimer

Each result's `verbose_logs` holds the disclaimer and the field the source was
read from. DeepEval saves `verbose_logs` in `.deepeval/` and uploads it to
Confident AI, which shows it in the "Verbose logs" panel. In the results that
`evaluate()` returns, it's at `result.test_results[i].metrics_data[j].verbose_logs`.

DeepEval doesn't print `verbose_logs` in the terminal, and its HTML and Markdown
reports leave it out. To see the disclaimer in the terminal, create the metric
with `verbose_mode=True`. Each evaluation then prints the disclaimer, the source
field, the score and the reason.

When you call `measure()` yourself, the metric's `disclaimer` attribute also
holds the disclaimer.

## Time limits

DeepEval puts two time limits on `evaluate()`, on top of the SDK's own:

- Each test case gets 180 seconds, including the SDK's retries.
- When `evaluate()` runs async, which is the default, the whole run gets about
  207 seconds: the 180 seconds for one test case plus a 27-second buffer. It
  gets no extra time for more test cases. `evaluate()` runs 20 test cases at a
  time by default, and the rest wait their turn, so a large run can stop partway
  even when every test case is quick. DeepEval tracks this as a bug
  ([deepeval#3380](https://github.com/confident-ai/deepeval/issues/3380)).

When either limit runs out, DeepEval stops the run with its own
`TimeoutError`, not `GroundlineTimeoutError`. The evaluations it already sent
are still paid for.

A run fits when the number of rounds times the time each evaluation takes
stays under 207 seconds. With both groundline metrics, an async run sends a
test case's two evaluations at the same time, so use the slower one's time. The number of rounds is the number of test cases
divided by `max_concurrent`, rounded up. For example, 100 test cases run 20 at
a time take 5 rounds. At 60 seconds per evaluation that's 300 seconds, so the
run stops partway.

To give a run more time, set DeepEval's limit for one test case to at least
the number of rounds times the time per evaluation, in seconds. For the
100 test cases above, that's 5 × 60 = 300:

<!-- not run: sets your own value -->
```sh
export DEEPEVAL_PER_TASK_TIMEOUT_SECONDS_OVERRIDE=300
```

Each test case then gets 300 seconds, and the whole run gets 345: the
300 seconds plus a 45-second buffer, which is 15% of 300.

To turn DeepEval's time limits off instead, set `DEEPEVAL_DISABLE_TIMEOUTS=1`.
The SDK still stops each evaluation after 180 seconds (see
[Retries and time limits](../groundline-client/README.md#retries-and-time-limits)).

## Errors

The metric raises the SDK's errors, such as `AuthenticationError` for a rejected
key or `GroundlineTimeoutError` for an evaluation that took too long. All of them
subclass `GroundlineError` (see the
[SDK guide](../groundline-client/README.md#errors)). The SDK retries temporary
failures first. An answer that doesn't make sense, such as a flagged summary
scoring 0.5 or more, or a claim with a severity the metric doesn't know, also
raises a `GroundlineError`.

Under `evaluate()`, DeepEval's own time limits can stop a slow run first, with
its `TimeoutError` (see [Time limits](#time-limits)).

An error stops the `evaluate()` run. To record it on that test case and carry on
with the rest, use DeepEval's error setting:

<!-- not run: a fragment -->
```python
from deepeval.evaluate import ErrorConfig

evaluate(
    test_cases,
    [GroundlineOmissionMetric(), GroundlineCommissionMetric()],
    error_config=ErrorConfig(ignore_errors=True),
)
```
