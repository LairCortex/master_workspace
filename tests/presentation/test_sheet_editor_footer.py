"""Task 7.1 (NRI-0029): the Design canvas reserves the footer's height.

Design decision Д6: the scrollable canvas content carries a bottom inset equal
to the footer row's height, so after scrolling to the very bottom the last
page's bottom row sits above the footer buttons — the footer must not cover
content at full scroll.  The footer layout itself is not rebuilt (it stays a
fixed sibling below the canvas); the canvas only reserves its height.

The pin is offscreen (no display): a real QQuickWidget with the design VM,
two pages and a tall second page, driven with synthetic wheel events.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QWheelEvent
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtWidgets import QApplication

from app.application.services.character_sheet_service import CharacterSheetService
from app.domain.enums.field_type import FieldType
from app.infrastructure.repositories.character_sheet_repository import (
    CharacterSheetRepository,
)
from app.presentation import qml as qml_shell
from app.presentation.qml.sheet_font import register_sheet_font
from app.presentation.qml.sheet_image_provider import (
    SHEET_IMAGE_PROVIDER_ID,
    SheetImageProvider,
)
from app.presentation.qml.tooltip_shim import register_tooltip_shim
from app.presentation.theme.compiler import tokens_file_path
from app.presentation.theme.qml_palette import QmlPalette
from app.presentation.theme.runtime import ThemeRuntime
from app.presentation.viewmodels.character_sheet_viewmodel import (
    CharacterSheetViewModel,
)
from tests.presentation.qml_helpers import find_item, walk_items

EDITOR_QML = Path(qml_shell.__file__).resolve().parent / "SheetEditorRoot.qml"


@pytest.fixture
def services(async_session):
    sheet_repo = CharacterSheetRepository(async_session)
    return CharacterSheetService(sheet_repo)


@pytest.fixture
async def vm(services):
    """Design VM: two pages, the second with a low field so the tape's bottom
    is far below the viewport (the scroll case)."""
    row = await services.create("Лист")
    view_model = CharacterSheetViewModel(services)
    await view_model.load(row.id)
    view_model.add_page(after_index=0)
    view_model.place(FieldType.TEXT, 40.0, 700.0, page_index=1)
    return view_model


@pytest.fixture
def palette(tmp_path):
    dst = tmp_path / "tokens.json"
    dst.write_text(tokens_file_path().read_text(encoding="utf-8"), encoding="utf-8")
    runtime = ThemeRuntime(
        prefs=__import__(
            "app.infrastructure.ui_prefs.config", fromlist=["UiPrefsManager"]
        ).UiPrefsManager(tmp_path / "ui.json"),
        tokens_path=dst,
    )
    return QmlPalette(runtime)


def _pump(ticks: int = 4) -> None:
    for _ in range(ticks):
        QApplication.processEvents()


@pytest.fixture
def editor(qtbot, vm, palette):
    register_tooltip_shim()
    register_sheet_font()
    if QQuickStyle.name() != "Basic":  # design D4 — set once, never re-set
        QQuickStyle.setStyle("Basic")
    widget = QQuickWidget()
    qtbot.addWidget(widget)
    widget.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
    widget.resize(1200, 800)
    palette.setParent(widget)
    vm.setParent(widget)
    widget.engine().addImportPath(qml_shell.QML_IMPORT_PATH)
    widget.engine().addImageProvider(
        SHEET_IMAGE_PROVIDER_ID, SheetImageProvider()
    )
    widget.rootContext().setContextProperty("islandPalette", palette)
    widget.setInitialProperties({"vm": vm})
    widget.setSource(QUrl.fromLocalFile(EDITOR_QML))
    assert widget.status() == QQuickWidget.Status.Ready, widget.errors()
    _pump(8)
    return widget


def _wheel(widget: QQuickWidget, pos: QPointF, dy: int) -> None:
    """Synthetic wheel notch at ``pos`` (canvas/scene coordinates)."""
    QApplication.sendEvent(
        widget,
        QWheelEvent(
            pos,
            widget.mapToGlobal(pos).toPoint(),
            QPoint(0, 0),
            QPoint(0, dy),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        ),
    )
    _pump(2)


def _wheel_to_bottom(widget: QQuickWidget, canvas, flick) -> None:
    """Spin the plain wheel to the content's last notch and stop there."""
    center = canvas.mapToScene(QPointF(float(canvas.property("width")) / 2,
                                        float(canvas.property("height")) / 2))
    for _ in range(120):
        max_y = float(flick.property("contentHeight")) - float(
            flick.property("height")
        )
        if float(flick.property("contentY")) >= max_y - 1.0:
            break
        _wheel(widget, center, -120)
    _pump(2)
    assert float(flick.property("contentY")) == pytest.approx(
        max_y, abs=2.0
    ), "the wheel never reached the content bottom"


