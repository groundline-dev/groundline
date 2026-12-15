import logging
import re
from collections.abc import Callable
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from groundline_core._core import APIKeyRejectedError, EvaluatorConfigError
from groundline_core._evaluate import DEFAULT_OMISSIONS_EVALUATOR
from groundline_core.api import common

# The route's module, imported as `api` because the tests patch the names it looks up
# (evaluate, load_builtin_config and the response models) there, not in `common`.
from groundline_core.api import omissions as api
from groundline_core.app import app
from tests.anthropic_helpers import (
    bad_request,
    fake_anthropic,
    keys_sent,
    unreachable,
    use_real_anthropic,
)
from tests.api_helpers import isolated as isolated
from tests.api_helpers import use_client
from tests.auth_helpers import SECRET as API_KEY
from tests.disclaimer_helpers import clinical_disclaimer
from tests.omission_helpers import (
    EXTRACTED,
    MISSING_DOSE,
    SOURCE,
    SUMMARY,
    Script,
    flagged_script,
    not_flagged_script,
    step_of,
)

http = TestClient(app, headers={"Authorization": f"Bearer {API_KEY}"})

SECRET = "patient is HIV positive and takes tenofovir"
MAX_SOURCE_CHARS = common.LIMITS.max_source_chars


def request_body(**body: object) -> dict[str, object]:
    return {"source": SOURCE, "summary": SUMMARY, **body}


def test_a_summary_that_is_not_flagged():
    use_client(not_flagged_script())

    response = http.post("/v1/omissions", json=request_body())

    assert response.status_code == 200
    body = response.json()
    assert body["detects"] == "omissions"
    assert body["flagged"] is False
    assert body["score"] == 1.0
    assert body["counts"] == {"total": 3, "present": 1, "partial": 1, "absent": 1}
    metadata = body["metadata"]
    assert metadata.pop("usage")["calls"] == 4
    assert metadata == {
        "evaluator": DEFAULT_OMISSIONS_EVALUATOR,
        "flagging": {"highest_critical_confidence": 0.0, "threshold_for_flagging": 0.9},
        "disclaimer": clinical_disclaimer(),
    }


def test_a_flagged_summary_still_answers_200():
    use_client(flagged_script())

    response = http.post("/v1/omissions", json=request_body())

    assert response.status_code == 200
    body = response.json()
    assert body["flagged"] is True
    assert body["score"] == pytest.approx(0.25)
    assert body["findings"][0] == MISSING_DOSE


def test_a_source_with_no_facts_answers_200_with_a_score_of_one():
    use_client(Script(extract_facts='{"facts": []}'))

    response = http.post("/v1/omissions", json=request_body())

    assert response.status_code == 200
    body = response.json()
    assert body["flagged"] is False
    assert body["metadata"]["flagging"] == {
        "highest_critical_confidence": 0.0,
        "threshold_for_flagging": 0.9,
    }
    assert body["score"] == 1.0
    assert body["findings"] == []
    assert body["counts"] == {"total": 0, "present": 0, "partial": 0, "absent": 0}
    assert body["metadata"]["usage"]["calls"] == 1


@pytest.mark.parametrize(
    "body",
    [
        request_body(threshold="strict"),
        request_body(threshold="moderate"),
        request_body(source=""),
        request_body(summary="  \n "),
        request_body(source="x" * (MAX_SOURCE_CHARS + 1)),
        request_body(pipeline="custom.yaml"),
        {"source": SOURCE},
    ],
    ids=[
        "threshold strict",
        "threshold moderate",
        "empty",
        "blank",
        "too long",
        "extra field",
        "missing",
    ],
)
def test_unusable_input_is_a_422_before_any_call(body: dict[str, object]):
    client = use_client(lambda prompt: "unused")

    response = http.post("/v1/omissions", json=body)

    assert response.status_code == 422
    assert client is not None and client.requests == []


