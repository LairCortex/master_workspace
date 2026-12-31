"""NRI-0030 Д5: atomic 0600 config writes and the 0700 config directory."""
from __future__ import annotations

import os

import pytest

from app.domain.theme import DEFAULT_THEME
from app.infrastructure.llm.config import LlmConfig, LlmConfigManager
from app.infrastructure.paths import atomic_write_0600, ensure_config_dir
from app.infrastructure.ui_prefs.config import UiPrefs, UiPrefsManager


def test_llm_config_saved_0600_and_reads_back(tmp_path):
    cfg_file = tmp_path / ".nri_manager" / "llm_config.json"
    manager = LlmConfigManager(cfg_file)
    saved = LlmConfig(base_url="https://x/v1", model="m", api_key="sk-1")
    manager.save(saved)
    assert cfg_file.stat().st_mode & 0o777 == 0o600
    assert manager.load() == saved


def test_ui_prefs_saved_0600_and_reads_back(tmp_path):
    ui_file = tmp_path / ".nri_manager" / "ui.json"
    manager = UiPrefsManager(ui_file)
    manager.save(UiPrefs(theme="light", windows={"main": [1, 2, 1280, 800]}))
    assert ui_file.stat().st_mode & 0o777 == 0o600
    loaded = manager.load()
    assert loaded.theme == "light"
    assert loaded.windows == {"main": [1, 2, 1280, 800]}
    assert UiPrefs(theme=DEFAULT_THEME).theme == "dark"


def test_symlink_at_config_path_is_replaced_not_followed(tmp_path):
    real = tmp_path / "elsewhere.json"
    real.write_text("REAL", encoding="utf-8")
    link = tmp_path / "llm_config.json"
    link.symlink_to(real)
    manager = LlmConfigManager(link)
    manager.save(LlmConfig(base_url="https://x/v1", model="m"))
    # The link itself was replaced by a real file; the target kept its content.
    assert not link.is_symlink()
    assert real.read_text(encoding="utf-8") == "REAL"
    assert manager.load().model == "m"


def test_ensure_config_dir_new_dir_is_0700(tmp_path):
    directory = tmp_path / "cfg"
    ensure_config_dir(directory)
    assert directory.stat().st_mode & 0o777 == 0o700


def test_ensure_config_dir_keeps_existing_mode(tmp_path):
    directory = tmp_path / "cfg"
    directory.mkdir()
    os.chmod(directory, 0o755)
    ensure_config_dir(directory)
    assert directory.stat().st_mode & 0o777 == 0o755


def test_atomic_write_failure_leaves_no_temp_and_no_target(tmp_path):
    target = tmp_path / "x.json"
    with pytest.raises(UnicodeEncodeError):
        atomic_write_0600(target, "\ud800")  # lone surrogate cannot encode
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []
