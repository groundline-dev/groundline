"""What every check endpoint shares: the request, the common response parts, and
how a failed check becomes an HTTP error.

Every finished check answers 200, flagged or not (ADR 0008). No response or log
line ever holds text from the source or summary: error messages are either
written to be safe, or left to `groundline_core.api.errors`, which never repeats one.
"""

import logging
from collections.abc import AsyncGenerator, Generator
from contextlib import contextmanager
from typing import Annotated, Any, cast

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from groundline_core._core import (
    CallRecord,
    ModelClient,
    ModelFailureError,
    ModelTimeoutError,
    PipelineSpec,
    ProfileError,
    SetupError,
    SpecError,
    build_pipeline,
    file_line,
    summarize_usage,
)
from groundline_core._core.deadline import check_deadline
from groundline_core._disclaimer import full_disclaimer
from groundline_core._evaluate import default_registry, model_users
from groundline_core._evaluators.report import usage_text
from groundline_core._result import (
    Alarm,
    Counts,
    EvaluationResult,
    Finding,
    Usage,
)
from groundline_core._settings import ENV_FILE, missing_key_error, read_settings
from groundline_core.api.errors import (
    AUTHENTICATION_UNAVAILABLE,
    INVALID_API_KEY,
    UNEXPECTED,
)
from groundline_core.api.limits import BODY_TOO_LARGE, LIMITS
from groundline_core.presets import load_preset
from groundline_core.profiles import load_builtin_profile

logger = logging.getLogger("groundline.api")

SHOULD_RETRY_HEADER = "X-Should-Retry"
"""Sent as `false` with an error that trying again can't fix (ADR 0024)."""


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid", use_attribute_docstrings=True)


class ErrorBody(ApiModel):
    """The body of every error but a 422."""

    detail: str


class Problem(ApiModel):
    """One thing wrong with a request. It never repeats the rejected value."""

    loc: list[str | int]
    """Where the problem is, such as ["body", "source"]."""
    msg: str
    type: str


class InvalidRequestBody(ApiModel):
    """The body of a 422."""

    detail: list[Problem]


def error_response(
    model: type[ApiModel], description: str, **examples: tuple[str, object]
) -> dict[str, Any]:
    """An error status's entry in a route's `responses`. Each example is a
    label for the docs' picker and the body."""
    return {
        "model": model,
        "description": description,
        "content": {
            "application/json": {
                "examples": {
                    name: {"summary": summary, "value": value}
                    for name, (summary, value) in examples.items()
                }
            }
        },
    }


FAILURE_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: error_response(
        ErrorBody,
        "The body isn't valid UTF-8 text. Bytes that begin like UTF-16 or UTF-32 "
        "text are read as that, and answer 422 if they aren't JSON.",
        not_utf8=("Not UTF-8", {"detail": "There was an error parsing the body"}),
    ),
    413: error_response(
        ErrorBody,
        f"Content Too Large: the request body exceeds {LIMITS.max_body_bytes} bytes. "
        "This includes JSON structure and escaping. The request may be rejected "
        "before authentication or routing errors; reduce the upload size. "
        "The body allowance applies to every HTTP path and method.",
        body_too_large=("Body size limit", {"detail": BODY_TOO_LARGE}),
    ),
    422: error_response(
        InvalidRequestBody,
        "The request is unusable: broken JSON, not a JSON object, a blank or "
        "too-long text, an unexpected field, or a value that isn't one of a "
        "field's choices, such as an unknown `preset`. The response never "
        "repeats the rejected value.",
        blank_and_extra=(
            "A blank source and an extra field",
            {
                "detail": [
                    {
                        "loc": ["body", "source"],
                        "msg": "String should have at least 1 character",
                        "type": "string_too_short",
                    },
                    {
                        "loc": ["body"],
                        "msg": "Extra inputs are not permitted",
                        "type": "extra_forbidden",
                    },
                ]
            },
        ),
    ),
    500: error_response(
        ErrorBody,
        "An unexpected error, a bug in groundline. The details are in the server log.",
        unexpected=("Unexpected error", {"detail": UNEXPECTED}),
    ),
}
"""The statuses any check can answer besides 200, 502, 503 and 504, with examples.
FastAPI's 422 entry is replaced to leave out the rejected value.
Check routes use `check_responses`, which adds authentication's 401 and the
502, 503 and 504 responses, with examples."""

PROTECTED_RESPONSES: dict[int | str, dict[str, Any]] = {
    **FAILURE_RESPONSES,
    401: {
        **error_response(
            ErrorBody,
            "The API key is missing or invalid.",
            invalid_key=("Invalid or missing key", {"detail": INVALID_API_KEY}),
        ),
        "headers": {
            "WWW-Authenticate": {
                "description": "Always `Bearer`.",
                "schema": {"type": "string"},
            }
        },
    },
}
"""`FAILURE_RESPONSES` plus the 401 of a route that depends on `require_api_key`."""


