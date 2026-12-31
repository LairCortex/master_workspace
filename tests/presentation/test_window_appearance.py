"""Native cocoa title-bar appearance (nri-0029 task 2.1, design Д3).

theme→appearance mapping is pure and pinned on every platform; the cocoa
gate is exercised through mocks so every branch is covered offscreen, and
the listener-subscribe/unsubscribe pattern is pinned with ThemeRuntime.
"""
from __future__ import annotations

import sys
from unittest.mock import MagicMock, patch

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QApplication, QWidget

from app.infrastructure.ui_prefs.config import UiPrefsManager
from app.presentation.qml.island import IslandDialogMixin
from app.presentation.theme.compiler import tokens_file_path
from app.presentation.theme.runtime import ThemeRuntime
from app.presentation.utils.window_appearance import (
    _apply_native,
    _cocoa_available,
    _cocoa_window,
    apply_appearance,
    theme_to_appearance,
)


@pytest.fixture
def runtime(tmp_path):
    return ThemeRuntime(
        prefs=UiPrefsManager(tmp_path / "ui.json"),
        tokens_path=tokens_file_path(),
    )


@pytest.fixture
def live_widget(qapp):
    """A real QWidget torn down deterministically before the test ends.

    PySide 6.10 may free a QObject's wrapper (and with it the C++ object of
    a childless window) during a later GC pass while Qt still dispatches
    posted events — the SIGSEGV class of PR-033, reproduced here under the
    coverage tracer with a live _ShowReassert filter. deleteLater inside
    the test destroys the window (and its parented filter) while every
    reference is still alive.
    """
    widgets = []

    def factory():
        window = QWidget()
        widgets.append(window)
        return window

    yield factory
    for window in widgets:
        window.deleteLater()
    qapp.processEvents()


# ── theme_to_appearance (pure, all platforms) ──────────────────────────

def test_theme_to_appearance_light():
    assert theme_to_appearance("light") == "NSAppearanceNameAqua"


def test_theme_to_appearance_dark():
    assert theme_to_appearance("dark") == "NSAppearanceNameDarkAqua"


def test_theme_to_appearance_unknown_falls_back_to_dark():
    assert theme_to_appearance("whatever") == "NSAppearanceNameDarkAqua"


# ── _cocoa_available (gate, every branch) ──────────────────────────────

def test_cocoa_available_false_off_macos():
    with patch("sys.platform", "linux"):
        assert _cocoa_available() is False


def test_cocoa_available_false_no_appkit():
    with patch("sys.platform", "darwin"), patch.dict(
        sys.modules, {"AppKit": None, "objc": None}
    ):
        assert _cocoa_available() is False


def test_cocoa_available_false_no_qapp():
    with patch("sys.platform", "darwin"), patch.dict(
        sys.modules, {"AppKit": MagicMock(), "objc": MagicMock()}
    ), patch.object(QApplication, "instance", return_value=None):
        assert _cocoa_available() is False


def test_cocoa_available_false_not_cocoa(qapp):
    """QApplication exists but runs offscreen — not cocoa."""
    with patch("sys.platform", "darwin"), patch.dict(
        sys.modules, {"AppKit": MagicMock(), "objc": MagicMock()}
    ), patch.object(QApplication, "platformName", return_value="offscreen"):
        assert _cocoa_available() is False


def test_cocoa_available_true_all_conditions(qapp):
    mock_app = MagicMock()
    mock_app.platformName.return_value = "cocoa"
    with patch("sys.platform", "darwin"), patch.dict(
        sys.modules, {"AppKit": MagicMock(), "objc": MagicMock()}
    ), patch.object(QApplication, "instance", return_value=mock_app):
        assert _cocoa_available() is True


# ── apply_appearance (no-op branches) ──────────────────────────────────

def test_apply_appearance_none_window():
    apply_appearance(None, "light")


def test_apply_appearance_none_theme(qapp):
    window = MagicMock()
    apply_appearance(window, None)
    window.winId.assert_not_called()


def test_apply_appearance_no_op_off_macos(qapp):
    window = MagicMock()
    with patch("sys.platform", "linux"):
        apply_appearance(window, "light")
    window.winId.assert_not_called()


def test_apply_appearance_no_op_no_appkit(qapp):
    window = MagicMock()
    with patch("sys.platform", "darwin"), patch.dict(
        sys.modules, {"AppKit": None, "objc": None}
    ):
        apply_appearance(window, "light")
    window.winId.assert_not_called()


def test_apply_appearance_no_op_no_winid(live_widget):
    """Widget not yet created: winId() == 0 → _cocoa_window returns None."""
    mock_appkit = MagicMock()
    mock_objc = MagicMock()
    mock_app = MagicMock()
    mock_app.platformName.return_value = "cocoa"
    window = live_widget()
    with patch.object(window, "winId", return_value=0), patch(
        "sys.platform", "darwin"
    ), patch.dict(
        sys.modules, {"AppKit": mock_appkit, "objc": mock_objc}
    ), patch.object(QApplication, "instance", return_value=mock_app):
        apply_appearance(window, "light")
    mock_appkit.NSAppearance.appearanceNamed_.assert_not_called()


