"""nri-0030 1.1: game directory name sanitizer (validate_game_dir_name, Д1).

Crafted .nri archives (``../../evil`` and absolute ``meta.json`` names) and
path-shaped create/delete arguments are refused with a reason, nothing lands
in or outside ``games/``, the temp import directory leaves no trace; the
normal create/import/delete flows are unchanged.
"""
from __future__ import annotations

import json
import zipfile

import pytest

from app.infrastructure.db import game_manager
from app.infrastructure.db.game_manager import (
    create_game,
    delete_game,
    import_game,
    validate_game_dir_name,
)


@pytest.fixture
def games_dir(tmp_path, monkeypatch):
    d = tmp_path / "games"
    d.mkdir()
    monkeypatch.setattr(game_manager, "_resolve_games_dir", lambda: d)
    return d


def _write_nri(path, game_name):
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("game.db", b"")
        zf.writestr("meta.json", json.dumps({"game_name": game_name}))


@pytest.mark.parametrize(
    "bad",
    ["", ".", "..", "../evil", "../../evil", "a/b", "/abs/path", "..\\evil", "a\\b", 42],
)
def test_validate_rejects(bad):
    with pytest.raises(ValueError, match="Недопустимое имя игры"):
        validate_game_dir_name(bad)


@pytest.mark.parametrize("ok", ["game", "Моя игра", "a.b", "a-b_c", "...", "a b"])
def test_validate_accepts(ok):
    assert validate_game_dir_name(ok) == ok


def test_import_traversal_name_rejected(games_dir, tmp_path):
    archive = tmp_path / "evil.nri"
    _write_nri(archive, "../../evil")
    with pytest.raises(ValueError, match="Недопустимое имя игры"):
        import_game(archive)
    assert [p.name for p in games_dir.iterdir()] == []
    assert not (tmp_path / "evil").exists()
    assert not (tmp_path.parent / "evil").exists()


def test_import_absolute_name_rejected(games_dir, tmp_path):
    archive = tmp_path / "evil.nri"
    _write_nri(archive, "/tmp/evil-game")
    with pytest.raises(ValueError, match="Недопустимое имя игры"):
        import_game(archive)
    assert [p.name for p in games_dir.iterdir()] == []
    assert not (tmp_path / "tmp" / "evil-game").exists()


def test_import_symlink_slot_rejected_and_tmp_cleaned(games_dir, tmp_path):
    # A dangling symlink occupies the slot's name without existing(): the
    # resolve-guard must refuse the rename and the temp dir must be removed.
    outside = tmp_path / "outside-evil"
    (games_dir / "evil").symlink_to(outside)
    archive = tmp_path / "evil.nri"
    _write_nri(archive, "evil")
    with pytest.raises(ValueError, match="вне games"):
        import_game(archive)
    assert not outside.exists()
    # only the symlink itself remains — no .import-* temp dir survived
    assert sorted(p.name for p in games_dir.iterdir()) == ["evil"]


def test_create_game_rejects_traversal_name(games_dir, tmp_path):
    with pytest.raises(ValueError, match="Недопустимое имя игры"):
        create_game("../escape")
    assert [p.name for p in games_dir.iterdir()] == []
    assert not (tmp_path / "escape").exists()


def test_create_and_delete_normal_flow_unchanged(games_dir):
    db = create_game("normal game")
    assert db.name == "game.db"
    assert db.exists()
    delete_game(str(db))
    assert not db.parent.exists()


def test_delete_refuses_game_dir_outside_games(games_dir, tmp_path):
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (outside_dir / "game.db").touch()
    with pytest.raises(ValueError, match="вне games"):
        delete_game(str(outside_dir / "game.db"))
    assert (outside_dir / "game.db").exists()
