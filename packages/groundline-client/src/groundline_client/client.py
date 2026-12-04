"""The one object a developer creates to call a groundline deployment's API."""

import math
import os
import warnings
from types import ModuleType, TracebackType
from typing import Any, Self

import httpx2

from ._generated.api.default import get_health, get_ready
from ._generated.api.v1 import evaluate_commissions, evaluate_omissions
from ._generated.client import AuthenticatedClient
from ._generated.models import (
    CommissionsRequest,
    CommissionsResponse,
    GetHealthResponseGetHealth,
    GetReadyResponseGetReady,
    OmissionsRequest,
    OmissionsResponse,
)
from ._http import AsyncErrorRaisingClient, ErrorRaisingClient, Limits
from .errors import GroundlineError, GroundlineSetupError

# Retries and time limits (see the README). An attempt may take 150 s because the
# server allows a check 120 s; the whole call, retries included, 180 s.
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_MAX_RETRY_SECONDS = 180.0
DEFAULT_CONNECT_TIMEOUT_SECONDS = 5.0
DEFAULT_TIMEOUT_SECONDS = 150.0

URL_VARIABLE = "GROUNDLINE_API_URL"
API_KEY_VARIABLE = "GROUNDLINE_API_KEY"
_CLOSED_MESSAGE = "This client is closed. Create a new one."
# The only hosts `http://` is accepted for, as `httpx2.URL.host` spells them.
_THIS_MACHINE_HOSTS = ("localhost", "127.0.0.1", "::1")


def _is_usable_url(url: str) -> bool:
    """http or https, a valid host, no user name, password, query or fragment.

    Whether `http://` is allowed for that host is `_http_problem`'s question.

    A path such as `/api` is fine: the client adds each route after it.
    """
    try:
        parts = httpx2.URL(url)
    except (httpx2.InvalidURL, ValueError):
        return False
    # httpx2 percent-encodes characters a host can't hold, such as a space or
    # a stray "[", instead of rejecting them, so a "%" in the host means a typo.
    return (
        parts.scheme in ("http", "https")
        and bool(parts.host)
        and "%" not in parts.host
        and not parts.userinfo
        and not parts.query
        and not parts.fragment
    )


def _http_problem(url: str, allow_insecure_http: object) -> str | None:
    """Why this usable URL may not be called over `http://`, or None if it may be.

    The API key goes with every request, so `http://` is only for a server on
    this machine, and only when the caller asked for it.
    """
    parts = httpx2.URL(url)
    if parts.scheme != "http":
        return None
    if parts.host not in _THIS_MACHINE_HOSTS:
        return (
            "The API URL must use https://. http:// is only accepted for a "
            "server on this machine."
        )
    if allow_insecure_http is not True:
        return (
            "The API URL uses http://. To send your API key unencrypted to a "
            "server on this machine, pass allow_insecure_http=True."
        )
    return None


def _choose(
    argument: object, variable: str, name: str, problems: list[str]
) -> str | None:
    """The argument, else the environment variable, else None.

    An argument that isn't a string is a problem, and is not decoded. A blank
    argument is a problem too, not a reason to use the variable: it usually means
    a secret that didn't load. A blank variable counts as not set.
    """
    if argument is not None:
        if not isinstance(argument, str):
            problems.append(f"{name}= must be a string.")
            return None
        if argument.strip():
            return argument.strip()
        problems.append(
            f"{name}= is blank. Pass a value, or leave it out to use {variable}."
        )
        return None
    return os.environ.get(variable, "").strip() or None


# What the generated code raises when a 2xx body isn't what it expects (a
# RecursionError is deeply nested JSON).
_PARSE_ERRORS = (ValueError, KeyError, TypeError, AttributeError, RecursionError)
_UNREADABLE_ANSWER = "The API's answer was not in the expected form."


def _read[Result](
    operation: ModuleType,
    model: type[Result],
    client: AuthenticatedClient,
    response: httpx2.Response,
) -> Result:
    """The 2xx `response` parsed as `model`, or an error with its status.

    Only the parsing is inside the `try`: the generated code raises the errors
    below when a body isn't what it expects, and returns None for a 2xx it
    doesn't document, such as a 202. A mistake in the caller's own request is
    raised earlier, in `_call`, and isn't reported as a bad answer.
    """
    try:
        result = operation._parse_response(  # pyright: ignore[reportPrivateUsage]
            client=client, response=response
        )
    except _PARSE_ERRORS:
        # Raised below, outside this block, so the error has no `__context__`.
        result = None
    if not isinstance(result, model):
        raise GroundlineError(_UNREADABLE_ANSWER, status_code=response.status_code)
    return result


