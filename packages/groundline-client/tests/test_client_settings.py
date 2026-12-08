"""Where the client's URL and API key come from, and what if they're missing."""

from typing import Any

import groundline_client as sdk
import pytest
from conftest import API_KEY_VARIABLE, URL_VARIABLE, FakeServer

PUBLIC_NAMES = [
    "GroundlineClient",
    "GroundlineSetupError",
    "GroundlineError",
    "AuthenticationError",
    "RateLimitError",
    "InvalidRequestError",
    "RequestTooLargeError",
    "ServerUnavailableError",
    "GroundlineTimeoutError",
    "ClientClosedError",
    "OmissionsRequest",
    "OmissionsResponse",
    "CommissionsRequest",
    "CommissionsResponse",
    "ErrorBody",
    "InvalidRequestBody",
    "GetHealthResponseGetHealth",
    "GetReadyResponseGetReady",
]
UNUSED_URL = "http://127.0.0.1:9"  # nothing listens here; a request would fail


def test_the_client_and_the_models_its_methods_use_are_importable_from_the_package():
    missing = [name for name in PUBLIC_NAMES if not hasattr(sdk, name)]
    assert not missing
    assert set(PUBLIC_NAMES) <= set(sdk.__all__)


def test_a_setup_error_is_a_value_error():
    assert issubclass(sdk.GroundlineSetupError, ValueError)


def test_arguments_alone_are_enough(fake_server: FakeServer, api_key: str):
    client: Any = sdk.GroundlineClient(
        api_url=fake_server.url, api_key=api_key, allow_insecure_http=True
    )
    client.health()
    assert fake_server.requests[-1].headers["authorization"] == f"Bearer {api_key}"


