# groundline-deepeval-client

A [DeepEval](https://github.com/confident-ai/deepeval) metric that sends each
test case's summary and source to a groundline deployment and reports its
omissions: facts the summary leaves out or only partly includes. It appears in
your `evaluate()` report next to your other metrics.

## Disclaimer

groundline's results help a person review a summary. A summary that isn't
flagged can still leave out or misstate important facts, so check it before
relying on it. You're responsible for any decision made using groundline's
results. groundline is provided "as is", and its authors accept no liability for
outcomes from its use (see sections 7 and 8 of the Apache License 2.0).

The API's built-in clinical profile adds a disclaimer sentence after the first
one: "They aren't medical advice or a clinical decision." See
[The disclaimer](#the-disclaimer) for where the metric shows the full text.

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

You can also pass them as `api_url=` and `api_key=` when you create the metric;
those take precedence over the variables. If either is missing or unusable,
creating the metric raises the SDK's `GroundlineSetupError`, which names it.

Read the key from your secret store or environment, and keep it out of your code
and command line, where it would end up in git or your shell history. In CI,
pass it to the job as `GROUNDLINE_API_KEY` from your CI's secret store. The
metric never shows the key in DeepEval's report, saved results or error
messages.

### A server on your machine

To use a groundline server running on your own machine over `http://`, create
the metric with `allow_insecure_http=True`:

<!-- not run: needs a groundline server on your machine -->
```python
GroundlineOmissionMetric(allow_insecure_http=True)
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
    "Doctor: You can go home today, on day three. "
    "You're allergic to penicillin, so don't take amoxicillin."
)

test_case = LLMTestCase(
    input=transcript,  # the text your app summarized
    actual_output="Patient discharged on day three.",  # the summary your app wrote
)

evaluate([test_case], [GroundlineOmissionMetric()])
```

The report shows a "Groundline Omission" row with a score, the threshold, PASS
or FAIL, and a reason that lists each omission:

```text
The omission_all_opus evaluator found 1 omission:
1. (critical, absent) The patient is allergic to penicillin.
```

[Reading the reason](#reading-the-reason) explains each part.

This test case is set up the way DeepEval's `SummarizationMetric` expects, so
you can add `GroundlineOmissionMetric()` to test cases you already run with it.

Each test case usually runs one paid evaluation on your groundline deployment.
It can run up to 3 when the deployment takes too long to answer (a 504): the SDK
tries the request again, and each attempt pays for the model calls again (see
[Retries and time limits](../groundline-client/README.md#retries-and-time-limits)).
The metric doesn't let you change the SDK's retry settings yet.

`evaluate()` runs up to 20 test cases at once by default. To run fewer at a
time, for example to stay under your deployment's rate limit, pass
`async_config=AsyncConfig(max_concurrent=5)`, with `AsyncConfig` imported from
`deepeval.evaluate`. With fewer at a time, the run takes longer, so check
that it still fits in DeepEval's [time limits](#time-limits).

DeepEval keeps copies of your test cases and results in these places:

- `.deepeval/` in the folder you run from, after every run. It holds each test
  case's fields, including the source and summary, and each metric's reason,
  which for this metric lists the omitted facts.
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

To read only one field, name it with `source_field`:

<!-- not run: a fragment -->
```python
GroundlineOmissionMetric(source_field="context")
```

`source_field` takes `"retrieval_context"`, `"context"` or `"input"`.

DeepEval's cache (`use_cache=True`) doesn't notice a change to `source_field` or
to the URL, so a rerun after changing either can show the old results. Turn
the cache off for that run.

## Pass or fail

A test case passes when groundline doesn't flag its summary. The score runs from
0 to 1, higher is better, and a flagged summary scores below 0.5.

The report's Threshold column shows 0.50 for this metric, the score that
separates flagged summaries from the rest. You can't change it: any other value
would pass or fail summaries differently from groundline's own decision.
groundline flags a summary using its own threshold for flagging.

## Reading the reason

The reason's first line names the evaluator that ran and counts the omissions.
Each omission then gets its own numbered line, with two labels and the fact:

```text
The omission_all_opus evaluator found 2 omissions, most important first:
1. (critical, absent) The patient is allergic to penicillin.
2. (supporting, partial) Patient is being discharged home on day three.
```

- The first label is the severity: how much it would matter to leave the fact
  out. It's critical, supporting or peripheral. The lines come in the order
  groundline sends them: critical first, then supporting, then peripheral.
- The second label says how much of the fact the summary records: `absent`
  when the summary leaves the fact out, and `partial` when it records only
  part of it.
- An evaluator whose configuration skips grading sends omissions without a
  severity. Their lines show only the second label, such as `1. (absent) …`.
  With two or more omissions, the first line ends "not ranked by importance"
  instead of "most important first".
- Square brackets in a fact show as round ones, such as `(per chart)`.
  DeepEval 4.3.7's terminal report reads square brackets as formatting, so it
  would drop the text or stop the run.
- A `|` in a fact shows as `/`. DeepEval's Markdown report puts the reason in a
  table cell, and a `|` would end the cell and hide the rest of the reason.
- With no omissions, the reason is the first line alone: "The omission_all_opus
  evaluator found no omissions."

DeepEval 4.3.7 also reads square brackets in a test case's `input` and
`actual_output` as formatting. Text such as `[/day]` makes `evaluate()` stop
with a `MarkupError` after every evaluation has been paid for:

- The terminal report shows each failing test case's text, so that text can
  stop the run. A passing test case shrinks to one line and can't, unless you
  pass `truncate_passing_cases=False`.
- The HTML report from `file_output_dir` shows every test case in full, so any
  test case's text can stop the run while DeepEval writes the report. The
  Markdown report isn't affected.

To avoid it, pass `display_config=DisplayConfig(print_results=False)`, with
`DisplayConfig` imported from `deepeval.evaluate`, and read the results that
`evaluate()` returns. The setting turns off the HTML or Markdown report from
`file_output_dir` as well. DeepEval tracks a fix in
[issue 3642](https://github.com/confident-ai/deepeval/issues/3642).

### How each tool shows the lines

DeepEval 4.3.7's terminal report puts the lines one under another in the
Reason column of its results table:

```text
Status ┃ Metric              ┃ Score ┃ Threshold ┃ Reason
━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━╇━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
 FAIL  │ Groundline Omission │ 0.25  │ 0.50      │ The omission_all_opus evaluator found 2 omissions, most important first:
       │                     │       │           │ 1. (critical, absent) The patient is allergic to penicillin.
       │                     │       │           │ 2. (supporting, partial) Patient is being discharged home on day three.
```

DeepEval 3.7 and 4.0 print the reason inside the metric's bullet, so the
lines after the first start at the left margin:

```text
  - ❌ Groundline Omission (score: 0.25, threshold: 0.5, strict: False, evaluation model: groundline, reason: The omission_all_opus evaluator found 2 omissions, most important first:
1. (critical, absent) The patient is allergic to penicillin.
2. (supporting, partial) Patient is being discharged home on day three., error: None)
```

Confident AI shows the reason on one cut-off line in the test case's row:

```text
The omission_all_opus evaluator found 2 omissions, most important first: 1. (critical, a…
```

Expanding the result shows each line, as in the example at the top of this
section.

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
stays under 207 seconds. The number of rounds is the number of test cases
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
scoring 0.5 or more, also raises a `GroundlineError`.

Under `evaluate()`, DeepEval's own time limits can stop a slow run first, with
its `TimeoutError` (see [Time limits](#time-limits)).

An error stops the `evaluate()` run. To record it on that test case and carry on
with the rest, use DeepEval's error setting:

<!-- not run: a fragment -->
```python
from deepeval.evaluate import ErrorConfig

evaluate(
    test_cases,
    [GroundlineOmissionMetric()],
    error_config=ErrorConfig(ignore_errors=True),
)
```
