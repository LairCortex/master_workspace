"""NRI-0030 Д4: a hostile multi-kilobyte error body is clipped at the
parsing boundary — the UI and the journal never see it whole."""
from __future__ import annotations

import httpx
import pytest

from app.infrastructure.http import AppHttpClient
from app.infrastructure.llm.config import LlmConfig
from app.infrastructure.llm.errors import (
    LlmHttpError,
    parse_error_message,
)
from app.infrastructure.llm.remote_provider import RemoteLlmProvider

HOSTILE = "X" * 50_000


async def test_hostile_non_json_body_clipped_in_llm_http_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text=HOSTILE)

    http = AppHttpClient(client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    provider = RemoteLlmProvider(
        LlmConfig(base_url="https://llm.test/v1", model="m"), http, backoffs=(0.0, 0.0)
    )
    try:
        with pytest.raises(LlmHttpError) as exc_info:
            await provider.generate("s", "u", max_tokens=10)
    finally:
        await http.close()

    server_message = exc_info.value.server_message
    assert len(server_message) <= 201
    assert server_message.endswith("…")
    # The user-facing string (what reaches UI and journal) is bounded too.
    assert len(str(exc_info.value)) <= len("Ошибка LLM (статус 400): ") + 201


def test_json_error_message_clipped_too():
    body = '{"error": {"message": "' + HOSTILE + '"}}'
    message = parse_error_message(body)
    assert len(message) <= 201
    assert message.endswith("…")


def test_short_message_untouched():
    assert parse_error_message('{"error": {"message": "bad"}}') == "bad"
