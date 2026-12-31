"""Character-sheet editor window: DESIGN content as a QML island carrying its
«Правка» commands as a visible action row.

Q3b (change port-character-sheet-canvas-qml-q3b, task 3.3, designs D1/D6/D9):
the frame and Esc stay native (``QDialog``); the whole content (action row,
palette, page rail, canvas, property panel, bottom row) is a ``QQuickWidget``
island loading ``app/presentation/qml/SheetEditorRoot.qml``.
The widgets content (palette.py / page_rail.py / properties_panel.py /
canvas.py) is gone — no flag, no second copy (precedent Q1/Q2.5a/Q3a). The
external contract is unchanged: ``saved``, ``view_model``, ``load``,
``set_name``, ``save``, ``export_pdf``, ``force_close``, the dirty
``closeEvent`` — ``app/main.py`` imports this module verbatim.

NRI-0017 (task 3.1, finding B2, design F2): the native menu is gone too. A
``QMenuBar`` on a ``QDialog`` reaches neither the macOS menu bar nor the
accessibility tree, so the five «Правка» commands are a permanent row of named
buttons inside the island. The hotkeys survived untouched — the same ``QAction``
objects, now parented to and registered ON the dialog (``addAction`` keeps the
window-scoped shortcuts alive) — wired to exactly the VM entrances the new
island signals are wired to: one command layer, one handler per command.

Division of labour (D1):

* the island talks to the design ViewModel through its declared ``vm``
  property only (setInitialProperties — the shared engine's root context is
  global, the Q3a lesson); geometry, snapping, undo land on the VM's sync
  entrances exactly as the widgets did;
* every session/popup flow stays on this facade: save under ``run_locked``
  with ``QMessageBox`` error surfaces, the PDF picker (``QFileDialog``), the
  image ingest (ImageStore), the delete-page confirm (``QMessageBox``), the
  paste position (the island's canvas answers its ``visibleCenter`` through
  the ``pasteRequested`` bridge);
* Enter clicks the island's ``defaultButton`` marker («Сохранить») — but only
  when the island did not consume Enter itself (inline field editing owns the
  key while focused; keys the Quick scene does not accept propagate here).
"""
from __future__ import annotations

import asyncio
import logging
import warnings
from pathlib import Path
from typing import Any, Awaitable, Callable, Coroutine

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QKeyEvent, QKeySequence
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from app.application.services.character_sheet_service import (
    CharacterSheetError,
    CharacterSheetService,
)
from app.domain.character_sheet_pdf import write_sheet_pdf
from app.domain.entities.character_sheet import SheetTemplate
from app.domain.enums.field_type import FieldType
from app.infrastructure.db.uow import GameSessionUoW
from app.infrastructure.images.store import ImageStore
from app.presentation.dialog_utils import IMAGE_FILE_FILTER
from app.presentation.qml import setup_qml_shell
from app.presentation.qml.island import IslandDialogMixin, QML_IMPORT_PATH
from app.presentation.qml.sheet_image_provider import bind_sheet_image_store
from app.presentation.qml.tooltip_shim import install_island_tooltips
from app.presentation.theme import get_default_theme
from app.presentation.viewmodels.character_sheet_viewmodel import (
    CharacterSheetViewModel,
)

log = logging.getLogger(__name__)

ROOT_QML = str(Path(QML_IMPORT_PATH) / "SheetEditorRoot.qml")

# extension whitelist is the domain's (audit A5); the shared filter text
_IMAGE_FILTER = IMAGE_FILE_FILTER


def _safe_disconnect(sig) -> None:
    try:
        sig.disconnect()
    except (TypeError, RuntimeError):
        pass


async def _run_now(coro: Coroutine) -> Any:
    """Default ``run_locked``: no session lock (unit tests, no shared session)."""
    return await coro