def _tape_bottom_content(canvas, flick) -> float:
    """The last page's bottom in Flickable content coordinates (the tape is
    scaled by the canvas zoom; the footer reserve rides contentHeight)."""
    zoom = float(canvas.property("zoom"))
    pages = [i for i in walk_items(flick) if i.objectName().startswith("sheetPage-")]
    assert pages, "no page frames in the canvas"
    last = pages[-1]
    return (float(last.property("y")) + float(last.property("height"))) * zoom


def test_design_canvas_reserves_the_footer_height(editor):
    """After a full wheel-down the last page bottom is a footer height above
    the viewport bottom — i.e. above the footer buttons (Д6)."""
    canvas = find_item(editor, "sheetEditorCanvas")
    flick = find_item(editor, "sheetFlick")
    footer_row = find_item(editor, "footerRow")
    footer = find_item(editor, "saveButton")
    assert float(footer_row.property("height")) > 0.0

    _wheel_to_bottom(editor, canvas, flick)

    tape_bottom = _tape_bottom_content(canvas, flick)
    # at max scroll the tape bottom sits (contentHeight - tape_bottom) above
    # the viewport bottom: the footer reserve is exactly that inset
    clearance = float(flick.property("contentHeight")) - tape_bottom
    # the reserve is exactly the footer row's height (no more, no less)
    assert clearance == pytest.approx(
        float(footer_row.property("height")), abs=1.5
    )

    viewport_bottom_scene = flick.mapToScene(
        QPointF(0, float(flick.property("height")))
    ).y()
    last_page_bottom_scene = viewport_bottom_scene - clearance
    footer_top_scene = footer.mapToScene(QPointF(0, 0)).y()
    # the last page's bottom row sits above the footer buttons, with the
    # footer's own height as the clearance (plus the layout gap)
    assert footer_top_scene - last_page_bottom_scene >= (
        float(footer_row.property("height")) - 1.0
    )


def test_canvas_scroll_range_without_reserve(editor):
    """footerReserve 0 restores the plain tape-bottom range (the fill island's
    default); the design root supplies the inset through the footer row."""
    canvas = find_item(editor, "sheetEditorCanvas")
    flick = find_item(editor, "sheetFlick")
    footer_row = find_item(editor, "footerRow")

    canvas.setProperty("footerReserve", 0.0)
    _pump(4)
    tape_bottom = _tape_bottom_content(canvas, flick)
    assert float(flick.property("contentHeight")) == pytest.approx(
        tape_bottom, abs=1.0
    )

    canvas.setProperty("footerReserve", float(footer_row.property("height")))
    _pump(4)
    assert float(flick.property("contentHeight")) == pytest.approx(
        tape_bottom + float(footer_row.property("height")), abs=1.5
    )


def test_footer_stays_below_the_canvas_viewport(editor):
    """The footer is a fixed sibling below the canvas (the layout is not
    rebuilt); its top edge clears the canvas bottom edge."""
    canvas = find_item(editor, "sheetEditorCanvas")
    footer = find_item(editor, "saveButton")
    canvas_bottom = canvas.mapToScene(
        QPointF(0, float(canvas.property("height")))
    ).y()
    footer_top = footer.mapToScene(QPointF(0, 0)).y()
    assert footer_top > canvas_bottom