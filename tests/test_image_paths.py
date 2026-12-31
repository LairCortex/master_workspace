"""Tests for the image path resolver — TDD."""
from __future__ import annotations

from pathlib import Path

from app.infrastructure.images.paths import original_path, preview_path

# nri-0030 Д2: a content address must be a full 64-char lowercase sha256
# digest — the old short literals are now refused by the validator.
HASH = "abcdef1234567890" * 4  # 64 hex chars, starts with "ab"
OTHER_HASH = "a" * 64
YET_ANOTHER_HASH = "b" * 64


class TestOriginalPath:
    def test_two_letter_subdirectory(self):
        p = original_path(Path("/game/images"), HASH, "png")
        assert p.parent == Path("/game/images/ab")

    def test_filename_is_hash_and_extension(self):
        p = original_path(Path("/game/images"), HASH, "png")
        assert p.name == f"{HASH}.png"

    def test_extension_reflects_real_format(self):
        p = original_path(Path("/game/images"), HASH, "jpeg")
        assert p.suffix == ".jpeg"

    def test_deterministic(self):
        p1 = original_path(Path("/game/images"), HASH, "png")
        p2 = original_path(Path("/game/images"), HASH, "png")
        assert p1 == p2


class TestPreviewPath:
    def test_two_letter_subdirectory(self):
        p = preview_path(Path("/game/images"), HASH)
        assert p.parent == Path("/game/images/ab")

    def test_filename_pattern(self):
        p = preview_path(Path("/game/images"), HASH)
        assert p.name == f"{HASH}.preview.webp"

    def test_deterministic(self):
        p1 = preview_path(Path("/game/images"), HASH)
        p2 = preview_path(Path("/game/images"), HASH)
        assert p1 == p2

    def test_different_hash_different_path(self):
        p1 = preview_path(Path("/game/images"), OTHER_HASH)
        p2 = preview_path(Path("/game/images"), YET_ANOTHER_HASH)
        assert p1 != p2