@pytest.mark.parametrize(
    ("body", "loc"),
    [
        (
            request_body(source=SECRET + "x" * MAX_SOURCE_CHARS),
            ["body", "source"],
        ),
        (request_body(source={"text": SECRET}), ["body", "source"]),
        (request_body(notes=SECRET), ["body"]),
        (request_body(**{SECRET: "x"}), ["body"]),
    ],
    ids=["too long", "not text", "extra value", "extra name"],
)
def test_a_422_never_repeats_the_input(body: dict[str, object], loc: list[str]):
    use_client(not_flagged_script())

    response = http.post("/v1/omissions", json=body)

    assert response.status_code == 422
    assert "tenofovir" not in response.text
    assert response.json()["detail"][0]["loc"] == loc


def test_the_anthropic_key_comes_from_the_servers_dotenv(
    monkeypatch: pytest.MonkeyPatch,
):
    use_client(None)  # the real Anthropic client, on a fake transport
    sent = fake_anthropic(monkeypatch, not_flagged_script())
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    Path(".env").write_text("ANTHROPIC_API_KEY=sk-dotenv\n")

    response = http.post("/v1/omissions", json=request_body())

    assert response.status_code == 200
    assert keys_sent(sent) == {"sk-dotenv"}


def test_a_missing_key_is_a_503_with_the_clis_message(
    monkeypatch: pytest.MonkeyPatch,
):
    use_client(None)  # the real Anthropic client
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    response = http.post("/v1/omissions", json=request_body())

    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail.startswith("ANTHROPIC_API_KEY is not set.")
    assert str(Path.cwd()) not in detail  # no path of the server's


def test_a_rejected_key_is_a_503():
    def rejected(prompt: str) -> str:
        raise APIKeyRejectedError("ANTHROPIC_API_KEY was rejected")

    use_client(rejected)

    response = http.post("/v1/omissions", json=request_body())

    assert response.status_code == 503
    assert response.json()["detail"] == "ANTHROPIC_API_KEY was rejected"


def test_an_unusable_reply_is_a_502_naming_the_stage_and_cost():
    use_client(Script(extract_facts="not json"))

    response = http.post("/v1/omissions", json=request_body())

    assert response.status_code == 502
    detail = response.json()["detail"]
    assert detail.startswith(
        "stage 'extract_facts' failed: The model’s reply remained unusable "
        "after a request for correction"
    )
    assert "Recorded cost before stopping: $0." in detail and "· 2 calls" in detail


@pytest.mark.parametrize(
    ("reply", "detail", "cause"),
    [
        (
            bad_request(SECRET),
            "stage 'extract_facts' failed: "
            "the Anthropic API answered 400 (BadRequestError)",
            "BadRequestError",
        ),
        (
            unreachable(SECRET),
            "stage 'extract_facts' failed: "
            "the Anthropic API failed (APIConnectionError)",
            "APIConnectionError",
        ),
    ],
    ids=["status", "connection"],
)
def test_an_anthropic_api_error_is_a_502_without_its_message(
    reply: Callable[[str], httpx2.Response],
    detail: str,
    cause: str,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
):
    """The real Anthropic client, on a fake transport."""
    use_client(None)
    use_real_anthropic(monkeypatch, reply)

    with caplog.at_level(logging.INFO):
        response = http.post("/v1/omissions", json=request_body())

    assert response.status_code == 502
    assert response.json() == {"detail": detail}
    assert cause in caplog.text
    assert "tenofovir" not in caplog.text


def test_an_anthropic_api_error_after_some_calls_says_what_they_cost(
    monkeypatch: pytest.MonkeyPatch,
):
    """The real Anthropic client, on a fake transport."""
    script = Script(extract_facts=EXTRACTED)

    def failing_at_rank(prompt: str) -> str | httpx2.Response:
        if step_of(prompt) == "rank_facts":
            return httpx2.Response(500, text=SECRET)
        return script(prompt)

    use_client(None)
    use_real_anthropic(monkeypatch, failing_at_rank)

    response = http.post("/v1/omissions", json=request_body())

    assert response.status_code == 502
    detail = response.json()["detail"]
    assert detail.startswith(
        "stage 'rank_facts' failed: "
        "the Anthropic API answered 500 (InternalServerError)"
        ". Recorded cost before stopping: $0."
    )
    assert re.search(r"· 1 calls · [\d,]+ input / [\d,]+ output tokens$", detail)
    assert "tenofovir" not in detail


