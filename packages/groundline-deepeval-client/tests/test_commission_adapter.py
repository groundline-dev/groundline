"""The adapter: runs commission detection through the SDK and checks the answer.

`test_adapter.py` checks that only the adapter calls the API, for omission and
commission detection alike.
"""

import asyncio
from typing import Any

import groundline_client as sdk
import pytest
from fake_groundline import (
    COMMISSIONS,
    DISCLAIMER,
    FakeGroundline,
    claim,
    commission_reply,
)
from groundline_deepeval_client._adapter import (
    Commission,
    CommissionEvaluationResult,
    detect_commissions,
    detect_commissions_async,
)
from groundline_deepeval_client._secret import Secret

SECRET_KEY = "test-key-not-a-real-secret"  # betterleaks:allow a dummy value


def run_detection(
    fake: FakeGroundline, *, is_async: bool = False
) -> CommissionEvaluationResult:
    api_key = Secret(SECRET_KEY)
    source, summary = "The source text.", "The summary text."
    if is_async:
        return asyncio.run(
            detect_commissions_async(
                api_url=fake.url,
                api_key=api_key,
                allow_insecure_http=True,
                source=source,
                summary=summary,
            )
        )
    return detect_commissions(
        api_url=fake.url,
        api_key=api_key,
        allow_insecure_http=True,
        source=source,
        summary=summary,
    )


def reply_with_one_claim(fake: FakeGroundline, **fields: Any) -> None:
    """Answer with a flagged result whose one commission has these fields."""
    reply = commission_reply(flagged=True, score=0.2, claims=[claim("Claim A.")])
    reply["findings"][0].update(fields)
    fake.reply(reply, path=COMMISSIONS)


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_the_adapter_sends_the_texts_and_returns_what_the_api_found(
    fake_groundline: FakeGroundline, is_async: bool
):
    fake_groundline.reply(
        commission_reply(
            flagged=True,
            score=0.2,
            claims=[
                claim("Claim A.", severity="critical", verdict="contradicted"),
                claim("Claim B.", severity="supporting", verdict="unsupported"),
            ],
        ),
        path=COMMISSIONS,
    )

    result = run_detection(fake_groundline, is_async=is_async)

    assert result == CommissionEvaluationResult(
        flagged=True,
        score=0.2,
        commissions=[
            Commission(
                claim="Claim A.", severity="critical", commission_verdict="contradicted"
            ),
            Commission(
                claim="Claim B.",
                severity="supporting",
                commission_verdict="unsupported",
            ),
        ],
        pipeline="commission_quick",
        disclaimer=DISCLAIMER,
    )
    # The rest of the package gets plain strings, not the SDK's enums.
    assert type(result.commissions[0].severity) is str
    assert type(result.commissions[0].commission_verdict) is str
    [request] = fake_groundline.requests
    assert (request.method, request.path) == ("POST", COMMISSIONS)
    # No preset is sent, so the API runs its default commission evaluator.
    assert request.body == {
        "source": "The source text.",
        "summary": "The summary text.",
    }
    assert request.headers["authorization"] == f"Bearer {SECRET_KEY}"


def test_a_claim_the_evaluator_didnt_grade_has_no_severity(
    fake_groundline: FakeGroundline,
):
    # The API documents a missing severity as a valid answer, so it isn't an
    # error.
    reply_with_one_claim(fake_groundline, severity=None)

    [commission] = run_detection(fake_groundline).commissions

    assert commission.severity is None


def test_an_answer_with_no_findings_has_no_commissions(
    fake_groundline: FakeGroundline,
):
    fake_groundline.reply(commission_reply(flagged=False, score=1.0), path=COMMISSIONS)

    assert run_detection(fake_groundline).commissions == []


# Each value is wrong for its field. The SDK passes an unknown severity, or
# an omission's verdict, through unchanged, so the adapter has to catch them.
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("severity", "high"),
        ("severity", 3),
        ("severity", ["critical"]),
        ("verdict", "partial"),
        ("verdict", "absent"),
        ("type", "omission"),
        ("statement", None),
        ("statement", 3),
    ],
    ids=str,
)
def test_a_commission_the_metric_cant_use_raises_an_error_naming_the_field(
    fake_groundline: FakeGroundline, field: str, value: object
):
    reply_with_one_claim(fake_groundline, **{field: value})

    with pytest.raises(sdk.GroundlineError) as raised:
        run_detection(fake_groundline)

    assert f"`{field}`" in str(raised.value), str(raised.value)
    assert len(fake_groundline.requests) == 1


def test_a_verdict_the_api_doesnt_document_is_rejected_by_the_sdk(
    fake_groundline: FakeGroundline,
):
    # The SDK's own parser refuses an unknown verdict, so the adapter never
    # sees it.
    reply_with_one_claim(fake_groundline, verdict="wrong")

    with pytest.raises(sdk.GroundlineError):
        run_detection(fake_groundline)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("flagged",), "yes"),
        (("score",), "high"),
        (("score",), True),
        (("metadata", "disclaimer"), None),
        (("metadata", "pipeline"), 7),
    ],
    ids=str,
)
def test_an_answer_with_a_wrongly_typed_field_raises_an_error_naming_it(
    fake_groundline: FakeGroundline, path: tuple[str, ...], value: object
):
    reply: Any = commission_reply(claims=[claim("Claim A.", severity="supporting")])
    parent = reply
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    fake_groundline.reply(reply, path=COMMISSIONS)

    with pytest.raises(sdk.GroundlineError) as raised:
        run_detection(fake_groundline)

    assert path[-1] in str(raised.value), str(raised.value)


@pytest.mark.parametrize("score", [-0.01, 1.01, float("nan")], ids=str)
def test_an_answer_with_a_score_outside_0_to_1_raises_an_error_naming_it(
    fake_groundline: FakeGroundline, score: float
):
    fake_groundline.reply(
        commission_reply(flagged=False, score=score), path=COMMISSIONS
    )

    with pytest.raises(sdk.GroundlineError) as raised:
        run_detection(fake_groundline)

    assert "score" in str(raised.value), str(raised.value)


# A flagged result scores below 0.5, and an unflagged one scores 0.5 or more.
# The API scores a result exactly at the threshold for flagging 0.4999, so
# that one is accepted.
@pytest.mark.parametrize(
    ("flagged", "score", "accepted"),
    [
        (True, 0.4999, True),
        (False, 0.5, True),
        (True, 0.5, False),
        (False, 0.4999, False),
    ],
    ids=[
        "flagged-at-the-threshold",
        "not-flagged-at-the-pass-line",
        "flagged-at-the-pass-line",
        "not-flagged-below-it",
    ],
)
def test_the_flag_must_agree_with_the_score(
    fake_groundline: FakeGroundline, flagged: bool, score: float, accepted: bool
):
    fake_groundline.reply(
        commission_reply(flagged=flagged, score=score, claims=[claim("Claim A.")]),
        path=COMMISSIONS,
    )

    if accepted:
        assert run_detection(fake_groundline).flagged is flagged
        return
    with pytest.raises(sdk.GroundlineError) as raised:
        run_detection(fake_groundline)
    message = str(raised.value)
    assert str(flagged) in message and str(score) in message, message
