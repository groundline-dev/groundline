"""Runs groundline's omission and commission evaluators through the SDK and
checks their answers.

This is the only module that reads the API's response fields, and it imports
nothing from DeepEval. Each call opens and closes its own `GroundlineClient`.
DeepEval never signals the end of a run, so a client kept between calls would
never be closed and would leave connections open. It would also fail when async
evaluations run in separate event loops.
"""

import os
from dataclasses import dataclass
from typing import Literal, get_args
from urllib.parse import urlsplit

from groundline_client import (
    CommissionsRequest,
    CommissionsResponse,
    GroundlineClient,
    GroundlineError,
    OmissionsRequest,
    OmissionsResponse,
)

from ._secret import Secret

FLAGGED_BELOW = 0.5
"""A flagged result scores below 0.5, and an unflagged one scores 0.5 or more."""


@dataclass(frozen=True)
class OmissionResult:
    flagged: bool
    """True when the highest critical confidence is at or above the threshold
    for flagging."""
    score: float
    """From 0 to 1, higher is better; a flagged result scores below 0.5."""
    omitted_facts: list[str]
    """The text of each omitted fact."""
    disclaimer: str
    """What the result can and can't tell a reviewer."""


def _omission_result_from(response: OmissionsResponse) -> OmissionResult:
    """Return the fields the metric uses, after checking the answer is consistent.

    Raises `GroundlineError` when `flagged` isn't true or false, when `score`
    isn't a number from 0 to 1, when `flagged` disagrees with `score`, or when an
    omitted fact's `statement` or the `disclaimer` isn't text. The SDK passes the
    API's values through without checking them. Without these checks, a score
    of 1.7 would appear in the report as a pass, and a wrong type would fail
    later with a `TypeError`. DeepEval takes a `TypeError` from a metric to mean
    it passed the metric the wrong arguments, so it calls the metric again. That
    second call is a second paid evaluation, and its error stops the whole run.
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
    omitted_facts = [finding.statement for finding in response.findings]
    if not all(isinstance(fact, str) for fact in omitted_facts):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise GroundlineError(
            "The API's answer has an omitted fact whose `statement` isn't text."
        )
    disclaimer = response.metadata.disclaimer
    if not isinstance(disclaimer, str):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise GroundlineError("The API's answer has a `disclaimer` that isn't text.")
    return OmissionResult(
        flagged=response.flagged,
        score=float(score),
        omitted_facts=omitted_facts,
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


URL_VARIABLE = "GROUNDLINE_API_URL"
"""The environment variable the SDK reads the URL from when none is passed."""


def server_label(api_url: str | None) -> str:
    """Return the host and port an evaluation would go to, such as
    `api.example.com` or `127.0.0.1:8000`.

    Reads `GROUNDLINE_API_URL` when `api_url` is `None`, as the SDK does.
    """
    url = api_url if api_url is not None else os.environ.get(URL_VARIABLE, "")
    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        port = None
    host = parts.hostname or "an unknown server"
    return host if port is None else f"{host}:{port}"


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
) -> OmissionResult:
    """Run the omission evaluator on `source` and `summary`, and return what it found.

    When `api_url` or `api_key` is `None`, the SDK reads it from its
    environment variable. The SDK accepts an `http://` URL only for this
    machine, and only when `allow_insecure_http` is true.
    """
    request = OmissionsRequest(source=source, summary=summary)
    with _client(api_url, api_key, allow_insecure_http) as client:
        return _omission_result_from(client.evaluate_omissions(request))


async def detect_omissions_async(
    *,
    api_url: str | None,
    api_key: Secret | None,
    allow_insecure_http: bool,
    source: str,
    summary: str,
) -> OmissionResult:
    """Async version of `detect_omissions`."""
    request = OmissionsRequest(source=source, summary=summary)
    async with _client(api_url, api_key, allow_insecure_http) as client:
        return _omission_result_from(await client.evaluate_omissions_async(request))


Severity = Literal["critical", "supporting", "peripheral"]
_SEVERITIES: dict[str, Severity] = {name: name for name in get_args(Severity)}

CommissionVerdict = Literal["unsupported", "contradicted"]
"""Whether the evaluator found the claim not mentioned in the source, or read
the source as saying otherwise."""
_COMMISSION_VERDICTS: dict[str, CommissionVerdict] = {
    name: name for name in get_args(CommissionVerdict)
}


@dataclass(frozen=True)
class Commission:
    claim: str
    """The summary's own words that make the claim."""
    severity: Severity | None
    """None when the evaluator didn't grade the claim."""
    commission_verdict: CommissionVerdict


@dataclass(frozen=True)
class CommissionEvaluationResult:
    flagged: bool
    """True when the highest critical confidence is at or above the threshold
    for flagging."""
    score: float
    """From 0 to 1, higher is better; a flagged result scores below 0.5."""
    commissions: list[Commission]
    """The claims the evaluator couldn't find in the source, most important
    first."""
    pipeline: str
    """The preset that ran, such as `commission_quick`."""
    disclaimer: str
    """What the result can and can't tell a reviewer."""


