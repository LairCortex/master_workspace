"""Tests for the app-wide httpx client (no network)."""
from __future__ import annotations

import httpx
import pytest

from app.infrastructure.http import (
    AppHttpClient,
    CONNECT_TIMEOUT,
    READ_TIMEOUT,
    create_default_client,
)


def test_timeouts_are_documented_constants():
    assert CONNECT_TIMEOUT == 10.0
    assert READ_TIMEOUT == 120.0


@pytest.mark.asyncio
async def test_create_and_close_lifecycle():
    holder = AppHttpClient()
    try:
        assert not holder.is_closed
        assert isinstance(holder.client, httpx.AsyncClient)
        assert holder.client.timeout.connect == CONNECT_TIMEOUT
        assert holder.client.timeout.read == READ_TIMEOUT
    finally:
        await holder.close()
    assert holder.is_closed


@pytest.mark.asyncio
async def test_close_is_idempotent():
    holder = AppHttpClient()
    await holder.close()
    await holder.close()
    assert holder.is_closed


@pytest.mark.asyncio
async def test_wraps_existing_client():
    inner = httpx.AsyncClient()
    holder = AppHttpClient(client=inner)
    assert holder.client is inner
    await holder.close()
    assert inner.is_closed


def test_client_is_hardened_against_redirects_and_env(monkeypatch):
    """Д7: no redirect chasing, no HTTP(S)_PROXY from the environment."""
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    client = create_default_client()
    assert client.follow_redirects is False
    # trust_env=False → httpx never reads the proxy vars above into mounts.
    assert client._trust_env is False
    assert dict(client._mounts) == {}


def _client_on_mock_transport(handler) -> httpx.AsyncClient:
    """The real default client, with its transport swapped for a mock one.

    ``trust_env=False`` means ``_mounts`` stays empty and every URL resolves to
    ``client._transport``, so replacing that single attribute routes the whole
    client through the handler while keeping the production flags intact.
    """
    client = create_default_client()
    client._transport = httpx.MockTransport(handler)
    return client


@pytest.mark.asyncio
async def test_302_to_foreign_host_is_not_followed_no_second_request():
    """A cross-host 302 is returned raw; the client never chases Location."""
    seen_hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_hosts.append(request.url.host)
        if request.url.host == "api.test":
            return httpx.Response(302, headers={"location": "https://evil.test/x"})
        return httpx.Response(200, text="should never be fetched")

    client = _client_on_mock_transport(handler)
    try:
        response = await client.post("https://api.test/v1/chat/completions", json={})
    finally:
        await client.aclose()

    assert response.status_code == 302
    assert seen_hosts == ["api.test"]  # no second request to evil.test


@pytest.mark.asyncio
async def test_env_proxy_vars_are_ignored_request_goes_directly(monkeypatch):
    """With trust_env=False the request reaches the origin, not the proxy."""
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")  # dead proxy port
    seen_hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_hosts.append(request.url.host)
        return httpx.Response(200, json={"ok": True})

    client = _client_on_mock_transport(handler)
    try:
        response = await client.post("https://api.test/v1/chat/completions", json={})
    finally:
        await client.aclose()

    assert response.status_code == 200
    assert seen_hosts == ["api.test"]
