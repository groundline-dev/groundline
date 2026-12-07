"""Keeps DeepEval from reaching outside the test run.

DeepEval reads these settings when it's first imported, so they're set here,
before any test file imports it. They stop DeepEval from sending usage data,
from loading the repository's `.env` (which could hold a real groundline key),
and from uploading results to Confident AI.

When DeepEval 4 is imported, it copies a Confident AI login that an older
version saved in `.deepeval/.deepeval` back into the environment. That would
undo removing `CONFIDENT_API_KEY`, so the copying is turned off too. When
`DEEPEVAL_CACHE_FOLDER` is an absolute path, DeepEval writes its cache there
instead of in each test's temporary folder, so that variable is removed.
DeepEval 3 has neither behavior and ignores both settings.
"""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fake_groundline import API_KEY_VARIABLE, URL_VARIABLE, FakeGroundline

os.environ["DEEPEVAL_TELEMETRY_OPT_OUT"] = "1"
os.environ["DEEPEVAL_DISABLE_DOTENV"] = "1"
os.environ.pop("CONFIDENT_API_KEY", None)
os.environ["DEEPEVAL_DISABLE_LEGACY_KEYFILE"] = "1"
os.environ.pop("DEEPEVAL_CACHE_FOLDER", None)
os.environ.pop("API_KEY", None)


@pytest.fixture
def fake_groundline() -> Iterator[FakeGroundline]:
    with FakeGroundline().running() as server:
        yield server


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove the developer's own groundline settings, so tests can't read them."""
    monkeypatch.delenv(URL_VARIABLE, raising=False)
    monkeypatch.delenv(API_KEY_VARIABLE, raising=False)


@pytest.fixture(autouse=True)
def work_in_a_temporary_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Run each test in a temporary folder, where DeepEval writes `.deepeval/`."""
    monkeypatch.chdir(tmp_path)
