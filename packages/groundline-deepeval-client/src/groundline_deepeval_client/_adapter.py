"""Runs groundline's omission evaluator through the SDK and checks its answer.

This is the only module that reads the API's response fields, and it imports
nothing from DeepEval. Each call opens and closes its own `GroundlineClient`.
DeepEval never signals the end of a run, so a client kept between calls would
never be closed and would leave connections open. It would also fail when async
evaluations run in separate event loops.
"""

from dataclasses import dataclass
from typing import Literal, cast, get_args

from groundline_client import (
    GroundlineClient,
    GroundlineError,
    OmissionsRequest,
    OmissionsResponse,
)

from ._secret import Secret

FLAGGED_BELOW = 0.5
"""A flagged result scores below 0.5, and an unflagged one scores 0.5 or more."""


Severity = Literal["critical", "supporting", "peripheral"]
SEVERITIES: tuple[Severity, ...] = get_args(Severity)

OmissionVerdict = Literal["absent", "partial"]
OMISSION_VERDICTS: tuple[OmissionVerdict, ...] = get_args(OmissionVerdict)


@dataclass(frozen=True)
class Omission:
    """A fact from the source that the summary leaves out or only partly records."""

    omitted_fact: str
    """The fact, as the API sent it."""
    severity: Severity | None
    """How much leaving the fact out matters. `None` when the evaluator didn't
    rank it."""
    omission_verdict: OmissionVerdict
    """`absent` when the summary leaves the fact out, `partial` when it records
    only part of it."""


@dataclass(frozen=True)
class OmissionEvaluationResult:
    """What one run of an omission evaluator found, after the adapter checked it."""

    flagged: bool
    """True when the highest critical confidence is at or above the threshold
    for flagging."""
    score: float
    """From 0 to 1, higher is better; a flagged result scores below 0.5."""
    evaluator: str
    """The name of the evaluator that ran, such as `omission_all_opus`."""
    omissions: list[Omission]
    """Each omission, in the order the API sent them. When the evaluator ranks
    omissions, the API sends the most important first."""
    disclaimer: str
    """What the result can and can't tell a reviewer."""


def _omission_from(
    *, finding_type: object, statement: object, severity: object, verdict: object
) -> Omission:
    """Return one finding's fields as an `Omission`, after checking each one.

    Raises `GroundlineError` when the finding isn't an omission, its `statement`
    isn't text or is blank, its `severity` isn't one of the API's three, or its
    `verdict` isn't absent or partial. The SDK keeps a severity it doesn't know as it
    came, so without this check an unknown one would appear in the reason as if
    the API had graded it. Severity and verdict come back as plain strings, so
    the SDK's types stay in this module.
    """
    if finding_type != "omission":
        raise GroundlineError(
            "The API's answer has a finding whose `type` isn't omission."
        )
    if not isinstance(statement, str):
        raise GroundlineError(
            "The API's answer has an omitted fact whose `statement` isn't text."
        )
    if not statement.strip():
        raise GroundlineError(
            "The API's answer has an omitted fact whose `statement` is blank."
        )
    if severity is not None and severity not in SEVERITIES:
        raise GroundlineError(
            "The API's answer has an omission whose `severity` isn't critical, "
            "supporting or peripheral."
        )
    if verdict not in OMISSION_VERDICTS:
        raise GroundlineError(
            "The API's answer has an omission whose `verdict` isn't absent or partial."
        )
    return Omission(
        omitted_fact=statement,
        severity=None if severity is None else cast(Severity, str(severity)),
        omission_verdict=cast(OmissionVerdict, str(verdict)),
    )


