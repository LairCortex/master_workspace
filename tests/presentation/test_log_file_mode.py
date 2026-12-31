"""NRI-0030 M2/Д4: the app journal file is created with 0600 rights."""
from __future__ import annotations

from unittest.mock import MagicMock

from app.presentation.views.main_window import MainWindow


def test_log_toggle_creates_journal_with_0600(qtbot, monkeypatch, tmp_path):
    # Same isolation pattern as the log-toggle tests in test_views.py:
    # NRI_MANAGER_DIR is redirected into tmp_path, the toggle must create it.
    from app.presentation.views import main_window as mw

    home = tmp_path / ".nri_manager"
    monkeypatch.setattr(mw, "NRI_MANAGER_DIR", home)
    w = MainWindow(
        timeline_vm=MagicMock(), detail_vm=MagicMock(), search_vm=MagicMock(),
    )
    qtbot.addWidget(w)
    try:
        w.log_action.setChecked(True)
        assert (home / "nri_manager.log").stat().st_mode & 0o777 == 0o600
    finally:
        # Disable again so the test does not pollute the root logger.
        w.log_action.setChecked(False)


def test_shutdown_detaches_the_journal_handler(qtbot, monkeypatch, tmp_path):
    """NRI-0030 Д9 (M6.3): after shutdown() the root logger keeps exactly the
    handler set it had before the journal was switched on."""
    import logging

    from app.presentation.views import main_window as mw

    home = tmp_path / ".nri_manager"
    monkeypatch.setattr(mw, "NRI_MANAGER_DIR", home)
    root = logging.getLogger()
    before = len(root.handlers)
    w = MainWindow(
        timeline_vm=MagicMock(), detail_vm=MagicMock(), search_vm=MagicMock(),
    )
    qtbot.addWidget(w)
    w.log_action.setChecked(True)
    assert len(root.handlers) == before + 1
    w.shutdown()
    assert len(root.handlers) == before
    assert w._file_handler is None
