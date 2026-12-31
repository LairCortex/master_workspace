"""nri-0030 Д2: stored image addresses are validated before any path is built.

A crafted game.db may carry an ``images`` row whose sha256/ext is a traversal
payload. ``original_path``/``preview_path`` refuse such a content address, and
``startup_gc`` treats the row exactly like a missing original (row dropped,
references nulled) — no file operation is ever attempted for it.
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
from sqlalchemy.ext.asyncio import AsyncSession

from app.infrastructure.db.models import (
    DescriptionModel,
    ImageModel,
    OrganizationModel,
)
from app.infrastructure.images.paths import original_path, preview_path
from app.infrastructure.images.store import ImageStore

VALID_SHA = "ab" * 32


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture
def image_dir(tmp_path):
    return tmp_path / "images"


def _png_bytes(w: int = 40, h: int = 30) -> bytes:
    img = QImage(w, h, QImage.Format.Format_RGB32)
    img.fill(Qt.GlobalColor.red)
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(data.data())


async def _make_org(session: AsyncSession, image_id: int | None = None) -> OrganizationModel:
    desc = DescriptionModel(characteristics="o", backstory="o")
    session.add(desc)
    await session.flush()
    org = OrganizationModel(
        name="Guild", description_id=desc.id, image_id=image_id,
        start_date=date(1000, 1, 1),
    )
    session.add(org)
    await session.flush()
    return org


# --- path-level validation (the single door) ---------------------------------


def test_original_path_rejects_traversal_sha():
    with pytest.raises(ValueError):
        original_path(Path("images"), "../../escape", "png")


def test_original_path_rejects_non_hex_sha():
    with pytest.raises(ValueError):
        original_path(Path("images"), "z" * 64, "png")


def test_original_path_rejects_invalid_ext():
    with pytest.raises(ValueError):
        original_path(Path("images"), VALID_SHA, "../evil")
    with pytest.raises(ValueError):
        original_path(Path("images"), VALID_SHA, "PNG")


def test_preview_path_rejects_traversal_sha():
    with pytest.raises(ValueError):
        preview_path(Path("images"), "..%2f..%2fescape")


def test_valid_address_still_resolves():
    p = original_path(Path("img"), VALID_SHA, "png")
    assert p == Path("img") / "ab" / f"{VALID_SHA}.png"
    assert preview_path(Path("img"), VALID_SHA).name.endswith(".preview.webp")


# --- startup_gc: broken record drops without touching the filesystem ---------


@pytest.mark.asyncio
async def test_startup_gc_drops_broken_records_without_file_ops(
    qapp, async_session: AsyncSession, image_dir, tmp_path
):
    store = ImageStore(async_session, image_dir)
    good_id = await store.store(_png_bytes())
    org_good = await _make_org(async_session, good_id)

    bad_sha = ImageModel(sha256="../../escape", ext="png", width=1, height=1, size_bytes=1)
    bad_ext = ImageModel(sha256=VALID_SHA, ext="PNG", width=1, height=1, size_bytes=1)
    async_session.add_all([bad_sha, bad_ext])
    await async_session.flush()
    org_bad = await _make_org(async_session, bad_sha.id)
    await async_session.commit()

    # Control file outside the images tree: the traversal payload must never
    # reach it — neither delete it nor overwrite it.
    control = tmp_path / "escape.png"
    control.write_bytes(b"keep me")
    files_before = {
        p.relative_to(tmp_path) for p in tmp_path.rglob("*") if p.is_file()
    }

    await store.startup_gc()
    await async_session.commit()

    assert await async_session.get(ImageModel, bad_sha.id) is None
    assert await async_session.get(ImageModel, bad_ext.id) is None
    await async_session.refresh(org_bad)
    assert org_bad.image_id is None

    # The valid record and its files are untouched.
    assert await async_session.get(ImageModel, good_id) is not None
    await async_session.refresh(org_good)
    assert org_good.image_id == good_id
    good_row = await async_session.get(ImageModel, good_id)
    assert original_path(image_dir, good_row.sha256, good_row.ext).exists()
    assert preview_path(image_dir, good_row.sha256).exists()

    assert control.read_bytes() == b"keep me"
    files_after = {
        p.relative_to(tmp_path) for p in tmp_path.rglob("*") if p.is_file()
    }
    assert files_after == files_before
