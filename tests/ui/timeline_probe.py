"""QML-addressing probe for the timeline island (Q2.5a task 6.3).

The widgets list (``rows_view``) died with the Q2.5a port and the ladder
machinery (run/sticky/gap/jump/hide-empty, rungs, drag/wheel gestures) left
with the flat-list rewrite (simplify-event-timeline-flat-list): every e2e
address into the scale goes through the island — events/rows/selection read
from the ViewModel (the single mutation point), flat-list geometry from the
``eventList`` ListView's visual tree (``walk_items`` — the same offscreen
machinery the launcher island tests and ``qml_helpers`` established) — and
interactions are real synthetic input on the ``QQuickWidget`` at the target
item's scene position. Names mirror the retired view addresses one-for-one
(``rows``, ``events``, ``index_for_event``, ``scroll_to_event``,
``selected_id``) so the ported e2e bodies keep their reading.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.presentation.qml_helpers import find_item, walk_items


class Tape:
    """Read-only tape view under the retired ``rows_view`` namespace, live
    over the ViewModel (``.events``/``.rows``/``.index_for_event``/
    ``.selected_id``) so ported e2e bodies keep their shape."""

    def __init__(self, window):
        self._window = window

    @property
    def events(self) -> list:
        return events(self._window)

    @property
    def rows(self) -> list:
        return rows(self._window)

    @property
    def selected_id(self):
        return selected_id(self._window)

    @property
    def window(self):
        """The «Выбор даты» knob the VM carries ((None, None) = «Все дни»),
        the retired ``rows_view.window`` reading (the knob was a tuple there,
        the VM spells «Все дни» as ``None``).
        """
        knob = vm(self._window).window
        if knob is None:
            return (None, None)
        return tuple(knob)

    def index_for_event(self, event_id):
        return index_for_event(self._window, event_id)

    def scroll_to_event(self, event_id) -> None:
        scroll_to_event(self._window, event_id)


def visual_items(window):
    """Every visual descendant of the island root."""
    return list(walk_items(root(window)))


def tape(window) -> Tape:
    return Tape(window)


def panel(window):
    return window.timeline_widget


def row_text(row) -> str:
    """The ladder row's full painted caption: date part, a « · », the name."""
    return f"{row.date_part} · {row.name}" if row.date_part else row.name


def root(window):
    """The island root item (the facade's root-contract surface)."""
    return window.timeline_widget._root


def quick(window):
    return window.timeline_widget.quick


def item(window, object_name: str):
    """The unique island item with this ``objectName`` contract."""
    return find_item(quick(window), object_name)


def event_list(window):
    return item(window, "eventList")


def vm(window):
    return window.timeline_widget._vm


def events(window) -> list:
    """The windowed tape sample (the old ``rows_view.events``)."""
    return list(vm(window).events)


def rows(window) -> list:
    return list(vm(window).rows)


def index_for_event(window, event_id):
    return vm(window).index_for_event(event_id)


def selected_id(window):
    """The island's selection (``None`` = unselected, the old selected_id)."""
    value = root(window).property("selectedId")
    if value is None or int(value) < 0:
        return None
    return int(value)


def set_selected(window, event_id) -> None:
    panel(window).set_selected(event_id)


def scroll_to_event(window, event_id) -> None:
    panel(window).scroll_to_event(event_id)


def content_y(window) -> float:
    return float(event_list(window).property("contentY"))


def set_content_y(window, value: float) -> None:
    event_list(window).setProperty("contentY", value)
    pump()


def row_delegate(window, idx: int):
    """The materialized delegate answering for row ``idx`` (``None`` = the
    recycling window does not carry it — reveal the row first).

    The list now knows two row kinds (NRI-0023 tree): event rows and the
    window-only parent stubs; a click/geometry address names the row the
    model delivers at ``idx``, whatever kind it paints.
    """
    for it in walk_items(root(window)):
        if it.objectName() in ("eventRow", "stubRow") and it.property("index") == idx:
            return it
    return None


def settled_row_delegate(window, idx: int, timeout_s: float = 3.0):
    """The delegate answering for row ``idx``, waited out to a CONSISTENT
    state (NRI-0023 insert-delivery).

    An expansion/shift reaches the view as ``rowsInserted``/``rowsRemoved``
    (design Д6) and the delegates re-anchor through the view's polish + the
    штатный ``displaced`` animation — briefly, a live delegate can still
    quote the PRE-shift attached ``index`` while it slides to its new row.
    A synthetic click must not race that window. Wait until the delegate at
    ``idx`` also paints the model's row ``idx`` (identity agreement) AND has
    stopped moving (two samples across a 30 ms gap on the same y — every
    declared transition is 150 ms, a still row is a settled row). On timeout
    the last lookup is returned for the callers' assertion to report."""
    entry = vm(window).row_model.get(idx)
    expected = entry.get("eventId") if entry else None
    deadline = time.perf_counter() + timeout_s
    delegate = None
    while time.perf_counter() < deadline:
        delegate = row_delegate(window, idx)
        if delegate is not None and expected is not None \
                and delegate.property("eventId") == expected:
            y0 = delegate.mapToScene(QPointF(0, 0)).y()
            QTest.qWait(30)
            QApplication.processEvents()
            if delegate.mapToScene(QPointF(0, 0)).y() == y0:
                return delegate
        pump(4)
    return delegate


