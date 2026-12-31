"""Path resolution for file-based image storage.

Every path is derived deterministically from a game's ``images/`` directory
and a content hash (sha256) — no path is ever persisted in the database
(design D2). Files are laid out as::

    images/<hash[:2]>/<hash>.<ext>            original
    images/<hash[:2]>/<hash>.preview.webp     preview

The 2-character subdirectory avoids thousands of files in one flat directory.
"""
from __future__ import annotations

import re
from pathlib import Path

PREVIEW_SUFFIX = ".preview.webp"

# nri-0030 Д2: a content address is exactly a lowercase sha256 hex digest and
# an extension is exactly the short lowercase format tag ``_decode`` produces
# (png/jpeg/webp/…). Anything else (traversal payloads included) is refused
# here, at the single place that turns a stored ``images`` row into a path —
# a check a future call site cannot forget.
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
_EXT_RE = re.compile(r"[a-z0-9]{1,8}")


def _validate_sha(sha256: str) -> None:
    if not isinstance(sha256, str) or not _SHA256_RE.fullmatch(sha256):
        raise ValueError(f"Недопустимый sha256 изображения: {sha256!r}")


def _validate_ext(ext: str) -> None:
    if not isinstance(ext, str) or not _EXT_RE.fullmatch(ext):
        raise ValueError(f"Недопустимое расширение изображения: {ext!r}")


def hash_subdir(image_dir: Path, sha256: str) -> Path:
    """Return the 2-character subdirectory for a given hash."""
    return image_dir / sha256[:2]


def original_path(image_dir: Path, sha256: str, ext: str) -> Path:
    """Deterministic path for the original image file.

    Raises ``ValueError`` if ``sha256``/``ext`` are not a valid content
    address (nri-0030 Д2) — callers treat that as a broken record.
    """
    _validate_sha(sha256)
    _validate_ext(ext)
    return hash_subdir(image_dir, sha256) / f"{sha256}.{ext}"


def preview_path(image_dir: Path, sha256: str) -> Path:
    """Deterministic path for the preview (512px WebP) file.

    Raises ``ValueError`` for an invalid ``sha256`` (nri-0030 Д2).
    """
    _validate_sha(sha256)
    return hash_subdir(image_dir, sha256) / f"{sha256}{PREVIEW_SUFFIX}"
