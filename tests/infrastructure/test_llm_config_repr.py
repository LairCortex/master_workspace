"""NRI-0030 L4: LlmConfig hides api_key from repr."""
from __future__ import annotations

from app.infrastructure.llm.config import LlmConfig


def test_api_key_hidden_from_repr():
    cfg = LlmConfig(base_url="http://localhost:8000/v1", model="qwen", api_key="sk-SUPERSECRET-123")
    text = repr(cfg)
    assert "sk-SUPERSECRET-123" not in text
    # The non-secret half is still readable in the repr.
    assert "http://localhost:8000/v1" in text
    assert "qwen" in text
