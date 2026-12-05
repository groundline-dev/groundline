"""The adapter: calls the omission check through the SDK and reads the answer.

It is the only module that reads the API's response fields, and it imports
nothing from DeepEval.
"""

import ast
import asyncio
from pathlib import Path

import groundline_client as sdk
import groundline_deepeval_client
import pytest
from fake_groundline import DISCLAIMER, FakeGroundline, omission_reply
from groundline_deepeval_client._adapter import (
    OmissionResult,
    check_omissions,
    check_omissions_async,
)
from groundline_deepeval_client._secret import Secret

SECRET_KEY = "test-key-not-a-real-secret"  # betterleaks:allow a dummy value
PACKAGE_FOLDER = Path(groundline_deepeval_client.__file__).parent


def run_check(fake: FakeGroundline, *, is_async: bool) -> OmissionResult:
    api_key = Secret(SECRET_KEY)
    source, summary = "The source text.", "The summary text."
    if is_async:
        return asyncio.run(
            check_omissions_async(
                api_url=fake.url, api_key=api_key, source=source, summary=summary
            )
        )
    return check_omissions(
        api_url=fake.url, api_key=api_key, source=source, summary=summary
    )


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_the_adapter_sends_the_texts_and_returns_what_the_api_found(
    fake_groundline: FakeGroundline, is_async: bool
):
    fake_groundline.reply(
        omission_reply(flagged=True, score=0.25, missing=["Fact A.", "Fact B."])
    )

    result = run_check(fake_groundline, is_async=is_async)

    assert result == OmissionResult(
        flagged=True,
        score=0.25,
        missing_facts=["Fact A.", "Fact B."],
        disclaimer=DISCLAIMER,
    )
    [request] = fake_groundline.requests
    assert (request.method, request.path) == ("POST", "/v1/omissions")
    assert request.body == {
        "source": "The source text.",
        "summary": "The summary text.",
    }
    assert request.headers["authorization"] == f"Bearer {SECRET_KEY}"


@pytest.mark.parametrize(
    ("field", "value"),
    [("flagged", "yes"), ("score", "high")],
)
def test_an_answer_with_a_wrongly_typed_field_raises_an_error_naming_it(
    fake_groundline: FakeGroundline, field: str, value: str
):
    # The SDK doesn't check types, so without the adapter's own check a string
    # would reach the pass-or-fail decision.
    reply = omission_reply()
    reply[field] = value
    fake_groundline.reply(reply)

    with pytest.raises(sdk.GroundlineError) as raised:
        run_check(fake_groundline, is_async=False)

    assert field in str(raised.value), str(raised.value)


def parse_module(name: str) -> ast.Module:
    path = PACKAGE_FOLDER / name
    return ast.parse(path.read_text(), filename=str(path))


def test_only_the_adapter_calls_the_api_so_no_other_module_holds_a_response():
    # The adapter hands back its own OmissionResult (see the first test), so a
    # field the API renames needs changing in this one module only.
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