def _one_of[Option: str](value: object, options: dict[str, Option]) -> Option | None:
    """The option named `value`, or None when `value` names none of them.

    The SDK returns its own string enums for these values, whose `str()` is the
    value. Returning the matching option gives the rest of the package a plain
    string.
    """
    return options.get(str(value)) if isinstance(value, str) else None


def _flag_and_score_from(flagged: object, score: object) -> tuple[bool, float]:
    """`flagged` and `score`, after checking they're consistent.

    Raises `GroundlineError` on the same answers as `_omission_result_from` does for
    the omission evaluator.
    """
    if not isinstance(flagged, bool):
        raise GroundlineError(
            "The API's answer has a `flagged` that isn't true or false."
        )
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        raise GroundlineError("The API's answer has a `score` that isn't a number.")
    # NaN fails this too, because every comparison with NaN is false.
    if not 0 <= score <= 1:
        raise GroundlineError("The API's answer has a `score` outside 0 to 1.")
    if flagged != (score < FLAGGED_BELOW):
        raise GroundlineError(
            "The API's answer disagrees with itself: flagged is "
            f"{flagged} but the score is {score}, and a flagged "
            f"result always scores below {FLAGGED_BELOW}."
        )
    return flagged, float(score)


def _commission_result_from(
    response: CommissionsResponse,
) -> CommissionEvaluationResult:
    """Return the fields the metric uses, after checking each one.

    Raises `GroundlineError` for an answer the metric can't use: a `flagged` or
    `score` as `_flag_and_score_from` describes, a finding that isn't a
    commission, a verdict that isn't unsupported or contradicted, a severity
    that isn't one of the three grades or empty, or a claim, pipeline or
    disclaimer that isn't text. The SDK rejects an unknown `type` or `verdict`
    itself, but it passes an unknown severity through unchanged, and it accepts
    an omission's verdict on any finding. As with omissions, a wrong value that
    got past these checks could fail later with a `TypeError`, which DeepEval
    answers by paying for the evaluation a second time.
    """
    flagged, score = _flag_and_score_from(response.flagged, response.score)
    commissions: list[Commission] = []
    for finding in response.findings:
        if _one_of(finding.type_, {"commission": "commission"}) is None:
            raise GroundlineError(
                "The API's answer has a finding whose `type` isn't commission."
            )
        verdict = _one_of(finding.verdict, _COMMISSION_VERDICTS)
        if verdict is None:
            raise GroundlineError(
                "The API's answer has a commission whose `verdict` isn't "
                "unsupported or contradicted."
            )
        severity = _one_of(finding.severity, _SEVERITIES)
        if severity is None and finding.severity is not None:
            raise GroundlineError(
                "The API's answer has a commission whose `severity` isn't "
                "critical, supporting, peripheral or empty."
            )
        claim = finding.statement
        if not isinstance(claim, str):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise GroundlineError(
                "The API's answer has a commission whose `statement` isn't text."
            )
        commissions.append(
            Commission(claim=claim, severity=severity, commission_verdict=verdict)
        )
    disclaimer = response.metadata.disclaimer
    if not isinstance(disclaimer, str):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise GroundlineError("The API's answer has a `disclaimer` that isn't text.")
    pipeline = response.metadata.pipeline
    if not isinstance(pipeline, str):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise GroundlineError("The API's answer has a `pipeline` that isn't text.")
    return CommissionEvaluationResult(
        flagged=flagged,
        score=score,
        commissions=commissions,
        pipeline=pipeline,
        disclaimer=disclaimer,
    )


def detect_commissions(
    *,
    api_url: str | None,
    api_key: Secret | None,
    allow_insecure_http: bool,
    source: str,
    summary: str,
) -> CommissionEvaluationResult:
    """Run the commission evaluator on `source` and `summary`, and return what
    it found.

    When `api_url` or `api_key` is `None`, the SDK reads it from its
    environment variable. The SDK accepts an `http://` URL only for this
    machine, and only when `allow_insecure_http` is true.
    """
    request = CommissionsRequest(source=source, summary=summary)
    with _client(api_url, api_key, allow_insecure_http) as client:
        return _commission_result_from(client.evaluate_commissions(request))


async def detect_commissions_async(
    *,
    api_url: str | None,
    api_key: Secret | None,
    allow_insecure_http: bool,
    source: str,
    summary: str,
) -> CommissionEvaluationResult:
    """Async version of `detect_commissions`."""
    request = CommissionsRequest(source=source, summary=summary)
    async with _client(api_url, api_key, allow_insecure_http) as client:
        return _commission_result_from(await client.evaluate_commissions_async(request))
