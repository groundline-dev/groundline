"""Runs groundline's omission evaluator through the SDK and checks its answer.

This is the only module that reads the API's response fields, and it imports
nothing from DeepEval. Each call opens and closes its own `GroundlineClient`.
DeepEval never signals the end of a run, so a client kept between calls would
never be closed and would leave connections open. It would also fail when async
evaluations run in separate event loops.
"""

from dataclasses import dataclass

from groundline_client import (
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