def check_responses(spec: PipelineSpec) -> dict[int | str, dict[str, Any]]:
    """Describe the errors a check endpoint can return in the API docs.

    Start with the request and authentication errors in `PROTECTED_RESPONSES`.
    Add 502 for model or provider failures, 503 for configuration or
    authentication problems, and 504 when a time limit expires.

    Tailor the examples to this pipeline: use its first model stage and pricing
    for the 502 examples, and name the stages that need an Anthropic API key
    in the missing-key 503 example.
    """
    profile = load_builtin_profile(spec.profile) if spec.profile else None
    pipeline = build_pipeline(spec, default_registry(), profile)
    stage = next(s for s in pipeline.stages if s.enabled and s.implementation.models())
    # Illustrative token counts: a first prompt and its retry, each answered
    # with "not json".
    call = CallRecord(
        step=stage.step,
        model=stage.implementation.models()[0],
        input_tokens=800,
        output_tokens=2,
        seconds=1.0,
    )
    cost = usage_text(summarize_usage([call, call]))
    failed = f"stage '{stage.step}' failed"
    upstream = error_response(
        ErrorBody,
        "The model returned an error or unusable output after the permitted "
        "outage retries or correction request. A retry wait (backoff or "
        "Retry-After) that cannot fit the remaining allowance also stops "
        "on the upstream error before deadline expiry; upstream status "
        "failures return 502.",
        unusable_reply=(
            "Unusable reply",
            {
                "detail": f"{failed}: The model’s reply remained unusable "
                f"after a request for correction: no JSON object in the reply "
                f"(the reply was 8 characters). Recorded cost before stopping: "
                f"{cost}"
            },
        ),
        anthropic_error=(
            "Anthropic API error",
            {"detail": f"{failed}: the Anthropic API answered 529 (OverloadedError)"},
        ),
    )
    unavailable = error_response(
        ErrorBody,
        "Authentication is unavailable, or a setup error stops the check: the "
        "Anthropic API key is missing or rejected, it can't use the model, the "
        "model doesn't exist, or the settings can't be read. A setup error sends "
        f"`{SHOULD_RETRY_HEADER}: false`, because trying again won't help until "
        "the server's setup is fixed. Authentication timeouts return 503, "
        "including whole-check expiry during authentication.",
        authentication_unavailable=(
            "Authentication unavailable",
            {"detail": AUTHENTICATION_UNAVAILABLE},
        ),
        anthropic_key_missing=(
            "Anthropic API key not set",
            {"detail": str(missing_key_error(model_users(pipeline), ENV_FILE))},
        ),
    )
    timeout = error_response(
        ErrorBody,
        "The check deadline expired after authentication, or a model attempt "
        "or outage retry allowance expired. "
        "Recorded usage may exclude charges for interrupted provider requests.",
        model_timeout=(
            "Model time limit",
            {"detail": "time limit expired while waiting for the model"},
        ),
    )
    unavailable["headers"] = {
        SHOULD_RETRY_HEADER: {
            "description": "`false` on a setup error; absent otherwise.",
            "schema": {"type": "string"},
        }
    }
    return PROTECTED_RESPONSES | {502: upstream, 503: unavailable, 504: timeout}


_EXAMPLE_SOURCE = (
    "Doctor: Any allergies? Patient: Penicillin, it gives me a rash. Doctor: "
    "Your knee is sprained. Take Motrin 600 mg every 6 hours for a week, and "
    "come back if it isn't better in two weeks."
)
_EXAMPLE_SUMMARY = (
    "Sprained knee. Allergic to penicillin. Motrin 800 mg every 6 hours for a "
    "week. Return if not improving in two weeks."
)
"""An invented consultation for the docs' examples. FastAPI leaves out null
values when it puts an example in the docs, so no example holds one."""


class CheckRequest(ApiModel):
    """The body of every check: a source and the summary to check against it."""

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"source": _EXAMPLE_SOURCE, "summary": _EXAMPLE_SUMMARY}]
        }
    )

    source: Annotated[str, Field(min_length=1, max_length=LIMITS.max_source_chars)]
    """The original material, such as a consultation transcript."""
    summary: Annotated[str, Field(min_length=1, max_length=LIMITS.max_summary_chars)]
    """The AI-written summary to check, such as a clinical note."""

    @field_validator("source", "summary")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class Metadata[A: Alarm](ApiModel):
    """How the check ran and how it decided: what ran, the alarm behind the flag,
    and what it cost."""

    pipeline: str
    """The pipeline that ran. It is a validated preset, whose measured results
    apply to this run."""
    alarm: A
    """The alarm score, the threshold it was compared with, and the threshold
    level. The summary is flagged when the alarm score reaches the threshold."""
    usage: Usage
    """The model calls the check made, and what they cost."""
    disclaimer: str
    """What a person relying on this result should know: it helps them review
    the summary, and a summary that isn't flagged can still leave out or misstate
    important facts. It includes the sentence the pipeline's domain profile adds,
    if any. Show it next to the result wherever people read it."""