def reveal(window, idx: int):
    """Ask the island to show row ``idx`` (the facade's scroll request) and
    return its laid-out delegate."""
    root(window).scrollToIndex.emit(idx)
    pump(8)
    delegate = settled_row_delegate(window, idx)
    assert delegate is not None, f"row {idx} did not materialize"
    return delegate


def scene_point(window, it, x: float | None = None, y_ratio: float = 0.5) -> QPoint:
    """Scene (= ``QQuickWidget`` viewport) point over an item."""
    px = it.mapToScene(QPointF(
        it.width() / 2 if x is None else x,
        it.height() * y_ratio,
    ))
    return QPoint(int(px.x()), int(px.y()))


def row_center(window, idx: int) -> QPoint:
    """Scene point on row ``idx`` in the text zone: right of the type mark, on
    the row proper — the MouseArea spans the whole row, the inset just mirrors
    where a user aims. The settled lookup keeps the point honest while an
    insert-delivery is still animating the row shift.
    """
    delegate = settled_row_delegate(window, idx)
    assert delegate is not None, f"row {idx} is not laid out"
    x = min(60, max(delegate.width() - 2, 2))
    return scene_point(window, delegate, x=x)


def chip_caption(window) -> str:
    return root(window).property("windowText")


def tooltip_of(window, object_name: str):
    """The item's declared ``Nri.tooltip`` text (the library shim scope).

    The attached :class:`NriAttached` is parented to the host item, so the
    plain QObject child walk reads the declaration Python needs not see.
    """
    from app.presentation.qml.tooltip_shim import NriAttached

    attached = item(window, object_name).findChildren(NriAttached)
    return attached[0].property("tooltip") if attached else None


def tooltip_of_item(it):
    """The ``Nri.tooltip`` text declared on an arbitrary item (row delegates
    share the non-unique ``eventRow`` name, so ``tooltip_of`` cannot address
    them; the attached :class:`NriAttached` still rides as the host's child)."""
    from app.presentation.qml.tooltip_shim import NriAttached

    attached = it.findChildren(NriAttached)
    return attached[0].property("tooltip") if attached else None


def move_over(window, pos: QPoint) -> None:
    """A synthetic hover move at a scene point (the HoverHandler input)."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent

    target = quick(window)
    QApplication.sendEvent(target, QMouseEvent(
        QEvent.Type.MouseMove, QPointF(pos), target.mapToGlobal(pos),
        Qt.MouseButton.NoButton,
        QApplication.instance().mouseButtons(),
        Qt.KeyboardModifier.NoModifier,
    ))
    pump(2)


def _send_mouse(window, kind, pos: QPoint, button, buttons) -> None:
    """One explicit-button mouse event to the island. QTest's helpers consult
    the process-global button state, which
    long e2e runs can leave stale (a leaked down bit makes a right click read
    as left); spelling every event's ``buttons`` out pins the gesture.
    """
    target = quick(window)
    QApplication.sendEvent(target, QMouseEvent(
        kind, QPointF(pos), target.mapToGlobal(pos),
        button, buttons, Qt.KeyboardModifier.NoModifier,
    ))


def click(window, pos: QPoint, *, button=Qt.MouseButton.LeftButton,
          double: bool = False) -> None:
    """A synthetic (double)click at a scene position of the island — the
    press/release(/dbl) sequence Quick sees on real hardware.
    """
    if double:
        _send_mouse(window, QEvent.Type.MouseButtonPress, pos, button, button)
        pump(1)
        _send_mouse(window, QEvent.Type.MouseButtonRelease, pos, button,
                    Qt.MouseButton.NoButton)
        pump(1)
        _send_mouse(window, QEvent.Type.MouseButtonDblClick, pos, button, button)
    else:
        _send_mouse(window, QEvent.Type.MouseButtonPress, pos, button, button)
        pump(1)
    _send_mouse(window, QEvent.Type.MouseButtonRelease, pos, button,
                Qt.MouseButton.NoButton)
    pump(1)


def click_object(window, object_name: str, *, button=Qt.MouseButton.LeftButton) -> None:
    pump(3)
    click(window, scene_point(window, item(window, object_name)), button=button)


def pump(ticks: int = 2) -> None:
    """Turn the Qt loop enough for QML polish/animation ticks."""
    for _ in range(ticks):
        QApplication.processEvents()
        QTest.qWait(2)
