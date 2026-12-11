"""A fake groundline API on a local port, for the DeepEval package's tests.

It answers `POST /v1/omissions` with a body built by `omission_reply` and
`POST /v1/commissions` with one built by `commission_reply`, and records every
request. The answer can depend on the route and the summary in the request, so
test cases and metrics checked at the same time each get their own result.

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
SCHEMAS: dict[str, Any] = json.loads(SPEC_PATH.read_text())["components"]["schemas"]
EXAMPLE_REPLY: dict[str, Any] = SCHEMAS["OmissionsResponse"]["examples"][0]
EXAMPLE_COMMISSION_REPLY: dict[str, Any] = SCHEMAS["CommissionsResponse"]["examples"][0]
OMISSIONS = "/v1/omissions"
COMMISSIONS = "/v1/commissions"

DISCLAIMER = "Test disclaimer: a summary that isn't flagged can still miss facts."
URL_VARIABLE = "GROUNDLINE_API_URL"
API_KEY_VARIABLE = "GROUNDLINE_API_KEY"


def omission_reply(
    *,
    flagged: Any = False,
    score: Any = 0.75,
    omitted_facts: list[str] | None = None,
    disclaimer: str = DISCLAIMER,
) -> dict[str, Any]:
    """The API's documented example, with these values in place of its own.

    `flagged` and `score` take any value, so a test can send a wrong type.
    """
    reply = copy.deepcopy(EXAMPLE_REPLY)
    finding = reply["findings"][0]
    reply["flagged"] = flagged
    reply["score"] = score
    reply["findings"] = [
        {**finding, "statement": statement} for statement in (omitted_facts or [])
    ]
    reply["metadata"]["disclaimer"] = disclaimer
    return reply


def claim(
    words: str, *, severity: Any = "critical", verdict: Any = "contradicted"
) -> dict[str, Any]:
    """A commission finding for `commission_reply`, from the API's example.

    `severity` and `verdict` take any value, so a test can send a wrong one.
    """
    finding = copy.deepcopy(EXAMPLE_COMMISSION_REPLY["findings"][0])
    finding.update(statement=words, severity=severity, verdict=verdict)
    if verdict != "contradicted":
        # Only a contradicted claim has a source passage.
        finding.update(source_evidence=None, evidence_found=None)
    return finding


def commission_reply(
    *,
    flagged: Any = False,
    score: Any = 1.0,
    claims: list[dict[str, Any]] | None = None,
    disclaimer: str = DISCLAIMER,
) -> dict[str, Any]:
    """The API's documented example, with these values in place of its own.

    `flagged` and `score` take any value, so a test can send a wrong type.
    """
    reply = copy.deepcopy(EXAMPLE_COMMISSION_REPLY)
    reply["flagged"] = flagged
    reply["score"] = score
    reply["findings"] = claims or []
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
        self._default: dict[str, tuple[int, Any]] = {
            OMISSIONS: (200, omission_reply()),
            COMMISSIONS: (200, commission_reply()),
        }
        self._by_summary: dict[tuple[str, str], tuple[int, Any]] = {}
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_port}"

    def reply(
        self,
        body: Any,
        *,
        status: int = 200,
        summary: str | None = None,
        path: str = OMISSIONS,
    ):
        """Answer requests to `path` with this status and body from now on.

        With `summary`, only requests that send that summary get this answer.
        """
        if summary is None:
            self._default[path] = (status, body)
        else:
            self._by_summary[path, summary] = (status, body)

    def requests_to(self, path: str) -> list["RecordedRequest"]:
        return [request for request in self.requests if request.path == path]

    def _answer_for(self, path: str, body: Any) -> tuple[int, Any]:
        fields = cast(dict[str, Any], body) if isinstance(body, dict) else {}
        return self._by_summary.get(
            (path, str(fields.get("summary"))), self._default[path]
        )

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
                if self.path in fake._default:
                    status, reply = fake._answer_for(self.path, body)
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
