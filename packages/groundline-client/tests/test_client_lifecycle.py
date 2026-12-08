"""The client as a context manager closes its connections."""

import asyncio
from typing import Any

import groundline_client as sdk
import pytest
from conftest import FakeServer


def make_client(fake_server: FakeServer, api_key: str) -> Any:
    return sdk.GroundlineClient(
        api_url=fake_server.url, api_key=api_key, allow_insecure_http=True
    )


def http_clients(client: Any) -> tuple[Any, Any]:
    """The sync and async HTTP clients inside, which are None until first used."""
    generated = client._client
    return generated._client, generated._async_client


def test_with_gives_back_the_same_client(fake_server: FakeServer, api_key: str):
    client = make_client(fake_server, api_key)
    with client as entered:
        assert entered is client


def test_leaving_a_with_block_closes_the_sync_connection(
    fake_server: FakeServer, api_key: str
):
    with make_client(fake_server, api_key) as client:
        client.health()
        sync_http, _ = http_clients(client)
        assert not sync_http.is_closed
    assert sync_http.is_closed


def test_a_with_block_closes_the_connection_even_when_its_body_raises(
    fake_server: FakeServer, api_key: str
):
    captured: list[Any] = []
    with pytest.raises(RuntimeError, match="boom"):
        with make_client(fake_server, api_key) as client:
            client.health()
            captured.append(http_clients(client)[0])
            raise RuntimeError("boom")
    assert captured[0].is_closed


def test_leaving_an_async_with_block_closes_the_sync_and_the_async_connections(
    fake_server: FakeServer, api_key: str
):
    async def use() -> tuple[Any, Any]:
        async with make_client(fake_server, api_key) as client:
            client.health()
            await client.health_async()
            sync_http, async_http = http_clients(client)
            assert not sync_http.is_closed
            assert not async_http.is_closed
        return sync_http, async_http

    sync_http, async_http = asyncio.run(use())
    assert sync_http.is_closed
    assert async_http.is_closed


def test_an_async_with_block_closes_the_connections_even_when_its_body_raises(
    fake_server: FakeServer, api_key: str
):
    async def use() -> Any:
        async with make_client(fake_server, api_key) as client:
            await client.health_async()
            _, async_http = http_clients(client)
            try:
                raise RuntimeError("boom")
            finally:
                captured.append(async_http)

    captured: list[Any] = []
    with pytest.raises(RuntimeError, match="boom"):
        asyncio.run(use())
    assert captured[0].is_closed


def test_leaving_a_block_that_made_no_call_does_not_fail(
    fake_server: FakeServer, api_key: str
):
    with make_client(fake_server, api_key):
        pass


def test_an_async_with_block_that_only_made_async_calls_builds_no_sync_connection(
    fake_server: FakeServer, api_key: str
):
    # Closing a sync client that was never used would create one, and its SSL
    # setup, on the event loop just to throw it away.
    async def use() -> Any:
        async with make_client(fake_server, api_key) as client:
            await client.health_async()
        return http_clients(client)[0]

    assert asyncio.run(use()) is None


def test_a_plain_with_block_warns_when_it_leaves_an_async_connection_open(
    fake_server: FakeServer, api_key: str
):
    with pytest.warns(RuntimeWarning, match="async with"):
        with make_client(fake_server, api_key) as client:
            asyncio.run(client.health_async())


def test_a_plain_with_block_that_made_only_sync_calls_does_not_warn(
    fake_server: FakeServer, api_key: str, recwarn: pytest.WarningsRecorder
):
    with make_client(fake_server, api_key) as client:
        client.health()
    assert not [w for w in recwarn if issubclass(w.category, RuntimeWarning)]


CLOSED = "This client is closed"


def test_close_closes_the_sync_connection(fake_server: FakeServer, api_key: str):
    client = make_client(fake_server, api_key)
    client.health()
    sync_http, _ = http_clients(client)
    client.close()
    assert sync_http.is_closed


def test_aclose_closes_the_sync_and_the_async_connections(
    fake_server: FakeServer, api_key: str
):
    async def use() -> tuple[Any, Any]:
        client = make_client(fake_server, api_key)
        client.health()
        await client.health_async()
        sync_http, async_http = http_clients(client)
        await client.aclose()
        return sync_http, async_http

    sync_http, async_http = asyncio.run(use())
    assert sync_http.is_closed
    assert async_http.is_closed


def test_close_leaves_async_calls_working_and_does_not_warn(
    fake_server: FakeServer, api_key: str, recwarn: pytest.WarningsRecorder
):
    client = make_client(fake_server, api_key)

    async def use() -> Any:
        await client.health_async()
        client.close()
        return await client.health_async()

    assert asyncio.run(use())["status"] == "ok"
    assert not [w for w in recwarn if issubclass(w.category, RuntimeWarning)]