# ── apply_appearance (happy path + appearance None guard) ──────────────

def test_apply_appearance_sets_native_appearance(live_widget):
    """Full cocoa path: a SHOWN window gets NSAppearance applied at once."""
    window = live_widget()
    window.show()
    mock_appkit = MagicMock()
    mock_objc = MagicMock()
    mock_app = MagicMock()
    mock_app.platformName.return_value = "cocoa"

    with patch.object(window, "winId", return_value=424242), patch(
        "sys.platform", "darwin"
    ), patch.dict(
        sys.modules, {"AppKit": mock_appkit, "objc": mock_objc}
    ), patch.object(QApplication, "instance", return_value=mock_app):
        apply_appearance(window, "light")

    mock_objc.objc_object.assert_called_once_with(c_void_p=424242)
    mock_appkit.NSAppearance.appearanceNamed_.assert_called_once_with(
        "NSAppearanceNameAqua"
    )
    mock_objc.objc_object.return_value.window.return_value.setAppearance_.assert_called_once_with(
        mock_appkit.NSAppearance.appearanceNamed_.return_value
    )


def test_apply_appearance_dark_theme(live_widget):
    window = live_widget()
    window.show()
    mock_appkit = MagicMock()
    mock_objc = MagicMock()
    mock_app = MagicMock()
    mock_app.platformName.return_value = "cocoa"

    with patch.object(window, "winId", return_value=424242), patch(
        "sys.platform", "darwin"
    ), patch.dict(
        sys.modules, {"AppKit": mock_appkit, "objc": mock_objc}
    ), patch.object(QApplication, "instance", return_value=mock_app):
        apply_appearance(window, "dark")

    mock_appkit.NSAppearance.appearanceNamed_.assert_called_once_with(
        "NSAppearanceNameDarkAqua"
    )


def test_apply_appearance_none_appearance_is_skipped(live_widget):
    """NSAppearance.appearanceNamed_ returning None must not crash setAppearance_."""
    window = live_widget()
    mock_appkit = MagicMock()
    mock_appkit.NSAppearance.appearanceNamed_.return_value = None
    mock_objc = MagicMock()
    mock_app = MagicMock()
    mock_app.platformName.return_value = "cocoa"

    with patch.object(window, "winId", return_value=424242), patch(
        "sys.platform", "darwin"
    ), patch.dict(
        sys.modules, {"AppKit": mock_appkit, "objc": mock_objc}
    ), patch.object(QApplication, "instance", return_value=mock_app):
        apply_appearance(window, "light")

    mock_objc.objc_object.return_value.window.return_value.setAppearance_.assert_not_called()


# ── _cocoa_window (winId 0 guard) ──────────────────────────────────────

def test_cocoa_window_zero_handle(qapp):
    window = MagicMock()
    window.winId.return_value = 0
    assert _cocoa_window(window) is None


# ── QEvent.Show re-assertion (live audit 2026-12-31) ───────────────────

def _cocoa_on():
    """Patch trio: availability + NSWindow + AppKit/objc imports."""
    from app.presentation.utils import window_appearance as wa

    ns_window = MagicMock()
    return (
        patch.object(wa, "_cocoa_available", return_value=True),
        patch.object(wa, "_cocoa_window", return_value=ns_window),
        patch.dict(sys.modules, {"AppKit": MagicMock(), "objc": MagicMock()}),
        ns_window,
    )


def test_first_apply_installs_show_filter(live_widget):
    from app.presentation.utils import window_appearance as wa

    window = live_widget()
    gate, win_patch, imports, ns_window = _cocoa_on()
    with gate, win_patch, imports:
        apply_appearance(window, "light")
    reassert = wa._reasserters.get(window)
    assert isinstance(reassert, wa._ShowReassert)
    assert reassert.parent() is window


def test_show_event_reasserts_appearance(live_widget, qapp):
    """The Show re-assertion rides a zero-timer, not the Show event itself."""
    window = live_widget()
    gate, win_patch, imports, ns_window = _cocoa_on()
    with gate, win_patch, imports:
        apply_appearance(window, "light")
        ns_window.setAppearance_.reset_mock()
        QCoreApplication.sendEvent(window, QShowEvent())
        ns_window.setAppearance_.assert_not_called()
        qapp.processEvents()
        ns_window.setAppearance_.assert_called_once()