def test_environment_variables_alone_are_enough(
    fake_server: FakeServer, api_key: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(URL_VARIABLE, fake_server.url)
    monkeypatch.setenv(API_KEY_VARIABLE, api_key)
    client: Any = sdk.GroundlineClient(allow_insecure_http=True)
    client.health()
    assert fake_server.requests[-1].headers["authorization"] == f"Bearer {api_key}"


def test_arguments_win_over_environment_variables(
    fake_server: FakeServer, api_key: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(URL_VARIABLE, UNUSED_URL)
    monkeypatch.setenv(API_KEY_VARIABLE, "environment-key")
    client: Any = sdk.GroundlineClient(
        api_url=fake_server.url, api_key=api_key, allow_insecure_http=True
    )
    client.health()
    assert fake_server.requests[-1].headers["authorization"] == f"Bearer {api_key}"


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_a_blank_argument_raises_instead_of_using_the_environment_variable(
    blank: str, fake_server: FakeServer, api_key: str, monkeypatch: pytest.MonkeyPatch
):
    # A blank argument usually means a secret that didn't load. Using the
    # variable would send a different API key from the one the caller meant.
    monkeypatch.setenv(URL_VARIABLE, fake_server.url)
    monkeypatch.setenv(API_KEY_VARIABLE, api_key)
    with pytest.raises(sdk.GroundlineSetupError, match=r"api_key= is blank"):
        sdk.GroundlineClient(api_key=blank)
    with pytest.raises(sdk.GroundlineSetupError, match=r"api_url= is blank"):
        sdk.GroundlineClient(api_url=blank)


def test_a_trailing_slash_on_the_url_is_tolerated(
    fake_server: FakeServer, api_key: str
):
    client: Any = sdk.GroundlineClient(
        api_url=fake_server.url + "/", api_key=api_key, allow_insecure_http=True
    )
    client.health()
    assert fake_server.requests[-1].path == "/health"


def test_a_missing_url_fails_at_once_and_names_only_the_url(api_key: str):
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(api_key=api_key)
    assert URL_VARIABLE in str(raised.value)
    assert API_KEY_VARIABLE not in str(raised.value)


def test_a_missing_api_key_fails_at_once_and_names_only_the_api_key(
    fake_server: FakeServer,
):
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(api_url=fake_server.url, allow_insecure_http=True)
    assert API_KEY_VARIABLE in str(raised.value)
    assert URL_VARIABLE not in str(raised.value)


def test_missing_both_names_both():
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient()
    assert URL_VARIABLE in str(raised.value)
    assert API_KEY_VARIABLE in str(raised.value)


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_a_blank_argument_fails_at_once_even_with_no_variable_set(
    blank: str, fake_server: FakeServer, api_key: str
):
    with pytest.raises(sdk.GroundlineSetupError, match="api_key= is blank"):
        sdk.GroundlineClient(
            api_url=fake_server.url, api_key=blank, allow_insecure_http=True
        )
    with pytest.raises(sdk.GroundlineSetupError, match="api_url= is blank"):
        sdk.GroundlineClient(api_url=blank, api_key=api_key)


def test_a_blank_environment_variable_counts_as_missing(
    api_key: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(URL_VARIABLE, "  ")
    with pytest.raises(sdk.GroundlineSetupError, match=URL_VARIABLE):
        sdk.GroundlineClient(api_key=api_key)


@pytest.mark.parametrize(
    "bad_url", ["localhost:8000", "ftp://example.test", "SENTINEL-not-a-url"]
)
def test_a_url_that_is_not_http_or_https_fails_without_echoing_it(
    bad_url: str, api_key: str
):
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(api_url=bad_url, api_key=api_key)
    assert URL_VARIABLE in str(raised.value)
    assert bad_url not in str(raised.value)


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://host:SENTINEL",  # a port that isn't a number
        "http://:80/SENTINEL",  # no host
        "http://SENTINEL host",  # a space in the host
        "http://user:SENTINEL@host",  # a password in the URL; betterleaks:allow a dummy
        "http://SENTINEL@host",  # a user name in the URL
        "https://host/?x=SENTINEL",  # a query string
        "https://host/#SENTINEL",  # a fragment
    ],
)
def test_a_url_that_a_request_would_reject_fails_at_creation_without_echoing_it(
    bad_url: str, api_key: str
):
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(api_url=bad_url, api_key=api_key)
    assert URL_VARIABLE in str(raised.value)
    assert "SENTINEL" not in str(raised.value)
    assert "SENTINEL" not in repr(raised.value)


def test_a_malformed_url_raises_a_setup_error_without_echoing_it(api_key: str):
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(api_url="http://[SENTINEL", api_key=api_key)
    assert URL_VARIABLE in str(raised.value)
    assert "SENTINEL" not in str(raised.value)


@pytest.mark.parametrize("bad_key", ["kéy-SECRET", "ke\ny-SECRET"])
def test_an_api_key_that_cannot_go_in_a_header_fails_at_creation_without_echoing_it(
    bad_key: str, fake_server: FakeServer
):
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(
            api_url=fake_server.url, api_key=bad_key, allow_insecure_http=True
        )
    assert API_KEY_VARIABLE in str(raised.value)
    assert "SECRET" not in str(raised.value)
    assert "SECRET" not in repr(raised.value)


def test_an_environment_api_key_that_cannot_go_in_a_header_also_fails_at_creation(
    fake_server: FakeServer, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(API_KEY_VARIABLE, "kéy-SECRET")
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(api_url=fake_server.url, allow_insecure_http=True)
    assert "SECRET" not in repr(raised.value)


def test_the_url_argument_is_api_url_and_the_old_name_is_refused(
    fake_server: FakeServer, api_key: str
):
    # Nothing is published yet, so base_url= has no alias: a caller still using
    # it gets Python's own error instead of a silent second name.
    client: Any = sdk.GroundlineClient(
        api_url=fake_server.url, api_key=api_key, allow_insecure_http=True
    )
    client.health()
    with pytest.raises(TypeError, match="base_url"):
        sdk.GroundlineClient(base_url=fake_server.url, api_key=api_key)  # pyright: ignore[reportCallIssue]


def test_the_url_can_be_the_first_positional_argument(
    fake_server: FakeServer, api_key: str
):
    client: Any = sdk.GroundlineClient(
        fake_server.url, api_key, allow_insecure_http=True
    )
    client.health()
    assert fake_server.requests[-1].path == "/health"


def test_a_missing_url_message_says_to_pass_api_url(api_key: str):
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(api_key=api_key)
    assert f"pass api_url= or set {URL_VARIABLE}" in str(raised.value)
    assert "base_url" not in str(raised.value)


def test_an_unusable_url_message_says_it_came_from_api_url(api_key: str):
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(api_url="ftp://example.test", api_key=api_key)
    assert f"from api_url= or {URL_VARIABLE}" in str(raised.value)
    assert "base_url" not in str(raised.value)


@pytest.mark.parametrize(
    "bad_key", [b"SECRET", b"", bytearray(b"SECRET"), 8675309, ["SECRET"]]
)
def test_an_api_key_that_is_not_a_string_fails_without_echoing_it(
    bad_key: Any, fake_server: FakeServer, api_key: str, monkeypatch: pytest.MonkeyPatch
):
    # The variable is set to show it isn't used instead of the bad argument.
    monkeypatch.setenv(API_KEY_VARIABLE, api_key)
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(
            api_url=fake_server.url, api_key=bad_key, allow_insecure_http=True
        )
    assert str(raised.value) == "api_key= must be a string."


@pytest.mark.parametrize("bad_url", [b"http://SENTINEL", 8675309])
def test_a_url_that_is_not_a_string_fails_without_echoing_it(
    bad_url: Any, api_key: str
):
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(api_url=bad_url, api_key=api_key)
    assert str(raised.value) == "api_url= must be a string."


LOCAL_HTTP_URLS = [
    "http://localhost:8000",
    "HTTP://LocalHost:8000",
    "http://127.0.0.1:8000/api",
    "http://[::1]:8000",
]
OTHER_HTTP_URLS = [
    "http://example.test/SENTINEL",
    "http://localhost.example.test/SENTINEL",
    "http://127.0.0.1.example.test/SENTINEL",
    "http://localhost./SENTINEL",
    "http://127.0.0.2/SENTINEL",
    "http://0.0.0.0/SENTINEL",
    "http://host.docker.internal/SENTINEL",
]
LOCAL_HTTP_NEEDS_OPT_IN = (
    "The API URL uses http://. To send your API key unencrypted to a server on "
    "this machine, pass allow_insecure_http=True."
)
HTTP_ONLY_FOR_THIS_MACHINE = (
    "The API URL must use https://. http:// is only accepted for a server on "
    "this machine: localhost, 127.0.0.1 or [::1]."
)


@pytest.mark.parametrize("url", LOCAL_HTTP_URLS)
def test_http_to_this_machine_is_accepted_with_the_opt_in(url: str, api_key: str):
    sdk.GroundlineClient(url, api_key, allow_insecure_http=True)


@pytest.mark.parametrize("opted_in", [False, True])
def test_https_is_accepted_for_any_host_with_or_without_the_opt_in(
    opted_in: bool, api_key: str
):
    sdk.GroundlineClient("https://example.test", api_key, allow_insecure_http=opted_in)


@pytest.mark.parametrize("url", LOCAL_HTTP_URLS)
def test_http_to_this_machine_without_the_opt_in_says_how_to_opt_in(
    url: str, api_key: str
):
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(url, api_key)
    assert str(raised.value) == LOCAL_HTTP_NEEDS_OPT_IN


def test_the_http_rule_also_covers_a_url_from_the_environment(
    api_key: str, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(URL_VARIABLE, "http://localhost:8000")
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(api_key=api_key)
    assert str(raised.value) == LOCAL_HTTP_NEEDS_OPT_IN


@pytest.mark.parametrize("opted_in", [False, True])
@pytest.mark.parametrize("url", OTHER_HTTP_URLS)
def test_http_to_any_other_host_is_refused_without_echoing_the_url(
    url: str, opted_in: bool, api_key: str
):
    options: dict[str, Any] = {"allow_insecure_http": True} if opted_in else {}
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(url, api_key, **options)
    # The whole message is fixed wording, so none of the URL is in it.
    assert str(raised.value) == HTTP_ONLY_FOR_THIS_MACHINE


@pytest.mark.parametrize("url", ["https://example.test", "http://localhost:8000"])
@pytest.mark.parametrize("opt_in", ["False", "true", 0, 1, None])
def test_an_opt_in_that_is_not_true_or_false_is_refused(
    opt_in: Any, url: str, api_key: str
):
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient(url, api_key, allow_insecure_http=opt_in)
    assert str(raised.value) == "allow_insecure_http= must be True or False."


def test_a_bad_opt_in_is_reported_with_the_other_bad_options(api_key: str):
    options: dict[str, Any] = {"allow_insecure_http": "true", "max_attempts": 0}
    with pytest.raises(sdk.GroundlineSetupError) as raised:
        sdk.GroundlineClient("http://localhost:8000", api_key, **options)
    assert str(raised.value) == (
        "allow_insecure_http= must be True or False. "
        "max_attempts= must be a whole number of 1 or more."
    )
