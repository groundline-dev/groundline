"""A fake groundline API on a local port, for the DeepEval package's tests.

It answers `POST /v1/omissions` with a body built by `omission_reply`, and
records every request. The answer can depend on the summary in the request, so
test cases checked at the same time each get their own result.

The module has its own name, not `conftest`, because pytest loads the SDK's
tests in the same run, and those import their own `conftest` by that name.
"""

import copy
import json
import threading
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

SPEC_PATH = Path(__file__).resolve().parents[2] / "groundline-client" / "openapi.json"
EXAMPLE_REPLY: dict[str, Any] = json.loads(SPEC_PATH.read_text())["components"][
    "schemas"
]["OmissionsResponse"]["examples"][0]

DISCLAIMER = "Test disclaimer: a summary that isn't flagged can still miss facts."
URL_VARIABLE = "GROUNDLINE_API_URL"
API_KEY_VARIABLE = "GROUNDLINE_API_KEY"


EVALUATOR = "omission_all_opus"


def finding(
    statement: str, *, severity: Any = "critical", verdict: Any = "absent"
) -> dict[str, Any]:
    """An omission finding for `omission_reply`, based on the API's example.

    `severity` and `verdict` take any value, so a test can send a wrong one.
    """
    example = copy.deepcopy(EXAMPLE_REPLY["findings"][0])
    return {**example, "statement": statement, "severity": severity, "verdict": verdict}


def omission_reply(
    *,
    flagged: Any = False,
    score: Any = 0.75,
    findings: list[dict[str, Any]] | None = None,
    evaluator: Any = EVALUATOR,
    disclaimer: str = DISCLAIMER,
) -> dict[str, Any]:
    """The API's documented example, with these values in place of its own.

    `flagged`, `score` and `evaluator` take any value, so a test can send a
    wrong type. The evaluator's name goes in `metadata.pipeline`, where the API
    sends it today.
    """
    reply = copy.deepcopy(EXAMPLE_REPLY)
    reply["flagged"] = flagged
    reply["score"] = score
    reply["findings"] = findings or []
    reply["metadata"]["pipeline"] = evaluator
    reply["metadata"]["disclaimer"] = disclaimer
    return reply


@dataclass(frozen=True)
class RecordedRequest:
    method: str
    path: str
    headers: dict[str, str]  # header names in lower case
    body: Any  # the decoded JSON body, or None when there was none


class FakeGroundline:
    def __init__(self) -> None:
        self.requests: list[RecordedRequest] = []
        self._default: tuple[int, Any] = (200, omission_reply())
        self._by_summary: dict[str, tuple[int, Any]] = {}
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_port}"

    def reply(self, body: Any, *, status: int = 200, summary: str | None = None):
        """Answer with this status and body from now on.

        With `summary`, only requests that send that summary get this answer.
        """
        if summary is None:
            self._default = (status, body)
        else:
            self._by_summary[summary] = (status, body)

    def _answer_for(self, body: Any) -> tuple[int, Any]:
        fields = cast(dict[str, Any], body) if isinstance(body, dict) else {}
        return self._by_summary.get(str(fields.get("summary")), self._default)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw) if raw else None
                fake.requests.append(
                    RecordedRequest(
                        method=self.command,
                        path=self.path,
                        headers={k.lower(): v for k, v in self.headers.items()},
                        body=body,
                    )
                )
                if self.path == "/v1/omissions":
                    status, reply = fake._answer_for(body)
                else:
                    status, reply = 404, {"detail": "no such route"}
                payload = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, format: str, *args: Any) -> None:
                pass

        return Handler

    @contextmanager
    def running(self) -> Generator["FakeGroundline"]:
        thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.01},  # shutdown waits up to one poll
            daemon=True,
        )
        thread.start()
        try:
            yield self
        finally:
            self._server.shutdown()
            self._server.server_close()