def test_apply_appearance_never_forces_a_hidden_window_native(live_widget):
    """Live audit 2026-12-31: winId() before the first show blanks the
    window's island compositing for its whole life — a hidden window may
    only get the Show filter, never a native handle."""
    from app.presentation.utils import window_appearance as wa

    window = live_widget()
    gate, win_patch, imports, ns_window = _cocoa_on()
    with gate, win_patch, imports, patch.object(window, "winId") as winid_spy:
        apply_appearance(window, "light")
    winid_spy.assert_not_called()
    ns_window.setAppearance_.assert_not_called()
    assert isinstance(wa._reasserters.get(window), wa._ShowReassert)


def test_repeated_apply_retargets_the_single_filter(live_widget):
    from app.presentation.utils import window_appearance as wa

    window = live_widget()
    gate, win_patch, imports, ns_window = _cocoa_on()
    with gate, win_patch, imports, patch.object(
        QWidget, "installEventFilter"
    ) as install_spy:
        apply_appearance(window, "light")
        apply_appearance(window, "dark")
    install_spy.assert_called_once()
    assert wa._reasserters[window].theme == "dark"


def test_filter_lets_other_events_through(live_widget):
    from PySide6.QtCore import QEvent as QtQEvent

    window = live_widget()
    gate, win_patch, imports, ns_window = _cocoa_on()
    with gate, win_patch, imports:
        apply_appearance(window, "light")
        ns_window.setAppearance_.reset_mock()
        QCoreApplication.sendEvent(window, QtQEvent(QtQEvent.UpdateRequest))
        ns_window.setAppearance_.assert_not_called()


# ── _apply_native early exits (the deferred first-apply's own guards) ───

def test_apply_native_noop_when_gate_closed():
    """A Show-timer fired after the door went dark (late interpreter
    teardown path) touches nothing — not even winId()."""
    window = MagicMock()
    with patch(
        "app.presentation.utils.window_appearance._cocoa_available",
        return_value=False,
    ):
        _apply_native(window, "light")
    window.winId.assert_not_called()


def test_apply_native_noop_without_nswindow():
    """A live handle with no NSWindow behind it (Qt mid-teardown) is a
    silent no-op, not a crash on the None."""
    window = MagicMock()
    with (
        patch(
            "app.presentation.utils.window_appearance._cocoa_available",
            return_value=True,
        ),
        patch(
            "app.presentation.utils.window_appearance._cocoa_window",
            return_value=None,
        ),
    ):
        _apply_native(window, "light")


# ── IslandDialogMixin binding (char-sheet windows, live audit 2026-12-31) ──

class _IslandHost(IslandDialogMixin, QWidget):
    pass


def _bind_host(theme):
    host = _IslandHost()
    host._theme = theme
    with patch("app.presentation.qml.island.apply_appearance") as apply_mock:
        host._bind_window_appearance()
    return host, apply_mock


def test_island_bind_applies_and_subscribes(qapp):
    theme = MagicMock()
    theme.theme = "dark"
    handle = object()
    theme.add_listener.return_value = handle
    host = _IslandHost()
    host._theme = theme
    # The patch stays open over the callback run: the mixin's listener
    # lambda resolves apply_appearance through the module at call time.
    with patch("app.presentation.qml.island.apply_appearance") as apply_mock:
        host._bind_window_appearance()
        apply_mock.assert_called_once_with(host, "dark")
        assert host._island_appearance_listener is handle
        callback = theme.add_listener.call_args[0][0]
        theme.theme = "light"
        apply_mock.reset_mock()
        callback()
        apply_mock.assert_called_once_with(host, "light")


def test_island_bind_is_idempotent(qapp):
    theme = MagicMock()
    theme.theme = "dark"
    theme.add_listener.return_value = object()
    host = _IslandHost()
    host._theme = theme
    with patch("app.presentation.qml.island.apply_appearance") as apply_mock:
        host._bind_window_appearance()
        host._bind_window_appearance()
    assert theme.add_listener.call_count == 1
    assert apply_mock.call_count == 1


def test_island_release_unsubscribes(qapp):
    theme = MagicMock()
    theme.theme = "dark"
    theme.add_listener.return_value = object()
    host, _ = _bind_host(theme)
    host._release_window_appearance()
    theme.remove_listener.assert_called_once_with(
        theme.add_listener.return_value
    )
    assert host._island_appearance_listener is None


def test_island_bind_without_theme_is_noop(qapp):
    host = _IslandHost()
    host._bind_window_appearance()
    assert host._island_appearance_listener is None


def test_island_release_without_bind_is_noop(qapp):
    _IslandHost()._release_window_appearance()


# ── listener subscribe / unsubscribe (ThemeRuntime pattern) ────────────

def test_theme_listener_subscribe_and_unsubscribe(runtime):
    """A listener added via add_listener is dropped by remove_listener (D1)."""
    calls = []

    def callback():
        calls.append(1)

    handle = runtime.add_listener(callback)
    assert callback in runtime.subscribers

    runtime._notify_listeners()
    assert calls == [1]

    runtime.remove_listener(handle)
    assert callback not in runtime.subscribers

    runtime._notify_listeners()
    assert calls == [1]  # no new call after unsubscription
