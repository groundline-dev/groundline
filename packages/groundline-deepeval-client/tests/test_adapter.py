"""The adapter: runs omission detection through the SDK and checks the answer.

The adapter is the only module that reads the API's response fields, and it
imports nothing from DeepEval.
"""

import ast
import asyncio
from pathlib import Path
from typing import Any

import groundline_client as sdk
import groundline_deepeval_client
import pytest
from fake_groundline import DISCLAIMER, FakeGroundline, finding, omission_reply
from groundline_deepeval_client._adapter import (
    Omission,
    OmissionEvaluationResult,
    detect_omissions,
    detect_omissions_async,
)
from groundline_deepeval_client._secret import Secret

SECRET_KEY = "test-key-not-a-real-secret"  # betterleaks:allow a dummy value
PACKAGE_FOLDER = Path(groundline_deepeval_client.__file__).parent


def run_check(fake: FakeGroundline, *, is_async: bool) -> OmissionEvaluationResult:
    api_key = Secret(SECRET_KEY)
    source, summary = "The source text.", "The summary text."
    if is_async:
        return asyncio.run(
            detect_omissions_async(
                api_url=fake.url,
                api_key=api_key,
                allow_insecure_http=True,
                source=source,
                summary=summary,
            )
        )
    return detect_omissions(
        api_url=fake.url,
        api_key=api_key,
        allow_insecure_http=True,
        source=source,
        summary=summary,
    )


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_the_adapter_sends_the_texts_and_returns_what_the_api_found(
    fake_groundline: FakeGroundline, is_async: bool
):
    # The findings come in an order no sort would produce: by severity, the
    # unranked one would move, and by text, "Fact A." would come first.
    fake_groundline.reply(
        omission_reply(
            flagged=True,
            score=0.25,
            evaluator="omission_all_haiku",
            findings=[
                finding("Fact C.", severity="supporting", verdict="partial"),
                finding("Fact B.", severity=None, verdict="absent"),
                finding("Fact A.", severity="critical", verdict="absent"),
            ],
        )
    )

    result = run_check(fake_groundline, is_async=is_async)

    assert result == OmissionEvaluationResult(
        flagged=True,
        score=0.25,
        evaluator="omission_all_haiku",
        omissions=[
            Omission(
                omitted_fact="Fact C.",
                severity="supporting",
                omission_verdict="partial",
            ),
            Omission(omitted_fact="Fact B.", severity=None, omission_verdict="absent"),
            Omission(
                omitted_fact="Fact A.", severity="critical", omission_verdict="absent"
            ),
        ],
        disclaimer=DISCLAIMER,
    )
    [request] = fake_groundline.requests
    assert (request.method, request.path) == ("POST", "/v1/omissions")
    assert request.body == {
        "source": "The source text.",
        "summary": "The summary text.",
    }
    assert request.headers["authorization"] == f"Bearer {SECRET_KEY}"


def set_in(reply: dict[str, Any], path: tuple[str | int, ...], value: object):
    """Set the value at `path`, a list of keys and list positions, in `reply`."""
    parent: Any = reply
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value


# Each path leads to a field the adapter reads, and the value is one the SDK
# passes through but the adapter can't use: the wrong type, blank text, a
# severity outside the API's three, or a commission finding in an omission
# evaluation's answer.
@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("flagged",), "yes"),
        (("score",), "high"),
        (("findings", 0, "statement"), None),
        (("findings", 0, "statement"), 3),
        (("findings", 0, "statement"), " \n"),
        (("findings", 0, "severity"), "major"),
        (("findings", 0, "severity"), 3),
        (("findings", 0, "verdict"), "contradicted"),
        (("findings", 0, "type"), "commission"),
        (("metadata", "pipeline"), None),
        (("metadata", "pipeline"), 3),
        (("metadata", "pipeline"), ""),
        (("metadata", "disclaimer"), None),
    ],
    ids=str,
)
def test_an_answer_with_an_unusable_field_raises_an_error_naming_it(
    fake_groundline: FakeGroundline, path: tuple[str | int, ...], value: object
):
    # The SDK doesn't check types, and it keeps a severity it doesn't know as
    # it came. Without the adapter's check, a string would decide the test
    # case's pass or fail, an unknown severity or a commission would appear in
    # the reason as if it were an omission, blank text would leave a gap in the
    # reason where the fact or evaluator goes, and a value that isn't text would
    # raise a TypeError, which makes DeepEval pay for the evaluation a second
    # time.
    reply = omission_reply(findings=[finding("Fact A.")])
    set_in(reply, path, value)
    fake_groundline.reply(reply)
    # In backticks, so that "type" can't match an ordinary word in the message.
    field = f"`{path[-1]}`"

    with pytest.raises(sdk.GroundlineError) as raised:
        run_check(fake_groundline, is_async=False)

    assert field in str(raised.value), str(raised.value)


@pytest.mark.parametrize("score", [-0.01, 1.01, float("nan")], ids=str)
def test_an_answer_with_a_score_outside_0_to_1_raises_an_error_naming_it(
    fake_groundline: FakeGroundline, score: float
):
    # An unflagged answer scoring 1.7, or NaN, would otherwise show as a pass.
    fake_groundline.reply(omission_reply(flagged=False, score=score))

    with pytest.raises(sdk.GroundlineError) as raised:
        run_check(fake_groundline, is_async=False)

    assert "score" in str(raised.value), str(raised.value)


@pytest.mark.parametrize(("flagged", "score"), [(True, 0.0), (False, 1.0)])
def test_scores_of_exactly_0_and_1_are_accepted(
    fake_groundline: FakeGroundline, flagged: bool, score: float
):
    fake_groundline.reply(omission_reply(flagged=flagged, score=score))
    assert run_check(fake_groundline, is_async=False).score == score


# A flagged result scores below 0.5, and an unflagged one scores 0.5 or more.
# Each case breaks that rule right at the boundary.
@pytest.mark.parametrize(
    ("flagged", "score"),
    [(True, 0.5), (False, 0.4999)],
    ids=["flagged-at-the-pass-line", "not-flagged-below-it"],
)
def test_a_flag_that_disagrees_with_the_score_raises_an_error_naming_both(
    fake_groundline: FakeGroundline, flagged: bool, score: float
):
    fake_groundline.reply(omission_reply(flagged=flagged, score=score))

    with pytest.raises(sdk.GroundlineError) as raised:
        run_check(fake_groundline, is_async=False)

    message = str(raised.value)
    assert str(flagged) in message and str(score) in message, message


def parse_module(name: str) -> ast.Module:
    path = PACKAGE_FOLDER / name
    return ast.parse(path.read_text(), filename=str(path))


def test_only_the_adapter_calls_the_api_so_no_other_module_holds_a_response():
    # The adapter hands back its own OmissionEvaluationResult (see the first
    # test), so a field the API renames needs changing in this one module only.
    api_names = {"evaluate_omissions", "evaluate_omissions_async", "OmissionsResponse"}
    users = {
        path.name
        for path in sorted(PACKAGE_FOLDER.glob("*.py"))
        for node in ast.walk(parse_module(path.name))
        if (isinstance(node, ast.Attribute) and node.attr in api_names)
        or (isinstance(node, ast.Name) and node.id in api_names)
        or (
            isinstance(node, ast.ImportFrom)
            and any(alias.name in api_names for alias in node.names)
        )
    }
    assert users == {"_adapter.py"}, users


def test_the_adapter_imports_nothing_from_deepeval():
    imported: set[str] = set()
    for node in ast.walk(parse_module("_adapter.py")):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert not {name for name in imported if name.split(".")[0] == "deepeval"}, imported
