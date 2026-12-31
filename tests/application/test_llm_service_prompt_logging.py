"""NRI-0030 M1/Д4: prompt logging is debug-only — the INFO journal never
carries the world prompt or the full field text."""
from __future__ import annotations

import logging

import pytest

from app.application.services.llm_service import LlmService
from app.infrastructure.llm.base_provider import BaseLlmProvider

SERVICE_LOGGER = "llm.service"  # the hard-coded logger name in llm_service.py
WORLD = "Мир-тайна: подземный город под вулканом"
FIELD_TEXT = "Полный текст поля: " + ("абзац с секретом. " * 20)


class _SilentProvider(BaseLlmProvider):
    def is_ready(self) -> bool:
        return True

    async def load_model(self) -> None:
        pass

    async def unload_model(self) -> None:
        pass

    async def generate(self, system_prompt, user_prompt, max_tokens=None,
                       on_phase=None, with_thinking=False) -> str:
        return "ok"


@pytest.fixture
def service():
    return LlmService(_SilentProvider())


async def _generate(service) -> None:
    await service.generate_for_field(
        field_id="character.backstory",
        entity_type="character",
        world_prompt=WORLD,
        field_prompt="",
        field_label="Предыстория",
        current_text=FIELD_TEXT,
    )


async def test_prompts_absent_from_info_records(service, caplog):
    caplog.set_level(logging.INFO, logger=SERVICE_LOGGER)
    await _generate(service)
    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert WORLD not in joined
    assert FIELD_TEXT not in joined


async def test_prompts_present_in_debug_records(service, caplog):
    caplog.set_level(logging.DEBUG, logger=SERVICE_LOGGER)
    await _generate(service)
    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert WORLD in joined
    assert FIELD_TEXT in joined
