"""What the API tests that fake the model share."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from groundline_core.api import common
from groundline_core.app import app
from tests.auth_helpers import FakeKeys
from tests.fakes import FakeClient


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """No real .env, and no client override left behind."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(app.state, "api_keys", FakeKeys(), raising=False)
    yield
    app.dependency_overrides.clear()


def use_client(replies: Callable[[str], str] | None) -> FakeClient | None:
    """Answer the model's calls with these replies; None leaves the real client."""
    client = FakeClient(replies) if replies else None
    app.dependency_overrides[common.model_client] = lambda: client
    return client