def test_a_stage_failure_of_our_own_is_a_generic_500(
    caplog: pytest.LogCaptureFixture,
):
    def broken(prompt: str) -> str:
        raise ValueError(SECRET)

    use_client(broken)

    with caplog.at_level(logging.INFO):
        response = http.post("/v1/omissions", json=request_body())

    assert response.status_code == 500
    assert response.json() == {"detail": "unexpected error; see the server log"}
    assert "unexpected ValueError" in caplog.text
    assert "tenofovir" not in response.text
    assert "tenofovir" not in caplog.text


async def _evaluate_fails(*args: object, **kwargs: object) -> None:
    raise KeyError(SECRET)


async def _spec_fails(*args: object, **kwargs: object) -> None:
    raise EvaluatorConfigError([SECRET])


def _load_fails(name: str) -> None:
    raise ValueError(SECRET)


def _response_fails(*args: object, **fields: object) -> None:
    raise ValueError(SECRET)


@pytest.mark.parametrize(
    "target, broken, error",
    [
        ("evaluate", _evaluate_fails, "KeyError"),
        ("evaluate", _spec_fails, "EvaluatorConfigError"),
        ("load_builtin_config", _load_fails, "ValueError"),
        ("build_evaluation_response", _response_fails, "ValueError"),
    ],
    ids=[
        "while checking",
        "a built-in config is broken",
        "loading the evaluator",
        "building the response",
    ],
)
def test_an_unexpected_error_is_a_generic_500(
    target: str,
    broken: Callable[..., object],
    error: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    use_client(not_flagged_script())
    monkeypatch.setattr(api, target, broken)

    with caplog.at_level(logging.INFO):
        response = http.post("/v1/omissions", json=request_body())

    assert response.status_code == 500
    assert response.json() == {"detail": "unexpected error; see the server log"}
    assert f"unexpected {error}" in caplog.text
    assert f"in {broken.__name__}" in caplog.text  # where it happened
    assert "tenofovir" not in response.text
    assert "tenofovir" not in caplog.text


def test_startup_warns_when_the_key_is_missing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    with caplog.at_level(logging.WARNING), TestClient(app):
        pass

    assert "ANTHROPIC_API_KEY is not set, so evaluations will answer 503" in caplog.text


def test_startup_is_quiet_when_the_key_is_set(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")

    with caplog.at_level(logging.WARNING), TestClient(app):
        pass

    assert "ANTHROPIC_API_KEY" not in caplog.text


def test_startup_warns_when_the_settings_cant_be_read(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    (tmp_path / ".env").write_bytes(b"ANTHROPIC_API_KEY=\xff\xfe" + SECRET.encode())

    with caplog.at_level(logging.WARNING), TestClient(app):
        pass

    assert "can't read the settings (UnicodeDecodeError)." in caplog.text
    assert "Evaluations will answer 503 until it's fixed." in caplog.text
    assert "tenofovir" not in caplog.text


def test_unreadable_settings_are_a_503_without_their_text(tmp_path: Path):
    (tmp_path / ".env").write_bytes(b"ANTHROPIC_API_KEY=\xff\xfe" + SECRET.encode())
    use_client(None)  # the real Anthropic client, which needs the settings

    response = http.post("/v1/omissions", json=request_body())

    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail.startswith("can't read the settings (UnicodeDecodeError).")
    assert "tenofovir" not in detail
    assert str(tmp_path) not in detail  # no path of the server's


def test_a_finished_evaluation_is_logged_without_its_input(
    caplog: pytest.LogCaptureFixture,
):
    use_client(flagged_script())

    with caplog.at_level(logging.DEBUG):
        http.post("/v1/omissions", json=request_body(source=SOURCE + "\n" + SECRET))

    (line,) = [r.getMessage() for r in caplog.records if "evaluated" in r.getMessage()]
    assert line.startswith(
        "evaluated a summary: FLAGGED (highest critical confidence 0.95 ≥ "
        "threshold for flagging 0.90)"
    )
    assert "· 3 omissions · $0." in line and "4 calls" in line
    assert "Motrin" not in line
    assert "tenofovir" not in caplog.text  # at any level, from any logger
