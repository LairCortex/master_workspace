"""The one ``~/.nri_manager`` application root (audit A5).

Every global configuration file lives under this directory: the LLM
connection config (``llm_config.json``), the UI preferences (``ui.json``)
and the app log. The path was previously spelled out in three modules;
this is the single source the config family builds on.

NRI-0030 Д5 adds the family's write pattern here: config files may carry
secrets, so every config write goes through :func:`atomic_write_0600`
(no torn file, 0600, no symlink following) and the directory is created
by :func:`ensure_config_dir`.
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

#: Root directory of all machine-global app configuration.
NRI_MANAGER_DIR = Path.home() / ".nri_manager"


def ensure_config_dir(directory: Path = NRI_MANAGER_DIR) -> Path:
    """Create a config directory with mode 0700 (NRI-0030 Д5).

    ``mode`` applies only at creation — an existing directory keeps its
    own permissions, the user's bits are never rewritten.
    """
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    return directory


def atomic_write_0600(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically with mode 0600 (NRI-0030 Д5).

    ``tempfile.mkstemp`` creates the temporary file already 0600 in the
    SAME directory; after the write, ``os.replace`` swaps it in — an
    interrupted write never leaves a torn config behind, and a symlink
    sitting at ``path`` is replaced, not followed and written through.
    """
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