def _call[Result](
    operation: ModuleType,
    model: type[Result],
    client: AuthenticatedClient,
    **arguments: Any,
) -> Result:
    """Run a generated operation: build the request, send it, read the answer.

    These are the steps of the generated `sync`, done here so each can fail its
    own way. `_get_kwargs` and `_parse_response` are the generated module's own
    helpers; a test fails if a regeneration renames them.
    """
    request = operation._get_kwargs(**arguments)  # pyright: ignore[reportPrivateUsage]
    response = client.get_httpx_client().request(**request)
    return _read(operation, model, client, response)


async def _call_async[Result](
    operation: ModuleType,
    model: type[Result],
    client: AuthenticatedClient,
    **arguments: Any,
) -> Result:
    request = operation._get_kwargs(**arguments)  # pyright: ignore[reportPrivateUsage]
    response = await client.get_async_httpx_client().request(**request)
    return _read(operation, model, client, response)


def _is_positive_finite_number(value: Any) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value) and value > 0
    except OverflowError:  # a whole number too big to convert to a float
        return False


def _option_problems(
    max_attempts: Any,
    max_retry_seconds: Any,
    connect_timeout_seconds: Any,
    timeout_seconds: Any,
    allow_insecure_http: Any,
) -> list[str]:
    """One message per bad option. Never holds a value."""
    problems: list[str] = []
    if not isinstance(allow_insecure_http, bool):
        problems.append("allow_insecure_http= must be True or False.")
    if (
        not isinstance(max_attempts, int)
        or isinstance(max_attempts, bool)
        or max_attempts < 1
    ):
        problems.append("max_attempts= must be a whole number of 1 or more.")
    seconds = {
        "max_retry_seconds": max_retry_seconds,
        "connect_timeout_seconds": connect_timeout_seconds,
        "timeout_seconds": timeout_seconds,
    }
    for name, value in seconds.items():
        if not _is_positive_finite_number(value):
            problems.append(f"{name}= must be a number of seconds above 0.")
    return problems


def _resolve_url_and_api_key(
    api_url: str | None,
    api_key: str | None,
    allow_insecure_http: object,
    problems: list[str],
) -> tuple[str, str] | GroundlineSetupError:
    """The URL and API key to use, or the error to raise, saying which is wrong.

    `problems` holds what is already known to be wrong, and the error lists it
    too. The error is returned, not raised, so the API key is no longer a local
    variable of any frame in its traceback.
    """
    chosen_url = _choose(api_url, URL_VARIABLE, "api_url", problems)
    chosen_api_key = _choose(api_key, API_KEY_VARIABLE, "api_key", problems)
    if chosen_url is None:
        if api_url is None:
            problems.append(f"No API URL: pass api_url= or set {URL_VARIABLE}.")
    elif not _is_usable_url(chosen_url):
        problems.append(
            "The API URL must be an https:// address (or http:// for a server on "
            "this machine) with a valid host and no user name, password, query "
            "or fragment "
            f"(from api_url= or {URL_VARIABLE})."
        )
    elif http_problem := _http_problem(chosen_url, allow_insecure_http):
        problems.append(http_problem)
    if chosen_api_key is None:
        if api_key is None:
            problems.append(f"No API key: pass api_key= or set {API_KEY_VARIABLE}.")
    elif not (chosen_api_key.isascii() and chosen_api_key.isprintable()):
        # Sending it would fail with an error that holds the whole header value.
        problems.append(
            "The API key has a character that can't be sent in an HTTP header "
            f"(from api_key= or {API_KEY_VARIABLE})."
        )
    if problems or chosen_url is None or chosen_api_key is None:
        return GroundlineSetupError(" ".join(problems))
    return chosen_url, chosen_api_key


