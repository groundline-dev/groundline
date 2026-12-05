"""Keeps DeepEval from reaching outside the test run.

DeepEval reads these settings when it's first imported, so they're set here,
before any test file imports it. They stop DeepEval from sending usage data,
from loading the repository's `.env` (which could hold a real groundline key),
and from uploading results to Confident AI.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fake_groundline import API_KEY_VARIABLE, URL_VARIABLE, FakeGroundline

os.environ["DEEPEVAL_TELEMETRY_OPT_OUT"] = "1"
os.environ["DEEPEVAL_DISABLE_DOTENV"] = "1"
os.environ.pop("CONFIDENT_API_KEY", None)
os.environ.pop("API_KEY", None)


@pytest.fixture
def fake_groundline() -> Iterator[FakeGroundline]:
    with FakeGroundline().running() as server:
        yield server


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """A developer's own groundline settings must not change what a test sees."""
    monkeypatch.delenv(URL_VARIABLE, raising=False)
    monkeypatch.delenv(API_KEY_VARIABLE, raising=False)


@pytest.fixture(autouse=True)
def work_in_a_temporary_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """DeepEval writes a `.deepeval/` folder into the current folder on every run."""
    monkeypatch.chdir(tmp_path)
