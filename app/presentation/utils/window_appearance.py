"""Native cocoa title-bar appearance — the single door to ``NSAppearance``.

The macOS title bar follows the chosen theme: ``NSAppearanceNameAqua`` for
light, ``NSAppearanceNameDarkAqua`` for dark. Windows/Linux are a no-op —
the OS palette stays untouched there.

The module is pure on the mapping side (``theme_to_appearance`` needs no
Qt/AppKit at all, so CI can pin it on any platform) and cocoa-gated on the
application side (``apply_appearance`` returns without touching anything
unless ``sys.platform == "darwin"``, AppKit is importable and the running
Qt platform really is cocoa). A widget that hasn't been created yet
(``winId() == 0``) is also a no-op.

Window creation sites call this at construction and subscribe a
``ThemeRuntime`` listener so an open window's title bar re-colors on every
theme switch; the listener handle is released explicitly on teardown
(design D3 of nri-0029).

Qt re-syncs the NSWindow appearance itself whenever it shows the window
(live audit 2026-12-31), so the door also self-heals: the first call for a
window installs an event filter that re-asserts the theme shortly after every
``QEvent.Show`` — a window is never forced to a native handle before its
first show, which blanks the island compositing for its whole life.
"""
from __future__ import annotations

import sys
import weakref
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication

__all__ = ["apply_appearance", "theme_to_appearance"]

#: Cocoa appearance names — public AppKit strings, stable across macOS releases.
_APPEARANCE_LIGHT = "NSAppearanceNameAqua"
_APPEARANCE_DARK = "NSAppearanceNameDarkAqua"


def theme_to_appearance(theme: str) -> str:
    """Map a theme name to its cocoa appearance name.

    Pure: no Qt, no AppKit, no platform check — testable everywhere.
    """
    if theme == "light":
        return _APPEARANCE_LIGHT
    return _APPEARANCE_DARK


def _cocoa_available() -> bool:
    """True only when we can actually talk to AppKit on a live cocoa window."""
    if sys.platform != "darwin":
        return False
    try:
        from AppKit import NSAppearance  # noqa: F401 — availability probe only
        from objc import objc_object  # noqa: F401 — availability probe only
    except ImportError:
        return False
    app = QApplication.instance()
    if app is None:
        return False
    return app.platformName() == "cocoa"


def _cocoa_window(window) -> Optional[object]:
    """Return the NSWindow behind a QWidget, or None when it can't be had."""
    handle = window.winId()
    if not handle:
        return None
    from objc import objc_object

    ns_view = objc_object(c_void_p=int(handle))
    return ns_view.window()


class _ShowReassert(QObject):
    """Re-assert the theme's appearance whenever Qt shows the window.

    The re-assertion rides a zero-timer, never the Show event itself: the
    live audit 2026-12-31 caught the main window's islands compositing blank
    for the whole session when the native handle was touched at construction
    (``winId()`` before ``show()`` reorders Qt's cocoa native-view attach and
    the island FBOs never present). A window seen before its first show gets
    its first application from here instead — after the window is on screen
    and Qt has synced its own appearance for this show.
    """

    def __init__(self, theme: str) -> None:
        super().__init__()
        self.theme = theme

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Show:
            window = obj
            theme = self.theme
            QTimer.singleShot(0, window, lambda: _apply_native(window, theme))
        return False


#: One re-assertion filter per window, alive as long as the window is.
_reasserters: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()


def _apply_native(window, theme: str) -> None:
    """Push the theme's appearance onto the window's live NSWindow.

    Touches ``winId()`` — only legal once the window has been shown (see
    ``_ShowReassert`` for the blank-compositing measurement).
    """
    if not _cocoa_available():
        return
    ns_window = _cocoa_window(window)
    if ns_window is None:
        return
    from AppKit import NSAppearance

    appearance = NSAppearance.appearanceNamed_(theme_to_appearance(theme))
    if appearance is not None:
        ns_window.setAppearance_(appearance)


def apply_appearance(window, theme: Optional[str]) -> None:
    """Set ``window``'s native title bar to match ``theme``.

    No-op when ``window`` or ``theme`` is None, or when the platform can't
    serve cocoa appearances (non-macOS, no AppKit, offscreen/non-cocoa Qt).
    Windows and Linux keep the OS palette.

    A window not yet shown is never forced native here (an early
    ``winId()`` blanks the island compositing for the window's whole life —
    live audit 2026-12-31): the ``QEvent.Show`` re-assertion filter installed
    on the first call applies the appearance as soon as the window is up and
    re-applies it on every later show. Later calls with a new theme
    retarget the filter and, for a window already on screen, re-apply at
    once.
    """
    if window is None or theme is None:
        return
    if not _cocoa_available():
        return
    reassert = _reasserters.get(window)
    if reassert is None:
        reassert = _ShowReassert(theme)
        # Qt owns the filter from here: parenting it to the window makes the
        # C++ destructor remove and destroy the filter together — without a
        # parent the filter can be collected (PySide wrapper GC) while the
        # native object still dispatches events to it (SIGSEGV class of
        # PR-033, hit by the coverage tracer in the 2026-12-31 gate run).
        reassert.setParent(window)
        window.installEventFilter(reassert)
        _reasserters[window] = reassert
    else:
        reassert.theme = theme
    if window.isVisible():
        _apply_native(window, theme)