class _ApiKeyHidingClient(AuthenticatedClient):
    """The generated client, with retries and time limits and a `repr` hiding the key.

    Its sync and async sides can each be closed for good, whether or not a
    connection was ever made.

    The generated client builds a plain `httpx2` client on first use; this one
    builds the retrying ones from `_http.py` instead, with the same arguments.
    Its `repr` would otherwise print the API key twice: as `token`, and in its
    headers after the first call. Tools that dump a traceback's local variables
    call `repr` on it.

    `with_headers`, `with_cookies` and `with_timeout` of the generated client
    don't work on it, because they rebuild the client without `limits`. Nothing
    in the SDK calls them.
    """

    def __init__(self, *, limits: Limits, **arguments: Any) -> None:
        super().__init__(**arguments)
        self._limits = limits
        self.is_sync_closed = False
        self.is_async_closed = False

    def close_sync(self) -> None:
        self.is_sync_closed = True
        if self._client is not None:
            self._client.close()

    async def close_async(self) -> None:
        self.is_async_closed = True
        if self._async_client is not None:
            await self._async_client.aclose()

    def __repr__(self) -> str:
        return f"AuthenticatedClient(base_url={self._base_url!r}, token=<hidden>)"

    def _httpx_arguments(self) -> dict[str, Any]:
        # Mirrors the body of the generated `AuthenticatedClient.get_httpx_client`,
        # minus `timeout`, which each attempt sets itself. A test compares the
        # argument names, so a regeneration that changes them fails it.
        self._headers[self.auth_header_name] = (
            f"{self.prefix} {self.token}" if self.prefix else self.token
        )
        return {
            "base_url": self._base_url,
            "cookies": self._cookies,
            "headers": self._headers,
            "verify": self._verify_ssl,
            "follow_redirects": self._follow_redirects,
            **self._httpx_args,
        }

    def get_httpx_client(self) -> httpx2.Client:
        if self.is_sync_closed:
            raise RuntimeError(_CLOSED_MESSAGE)
        if self._client is None:
            self._client = ErrorRaisingClient(
                limits=self._limits, **self._httpx_arguments()
            )
        return self._client

    def get_async_httpx_client(self) -> httpx2.AsyncClient:
        if self.is_async_closed:
            raise RuntimeError(_CLOSED_MESSAGE)
        if self._async_client is None:
            self._async_client = AsyncErrorRaisingClient(
                limits=self._limits, **self._httpx_arguments()
            )
        return self._async_client