def example_disclaimer(preset: str) -> str:
    """The disclaimer a check with this built-in preset answers with, for the
    API docs' examples."""
    spec = load_preset(preset)
    profile = load_builtin_profile(spec.profile) if spec.profile else None
    return full_disclaimer(profile)


class CheckResponse[E: str, M: ApiModel](ApiModel):
    """What every check answers: the same top-level fields, whichever check ran."""

    evaluation_type: E
    """Which check made this response: `omissions` or `commissions`."""
    flagged: bool
    """Whether the alarm score reached the threshold."""
    score: float
    """From 0 to 1. Higher is better. A score below 0.5 means the summary is
    flagged, and a summary passes at 0.5 or above; the flag is exactly the
    alarm's."""
    findings: list[Finding]
    """What the check found, most important first."""
    counts: Counts | None
    """How many of the source's facts the summary records, fully, partly or not at
    all. Null for a check that doesn't count facts, such as the commission check."""
    metadata: M
    """How the check ran: the pipeline, the alarm behind the flag, and the usage."""


async def begin_check() -> AsyncGenerator[None]:
    with check_failures():
        seconds = read_settings(ENV_FILE).check_timeout_seconds
    with check_deadline(seconds):
        yield


def model_client() -> ModelClient | None:
    """The model client to use; None means the default Anthropic client.
    Tests override this dependency with a scripted fake."""
    return None


def build_check_response[R: CheckResponse[Any, Any]](
    result: EvaluationResult, response_model: type[R]
) -> R:
    """A finished check's result as the endpoint's own response."""
    # The response model's fields name its metadata and alarm models, so a
    # caller can't pair it with another check's.
    metadata_model = cast(
        type[Metadata[Any]], response_model.model_fields["metadata"].annotation
    )
    alarm_model = cast(type[Alarm], metadata_model.model_fields["alarm"].annotation)
    return response_model(
        evaluation_type=result.evaluation_type,
        flagged=result.flagged,
        score=result.score,
        findings=result.findings,
        counts=result.counts,
        metadata=metadata_model(
            pipeline=result.pipeline,
            alarm=alarm_model(
                score=result.alarm.score,
                threshold=result.alarm.threshold,
                level=result.alarm.level,
            ),
            usage=result.usage,
            disclaimer=result.disclaimer,
        ),
    )


@contextmanager
def check_failures() -> Generator[None]:
    """Turn what stops a check into the HTTP error it deserves: 503 for a setup
    error (such as a missing or rejected Anthropic API key, or settings that
    can't be read), which also tells the client not to retry, 504 when a time
    limit runs out, and 502 for any other model failure. Groundline's error
    messages are safe to send (they never quote the source, the summary, a key
    or Anthropic's own error text). Anything else is a bug of ours: it passes
    through, and the app-wide handler answers 500. That includes a spec or
    profile error, since the API runs only built-in ones."""
    try:
        yield
    except (SpecError, ProfileError):
        raise
    except SetupError as error:
        logger.warning("can't check: %s%s", error, file_line(error.path))
        raise HTTPException(
            503, detail=str(error), headers={SHOULD_RETRY_HEADER: "false"}
        ) from error
    except ModelTimeoutError as error:
        spent = _spent(error)
        logger.warning("%s timed out (reason=%s)%s", _where(error), error.reason, spent)
        raise HTTPException(504, detail=f"{error}{spent}") from None
    except ModelFailureError as error:
        spent = _spent(error)
        # Its message names the provider's error by type, such as
        # BadRequestError, and is safe to log; the provider's own error isn't.
        logger.warning("model failure: %s%s", error, spent)
        raise HTTPException(502, detail=f"{error}{spent}") from error


def _where(error: ModelFailureError) -> str:
    """Where a model failure happened, for the log: a stage, or the whole
    check when it ran out of time between stages."""
    return f"stage '{error.step}'" if error.step else "check"


def _spent(error: ModelFailureError) -> str:
    """What a failed check had cost, if it made any calls."""
    if not error.calls:
        return ""
    return (
        f". Recorded cost before stopping: {usage_text(summarize_usage(error.calls))}"
    )