def _omission_evaluation_result_from(
    response: OmissionsResponse,
) -> OmissionEvaluationResult:
    """Return the fields the metric uses, after checking the answer is consistent.

    Raises `GroundlineError` when `flagged` isn't true or false, when `score`
    isn't a number from 0 to 1, when `flagged` disagrees with `score`, when a
    finding isn't a usable omission (see `_omission_from`), when the evaluator's
    name (`pipeline`) isn't text or is blank, or when the `disclaimer` isn't
    text. The SDK passes
    the API's values through without checking them. Without these checks, a
    score of 1.7 would appear in the report as a pass, and a wrong type would
    fail later with a `TypeError`. DeepEval takes a `TypeError` from a metric to
    mean it passed the metric the wrong arguments, so it calls the metric again.
    That second call is a second paid evaluation, and its error stops the whole
    run.
    """
    if not isinstance(response.flagged, bool):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise GroundlineError(
            "The API's answer has a `flagged` that isn't true or false."
        )
    score = response.score
    if isinstance(score, bool) or not isinstance(score, (int, float)):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise GroundlineError("The API's answer has a `score` that isn't a number.")
    # NaN fails this too, because every comparison with NaN is false.
    if not 0 <= score <= 1:
        raise GroundlineError("The API's answer has a `score` outside 0 to 1.")
    if response.flagged != (score < FLAGGED_BELOW):
        raise GroundlineError(
            "The API's answer disagrees with itself: flagged is "
            f"{response.flagged} but the score is {score}, and a flagged "
            f"result always scores below {FLAGGED_BELOW}."
        )
    omissions = [
        _omission_from(
            finding_type=finding.type_,
            statement=finding.statement,
            severity=finding.severity,
            verdict=finding.verdict,
        )
        for finding in response.findings
    ]
    # The API still calls the evaluator a pipeline.
    evaluator = response.metadata.pipeline
    if not isinstance(evaluator, str):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise GroundlineError(
            "The API's answer has an evaluator name (`pipeline`) that isn't text."
        )
    if not evaluator.strip():
        raise GroundlineError(
            "The API's answer has a blank evaluator name (`pipeline`)."
        )
    disclaimer = response.metadata.disclaimer
    if not isinstance(disclaimer, str):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise GroundlineError("The API's answer has a `disclaimer` that isn't text.")
    return OmissionEvaluationResult(
        flagged=response.flagged,
        score=float(score),
        evaluator=evaluator,
        omissions=omissions,
        disclaimer=disclaimer,
    )


def _client(
    api_url: str | None, api_key: Secret | None, allow_insecure_http: bool
) -> GroundlineClient:
    return GroundlineClient(
        api_url=api_url,
        api_key=None if api_key is None else api_key.reveal(),
        allow_insecure_http=allow_insecure_http,
    )


def require_url_and_key(
    api_url: str | None, api_key: Secret | None, allow_insecure_http: bool
) -> None:
    """Raise the SDK's `GroundlineSetupError` if the URL or key is missing or unusable.

    Creating a client is how the SDK checks them. It doesn't connect, so there's
    nothing to close.
    """
    _client(api_url, api_key, allow_insecure_http)


def detect_omissions(
    *,
    api_url: str | None,
    api_key: Secret | None,
    allow_insecure_http: bool,
    source: str,
    summary: str,
) -> OmissionEvaluationResult:
    """Run the omission evaluator on `source` and `summary`, and return what it found.

    When `api_url` or `api_key` is `None`, the SDK reads it from its
    environment variable. The SDK accepts an `http://` URL only for this
    machine, and only when `allow_insecure_http` is true.
    """
    request = OmissionsRequest(source=source, summary=summary)
    with _client(api_url, api_key, allow_insecure_http) as client:
        return _omission_evaluation_result_from(client.evaluate_omissions(request))


async def detect_omissions_async(
    *,
    api_url: str | None,
    api_key: Secret | None,
    allow_insecure_http: bool,
    source: str,
    summary: str,
) -> OmissionEvaluationResult:
    """Async version of `detect_omissions`."""
    request = OmissionsRequest(source=source, summary=summary)
    async with _client(api_url, api_key, allow_insecure_http) as client:
        return _omission_evaluation_result_from(
            await client.evaluate_omissions_async(request)
        )