class GroundlineClient:
    """Calls a groundline deployment's API with an API key.

    The URL and API key come from the arguments, or else from the environment
    variables `GROUNDLINE_API_URL` and `GROUNDLINE_API_KEY`; an argument wins
    over its variable. A missing, blank or unusable value raises
    `GroundlineSetupError` here, before any request is made.

    The URL must use `https://`. `http://` is accepted only for `localhost`,
    `127.0.0.1` or `[::1]` with `allow_insecure_http=True`, and those requests
    ignore proxies set in the environment. Redirects are not followed.

    A temporary failure (a 408, 429, 502, 503 or 504 answer, a timeout or a
    connection error) is retried with a growing, randomized wait, honoring a
    `Retry-After` header. An answer with `X-Should-Retry: false`, which the API
    sends with a setup error, is not retried. `max_attempts` counts the first
    request, so 1 turns retries off. `max_retry_seconds` limits the whole call,
    retries included, and `timeout_seconds` one attempt;
    `connect_timeout_seconds` limits setting up the connection. Async calls are
    cut off at those limits. In a sync call each step (waiting for a connection,
    connecting, sending, and each wait for reply data) is limited separately, so
    an attempt can take longer than `timeout_seconds`. Retrying a check can
    repeat paid model work.

    Each operation has a sync method and an `_async` one. Use the client in a
    `with` block (or `async with`) to close its connections when you are done, or
    call `close()` or `aclose()`.
    A method returns the parsed result, and raises a `GroundlineError` (or one of
    its subclasses, see `errors.py`) for an error answer, a timeout, a
    connection failure, or an answer it can't read. A flagged summary is a
    result, not an error.
    """

    def __init__(
        self,
        api_url: str | None = None,
        api_key: str | None = None,
        *,
        max_attempts: int = DEFAULT_MAX_ATTEMPTS,
        max_retry_seconds: float = DEFAULT_MAX_RETRY_SECONDS,
        connect_timeout_seconds: float = DEFAULT_CONNECT_TIMEOUT_SECONDS,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        allow_insecure_http: bool = False,
    ) -> None:
        problems = _option_problems(
            max_attempts,
            max_retry_seconds,
            connect_timeout_seconds,
            timeout_seconds,
            allow_insecure_http,
        )
        outcome = _resolve_url_and_api_key(
            api_url, api_key, allow_insecure_http, problems
        )
        # Tools that print a traceback's local variables would show the API key
        # in this frame, so drop both arguments before raising: with the two
        # swapped, the key is in `api_url`.
        del api_url, api_key
        if isinstance(outcome, GroundlineSetupError):
            raise outcome
        self._api_url, resolved_api_key = outcome
        # An accepted `http://` URL is on this machine, and a proxy from the
        # environment would receive the API key unencrypted, so ignore those.
        is_local_http = httpx2.URL(self._api_url).scheme == "http"
        self._client = _ApiKeyHidingClient(
            base_url=self._api_url,
            token=resolved_api_key,
            httpx_args={"trust_env": False} if is_local_http else {},
            limits=Limits(
                max_attempts=max_attempts,
                max_retry_seconds=max_retry_seconds,
                timeout_seconds=timeout_seconds,
                connect_timeout_seconds=connect_timeout_seconds,
            ),
        )

    def __repr__(self) -> str:
        return f"GroundlineClient(api_url={self._api_url!r})"

    def close(self) -> None:
        """Close the sync connections. Later sync calls raise `RuntimeError`.

        Async connections stay open: use `aclose()` if you made async calls.
        """
        self._client.close_sync()

    async def aclose(self) -> None:
        """Close the sync and async connections. Later calls raise `RuntimeError`.

        Await it in the same event loop as your async calls.
        """
        try:
            await self._client.close_async()
        finally:
            self._client.close_sync()

    def __enter__(self) -> Self:
        self._client.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        async_http = self._client._async_client  # pyright: ignore[reportPrivateUsage]
        if async_http is not None and not async_http.is_closed:
            warnings.warn(
                "This client made async calls inside a plain `with` block, which "
                "can't close the async connection. Use `async with` instead.",
                RuntimeWarning,
                stacklevel=2,
            )
        if not self._client.is_sync_closed:  # `close()` was called in the block
            self._client.__exit__(exc_type, exc, traceback)

    async def __aenter__(self) -> Self:
        await self._client.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        # Close the sync connection too, if a sync call made one: closing a
        # client that was never used would build one just to throw it away.
        # A side already closed inside the block is left alone.
        try:
            if not self._client.is_async_closed:
                await self._client.__aexit__(exc_type, exc, traceback)
        finally:
            has_sync_client = self._client._client is not None  # pyright: ignore[reportPrivateUsage]
            if has_sync_client and not self._client.is_sync_closed:
                self._client.__exit__(exc_type, exc, traceback)

    def evaluate_omissions(self, body: OmissionsRequest) -> OmissionsResponse:
        """Find the facts a summary leaves out (`POST /v1/omissions`)."""
        return _call(evaluate_omissions, OmissionsResponse, self._client, body=body)

    async def evaluate_omissions_async(
        self, body: OmissionsRequest
    ) -> OmissionsResponse:
        """Find the facts a summary leaves out (`POST /v1/omissions`)."""
        return await _call_async(
            evaluate_omissions, OmissionsResponse, self._client, body=body
        )

    def evaluate_commissions(self, body: CommissionsRequest) -> CommissionsResponse:
        """Find the claims the source doesn't support (`POST /v1/commissions`)."""
        return _call(evaluate_commissions, CommissionsResponse, self._client, body=body)

    async def evaluate_commissions_async(
        self, body: CommissionsRequest
    ) -> CommissionsResponse:
        """Find the claims the source doesn't support (`POST /v1/commissions`)."""
        return await _call_async(
            evaluate_commissions, CommissionsResponse, self._client, body=body
        )

    def health(self) -> GetHealthResponseGetHealth:
        """Whether the app is running (`GET /health`)."""
        return _call(get_health, GetHealthResponseGetHealth, self._client)

    async def health_async(self) -> GetHealthResponseGetHealth:
        """Whether the app is running (`GET /health`)."""
        return await _call_async(get_health, GetHealthResponseGetHealth, self._client)

    def ready(self) -> GetReadyResponseGetReady:
        """Whether the app can serve checks (`GET /ready`)."""
        return _call(get_ready, GetReadyResponseGetReady, self._client)

    async def ready_async(self) -> GetReadyResponseGetReady:
        """Whether the app can serve checks (`GET /ready`)."""
        return await _call_async(get_ready, GetReadyResponseGetReady, self._client)