class CharacterSheetEditorDialog(IslandDialogMixin, QDialog):
    """Editor of one sheet template. Load the sheet before showing it.

    ``run_locked`` wraps the session-touching part of ``save()`` and the
    image ingest in the application's session lock (the one shared game
    session is not safe for concurrent tasks). Unit tests pass nothing and the
    coroutines run bare.
    """

    saved = Signal()

    def __init__(
        self,
        service: CharacterSheetService,
        sheet_id: int,
        parent: QWidget | None = None,
        run_locked: Callable[[Coroutine], Awaitable] | None = None,
        image_store: ImageStore | None = None,
        theme=None,
        uow: GameSessionUoW | None = None,
    ) -> None:
        super().__init__(parent)
        self._sheet_id = sheet_id
        self._vm = CharacterSheetViewModel(service)  # kept alive by this dialog
        self._force_closing = False
        self._closing = False
        self._run_locked = run_locked or _run_now
        self._image_store = image_store
        # Q14 (design D4): the game's unit of work, injected by ``main.py``.
        # ``None`` keeps the bare (no-transaction) ingest alive for out-of-DB
        # unit tests; with it, the image ingest commits right through the
        # single finish point.
        self._uow = uow
        self._tasks: set[asyncio.Task] = set()
        # The island is skinned by the token bridge only; the widgets-era
        # ``None`` falls back to the process default (the Q3a seam).
        self._theme = theme if theme is not None else get_default_theme()

        self.setWindowTitle("Чар-лист")
        self.resize(1280, 800)

        # The «Правка» commands as hotkeys (B2, NRI-0017): the QActions stayed
        # — with their standard shortcuts and their VM handlers — but they are
        # no longer items of a dead dialog menu. Registered on the dialog
        # itself (``addAction``), they keep firing for the whole window; the
        # visible half of the contract is the island's named action row, whose
        # signals ``_wire_island`` binds to these very handlers.
        self.undo_action = QAction("Отменить", self)
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo_action.triggered.connect(self._vm.undo)
        self.redo_action = QAction("Повторить", self)
        self.redo_action.setShortcut(QKeySequence.StandardKey.Redo)
        self.redo_action.triggered.connect(self._vm.redo)
        self.copy_action = QAction("Копировать", self)
        self.copy_action.setShortcut(QKeySequence.StandardKey.Copy)
        self.copy_action.triggered.connect(self._vm.copy)
        self.paste_action = QAction("Вставить", self)
        self.paste_action.setShortcut(QKeySequence.StandardKey.Paste)
        self.paste_action.triggered.connect(self._on_paste)
        self.duplicate_action = QAction("Дублировать", self)
        self.duplicate_action.setShortcut(QKeySequence("Ctrl+D"))
        self.duplicate_action.triggered.connect(self._vm.duplicate)
        for action in (
            self.undo_action, self.redo_action, self.copy_action,
            self.paste_action, self.duplicate_action,
        ):
            self.addAction(action)
        self._sync_edit_actions()

        outer = QVBoxLayout(self)
        # The island reaches every dialog edge so no OS-palette band frames it
        # (its surface comes from the token palette); the whole «Правка» chrome
        # now lives inside the island, so there is no native chrome left here.
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_island())
        # the current game ImageStore feeds ``image://sheet`` (D7): bound for
        # the live engine's provider and remembered for later registrations
        bind_sheet_image_store(self._image_store)

    # ── managed background tasks (Q14, design D4) ────────────────────────────

    def _run_task(self, coro: Coroutine) -> asyncio.Task:
        """Run ``coro`` as a task owned by this dialog: tracked while active,
        cancelled on close, its uncaught error surfaced to the user instead of
        dropped into an unreferenced future."""
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._on_task_done)
        return task

    def _on_task_done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if task.cancelled():
            return  # a close cancelled it on purpose — nothing to report
        exc = task.exception()
        if exc is None:
            return
        log.error("character-sheet editor task failed: %s", exc, exc_info=True)
        QMessageBox.critical(self, "Ошибка", str(exc))

    def _cancel_tasks(self) -> None:
        for task in list(self._tasks):
            task.cancel()

    # ── island seam (IslandDialogMixin owns the lifecycle) ──────────────────

    def island_source(self) -> str:
        return ROOT_QML

    def load_island_scene(self, quick) -> None:
        # Native tooltip display for the island chrome (Q2.5a D9): the bridge
        # is parented to the island (raw-pointer context property) before the
        # root compiles.
        self._tooltip_bridge = install_island_tooltips(quick, self._context)
        super().load_island_scene(quick)

    def _build_island(self) -> QQuickWidget:
        # The one process-wide engine (spec «Движок один на приложение»);
        # ``setup_qml_shell`` is idempotent and the reference keeps it alive.
        # The VM goes in as the root's DECLARED property; the token bridge —
        # which nested library components look up by name — into the dialog's
        # own context (IslandDialogMixin). Neither reaches the shared engine
        # root context, whose names are one global slot per island: the
        # facade that writes last owns it and nulls it for everyone when it
        # dies (the Q3a lesson, pinned in list_dialog.py).
        self._engine = setup_qml_shell(QApplication.instance(), self._theme)
        self.island_initial_properties = {"vm": self._vm}
        self.setup_island()
        self._wire_island()
        if self._theme is not None:
            self._theme.apply()
        return self.quick

    def _wire_island(self) -> None:
        root = self._root
        root.saveRequested.connect(lambda: self._run_task(self.save()))
        root.exportPdfRequested.connect(lambda: self._run_task(self.export_pdf()))
        root.imagePickRequested.connect(self._pick_image)
        # the delete-page confirm is a native QMessageBox (D1)
        root.pageRemoveRequested.connect(self._confirm_page_remove)
        # the «Правка» action row (NRI-0017 F2): bound to the same callables
        # the hotkey QActions above trigger — pressing the button IS pressing
        # the hotkey, no second command path exists.
        root.undoRequested.connect(self._vm.undo)
        root.redoRequested.connect(self._vm.redo)
        root.copyRequested.connect(self._vm.copy)
        root.pasteActionRequested.connect(self._on_paste)
        root.duplicateRequested.connect(self._vm.duplicate)
        self._vm.history_changed.connect(self._sync_edit_actions)
        self._vm.selection_changed.connect(lambda _fid: self._sync_edit_actions())
        self._vm.clipboard_changed.connect(self._sync_edit_actions)

    # -- data -----------------------------------------------------------------

    @property
    def view_model(self) -> CharacterSheetViewModel:
        return self._vm

    async def load(self) -> None:
        """Load the sheet into the VM and set the window title from its name.

        If ``closeEvent`` ran while the load was in flight (the user closed the
        window early), the C++ widget may already be queued for
        ``deleteLater`` — the title is then not touched.
        """
        await self._vm.load(self._sheet_id)
        if self._closing:
            return
        template = self._vm.template
        self.setWindowTitle(template.name)

    def set_name(self, name: str) -> None:
        """External rename from the list window: title only, dirty untouched."""
        if self._vm.template is None:
            return
        self._vm.template.name = name
        self.setWindowTitle(name)

    # -- island bridges ---------------------------------------------------------

    def _on_paste(self) -> None:
        # The migrated canvas.visible_page_center seam: ask the island, read
        # the canvas' answer straight back (the emit runs QML synchronously).
        page = self._vm.current_page_index
        self._root.pasteRequested.emit(page)
        center = self._root.property("pasteCenterOut")
        point = None
        if center is not None:
            x = center.x() if hasattr(center, "x") else center["x"]
            y = center.y() if hasattr(center, "y") else center["y"]
            if x >= 0 and y >= 0:
                point = (float(x), float(y))
        self._vm.paste(visible_center=point)

    def _confirm_page_remove(self, index: int) -> None:
        """The rail's «−» (the retired page_rail._delete_page, verbatim rules)."""
        template = self._vm.template
        if template is None or not 0 <= index < len(template.pages):
            return
        if len(template.pages) <= 1:
            return  # the last remaining page cannot be deleted
        if template.pages[index].fields:
            answer = QMessageBox.question(
                self,
                "Удалить страницу",
                "На странице есть поля. Удалить её вместе с ними?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._vm.remove_page(index, confirmed=True)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 — Qt API
        # Enter clicks the island's «Сохранить» marker — unless the island
        # consumed the key first: a focused inline editor accepts Enter and
        # the event never gets here (design D1, the Q3a marker pattern).
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            marker = (
                self._root.property("defaultButton") if self._root is not None else None
            )
            clicked = getattr(marker, "clicked", None) if marker is not None else None
            if clicked is not None:
                clicked.emit()
                return
        super().keyPressEvent(event)

    # -- actions ---------------------------------------------------------------

    async def save(self) -> None:
        """Explicit save: write the layout, clear the dirty flag.

        Failures are surfaced (RU message, dirty flag kept) instead of being
        dropped into an unawaited future.
        """
        try:
            await self._run_locked(self._vm.save())
        except CharacterSheetError as exc:
            QMessageBox.warning(self, "Чар-листы", str(exc))
            return
        except Exception as exc:
            log.error("character-sheet save failed: %s", exc, exc_info=True)
            QMessageBox.critical(
                self, "Ошибка", f"Не удалось сохранить шаблон: {exc}"
            )
            return
        self.saved.emit()

    async def export_pdf(self) -> None:
        """Picker + write of the current canvas (including unsaved edits)."""
        template = self._vm.template
        if template is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Экспорт в PDF", f"{template.name}.pdf", "PDF (*.pdf)",
            # L1 (NRI-0014): always the Russian Qt panel, never the native one.
            options=QFileDialog.Option.DontUseNativeDialog,
        )
        if not path:
            return
        images = await self._run_locked(self._collect_image_bytes(template))
        try:
            write_sheet_pdf(template, Path(path), images)
        except OSError as exc:
            QMessageBox.critical(self, "Ошибка", f"Не удалось записать PDF: {exc}")

    async def _collect_image_bytes(self, template: SheetTemplate) -> dict[int, bytes]:
        store = self._image_store
        out: dict[int, bytes] = {}
        if store is None:
            return out
        ids = {
            field.image_id
            for page in template.pages
            for field in page.fields
            if field.type is FieldType.IMAGE and field.image_id is not None
        }
        for image_id in ids:
            path = await store.original_file_path(image_id)
            if path is None:
                path = await store.preview_file_path(image_id)
            if path is None:
                continue
            try:
                out[image_id] = Path(path).read_bytes()
            except OSError:
                continue
        return out

    def force_close(self) -> None:
        """Close without the dirty prompt (application shutdown / game switch)."""
        self._force_closing = True
        self.close()
        self._force_closing = False

    def _teardown_vm_links(self) -> None:
        """Sever every ViewModel → view signal connection.

        ``load`` / ``save`` are coroutines that can still be in flight when the
        window closes (e.g. closed mid-load). The island's Connections objects
        hold receivers bound to scene items; ``deleteLater`` defers the C++
        destruction past the next emit, so an emit landing on an already-deleted
        item raises ``RuntimeError`` in the event loop. The views live exactly
        as long as this dialog, so disconnecting the (one-per-window) VM's
        signals on close is safe and makes in-flight mutations no-ops.
        """
        vm = self._vm
        signals = (
            vm.dirty_changed,
            vm.template_changed,
            vm.field_added,
            vm.field_removed,
            vm.field_geometry_changed,
            vm.field_content_changed,
            vm.field_font_changed,
            vm.field_props_changed,
            vm.selection_changed,
            vm.tool_changed,
            vm.inline_changed,
            vm.pages_changed,
            vm.current_page_changed,
            vm.orientation_changed,
            vm.history_changed,
            vm.snap_changed,
            vm.clipboard_changed,
        )
        # QML Connections receivers are C++-side: a blanket Python disconnect
        # attempts more than it can reach (shiboken's RuntimeWarning); the
        # declarative links die with the released scene instead.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            for sig in signals:
                _safe_disconnect(sig)

    def closeEvent(self, event) -> None:
        if (
            not self._force_closing
            and self._vm.template is not None
            and self._vm.dirty
        ):
            answer = QMessageBox.question(
                self,
                "Несохранённые изменения",
                "В макете есть несохранённые правки. Закрыть без сохранения?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        self._closing = True  # the window is going away (a close in flight marks this)
        self._cancel_tasks()
        self._teardown_vm_links()
        # NRI-0030 Д9 (M6.2): a closed sheet must not leave its game's
        # ImageStore in the global image://sheet provider.
        bind_sheet_image_store(None)
        super().closeEvent(event)

    # ── island release — IslandDialogMixin: deferred one loop turn, because a
    # QML-originated close lands while the island's own handler is still on
    # the stack (the list_dialog Q3a precedent, kept verbatim). ───────────────

    def _sync_edit_actions(self) -> None:
        self.undo_action.setEnabled(self._vm.can_undo)
        self.redo_action.setEnabled(self._vm.can_redo)
        has_sel = bool(self._vm.selected_ids)
        self.copy_action.setEnabled(has_sel)
        self.duplicate_action.setEnabled(has_sel)
        self.paste_action.setEnabled(self._vm.has_clipboard)

    # -- image field: the file bridge (D6, the same pipeline as entity cards) ---

    def _pick_image(self, field_id: str) -> None:
        """File dialog first (sync UI), then the ingest on the loop."""
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите изображение", "", _IMAGE_FILTER,
            # L1 (NRI-0014): always the Russian Qt panel, never the native one.
            options=QFileDialog.Option.DontUseNativeDialog,
        )
        if not path:
            return
        self._run_task(self._store_and_set_image(field_id, path))

    async def _store_image(self, data: bytes) -> int:
        """Image ingest through the unit of work (Q14, design D4).

        The transaction covers EXACTLY ``store(...)``: the row is committed
        the moment the ingest succeeds (previously it waited for some later
        commit). The ``image_id`` write onto the sheet lives outside — sheet
        memory is not the database. With no ``uow`` (out-of-DB unit tests) the
        store runs bare, exactly as before.
        """
        if self._uow is None:
            return await self._image_store.store(data)
        async with self._uow.transaction():
            return await self._image_store.store(data)

    async def _store_and_set_image(self, field_id: str, path: str) -> None:
        if self._image_store is None:
            QMessageBox.critical(
                self, "Ошибка", "Хранилище изображений этой игры недоступно."
            )
            return
        try:
            data = Path(path).read_bytes()
        except OSError as exc:
            QMessageBox.warning(self, "Изображение", f"Файл не удалось прочитать: {exc}")
            return
        try:
            image_id = await self._run_locked(self._store_image(data))
        except ValueError:
            # undecodable file: the field stays empty, the error is visible
            QMessageBox.warning(
                self, "Изображение", "Файл повреждён или не является изображением."
            )
            return
        if self._vm.template is None or self._vm.template.get_field(field_id) is None:
            return  # the field (or the page) vanished behind the dialog
        self._vm.set_image_id(field_id, image_id)