def test_closing_an_unused_client_twice_builds_no_connection(
    fake_server: FakeServer, api_key: str
):
    client = make_client(fake_server, api_key)
    client.close()
    client.close()

    async def use() -> None:
        await client.aclose()
        await client.aclose()

    asyncio.run(use())
    assert http_clients(client) == (None, None)


def test_closing_a_used_client_twice_does_not_fail(
    fake_server: FakeServer, api_key: str
):
    async def use() -> None:
        client = make_client(fake_server, api_key)
        client.health()
        await client.health_async()
        client.close()
        client.close()
        await client.aclose()
        await client.aclose()
        client.close()

    asyncio.run(use())


@pytest.mark.parametrize("used_first", [False, True])
def test_a_sync_call_after_close_fails_without_sending_a_request(
    used_first: bool, fake_server: FakeServer, api_key: str
):
    client = make_client(fake_server, api_key)
    if used_first:
        client.health()
    client.close()
    sent = len(fake_server.requests)
    with pytest.raises(RuntimeError, match=CLOSED):
        client.health()
    assert len(fake_server.requests) == sent


@pytest.mark.parametrize("used_first", [False, True])
def test_sync_and_async_calls_after_aclose_fail_without_sending_a_request(
    used_first: bool, fake_server: FakeServer, api_key: str
):
    client = make_client(fake_server, api_key)

    async def use() -> int:
        if used_first:
            client.health()
            await client.health_async()
        await client.aclose()
        sent = len(fake_server.requests)
        with pytest.raises(RuntimeError, match=CLOSED):
            await client.health_async()
        with pytest.raises(RuntimeError, match=CLOSED):
            client.health()
        return sent

    sent = asyncio.run(use())
    assert len(fake_server.requests) == sent


def test_entering_a_with_block_after_close_fails(fake_server: FakeServer, api_key: str):
    client = make_client(fake_server, api_key)
    client.close()
    with pytest.raises(RuntimeError, match=CLOSED):
        with client:
            pass


def test_entering_an_async_with_block_after_aclose_fails(
    fake_server: FakeServer, api_key: str
):
    async def use() -> None:
        client = make_client(fake_server, api_key)
        await client.aclose()
        async with client:
            pass

    with pytest.raises(RuntimeError, match=CLOSED):
        asyncio.run(use())


def test_leaving_a_with_block_after_closing_inside_it_does_not_fail(
    fake_server: FakeServer, api_key: str
):
    with make_client(fake_server, api_key) as client:
        client.health()
        client.close()


@pytest.mark.parametrize("method", ["close", "aclose"])
def test_leaving_an_async_with_block_after_closing_inside_it_does_not_fail(
    method: str, fake_server: FakeServer, api_key: str
):
    async def use() -> tuple[Any, Any]:
        async with make_client(fake_server, api_key) as client:
            client.health()
            await client.health_async()
            if method == "close":
                client.close()
            else:
                await client.aclose()
        return http_clients(client)

    sync_http, async_http = asyncio.run(use())
    assert sync_http.is_closed
    assert async_http.is_closed


def test_aclose_closes_the_sync_connection_even_if_the_async_close_fails(
    fake_server: FakeServer, api_key: str, monkeypatch: pytest.MonkeyPatch
):
    async def fail() -> None:
        raise RuntimeError("boom")

    async def use() -> Any:
        client = make_client(fake_server, api_key)
        client.health()
        await client.health_async()
        sync_http, async_http = http_clients(client)
        monkeypatch.setattr(async_http, "aclose", fail)
        with pytest.raises(RuntimeError, match="boom"):
            await client.aclose()
        return sync_http

    assert asyncio.run(use()).is_closed


def test_the_closed_client_error_is_a_groundline_error_and_a_runtime_error(
    fake_server: FakeServer, api_key: str
):
    client = make_client(fake_server, api_key)
    client.close()
    with pytest.raises(sdk.ClientClosedError) as raised:
        client.health()
    assert isinstance(raised.value, sdk.GroundlineError)
    assert isinstance(raised.value, RuntimeError)


def test_a_with_block_leaves_the_client_closed(fake_server: FakeServer, api_key: str):
    with make_client(fake_server, api_key) as client:
        client.health()
    with pytest.raises(RuntimeError, match=CLOSED):
        client.health()
    with pytest.raises(RuntimeError, match=CLOSED):
        with client:
            pass


@pytest.mark.parametrize("made_a_call", [False, True])
def test_an_async_with_block_leaves_the_client_closed(
    made_a_call: bool, fake_server: FakeServer, api_key: str
):
    client = make_client(fake_server, api_key)

    async def use() -> None:
        async with client:
            if made_a_call:
                await client.health_async()
        with pytest.raises(RuntimeError, match=CLOSED):
            await client.health_async()

    asyncio.run(use())
    # No sync call was made in the block, and one now must not open a connection.
    with pytest.raises(RuntimeError, match=CLOSED):
        client.health()
    assert http_clients(client)[0] is None
