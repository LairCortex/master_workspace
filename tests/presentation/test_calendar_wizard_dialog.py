"""CalendarWizardDialog — widget tests for the wizard modal (task group 6).

The dialog is viewmodel-oriented, so these tests click widgets and assert the
screens, gates, captions and storage the frozen state dictates — never
re-implementing flow logic here.  Every test drives the dialog exactly like
the group-7 wiring will (radios, spins, fields, row buttons, footer) and uses
the ``wait_idle()`` seam for the fire-and-read intents, on the real service
over the in-memory aiosqlite session.

Scenario map (spec calendar-wizard, tasks 6.1–6.4):
* 6.1 — the stacked screens «выбор → неделя → месяцы → вставные дни → сутки →
  предпросмотр» (the «сутки» step arrived with NRI-0023 task 4.1), the
  Назад/Далее/Применить/Отменить gates, the inert preview
  grid (era hidden, cells dead, navigation alive) opened on the current game
  date with the year-1 fallback, and draft continuation through ``begin``;
* 6.2 — the week spin 2…168 with the empty-tail grow / tail drop / seven-name
  prefill, the Gregorian months prefill, «Месяц N»/30 additions, the tail
  drop inside the scroll rows, the empty-name block;
* 6.3 — the intercalary list with delete/up/down, the host preselect and the
  honored explicit host, order-is-the-positions preview chips, the report
  with record names and its «Отменить»/«Перенести и применить», the
  empty-report skip and the failed-apply window;
* 6.4 — the catalog skin (chrome root, field/title/status roles, live QSS
  push) and a full wizard walk with the theme switched off.
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtGui import QAccessible, QColor
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QWidget,
)
from sqlalchemy import select

from app.application.services.calendar_settings_service import (
    CALENDAR_SETTINGS_KEY,
    CalendarSettingsService,
)
from app.domain.game_calendar import (
    CalendarSpec,
    CustomCalendar,
    MonthDay,
    MonthSpec,
    StandardCalendar,
    current_calendar,
    reset_current_calendar,
    set_current_calendar,
)
from app.infrastructure.calendar_storage import (
    CalendarDraft,
    DRAFT_STAGE_DAY,
    DRAFT_STAGE_MONTHS,
    encode_calendar,
    encode_coord,
)
from app.infrastructure.repositories.game_settings_repository import (
    CALENDAR_DRAFT_KEY,
)
from app.infrastructure.db.models import EventModel, GameSettingsModel
from app.infrastructure.db.uow import GameSessionUoW
from app.infrastructure.ui_prefs.config import UiPrefsManager
from app.presentation.theme import ThemeRuntime
from app.presentation.theme.compiler import compile_popup_qss, load_tokens, tokens_file_path
from app.presentation.utils.date_utils import STANDARD_WEEK_NAMES
from app.presentation.viewmodels.calendar_wizard_viewmodel import (
    KIND_CUSTOM,
    KIND_STANDARD,
    STEP_CHOICE,
    STEP_DAY,
    STEP_INTERCALARY,
    STEP_MONTHS,
    STEP_PREVIEW,
    STEP_REPORT,
    STEP_WEEK,
    CalendarWizardViewModel,
)
from app.presentation.views import calendar_wizard
from app.presentation.views.calendar_grid import (
    GameCalendarCell,
    GameCalendarDayName,
    GameCalendarGrid,
    GameCalendarIntercalaryChip,
)
from app.presentation.layout_grid import WIDTH_STEP, ceil_to_width_step
from app.presentation.views.calendar_wizard import (
    APPLY_ERROR_TITLE,
    COMPACT_STEPS,
    DAY_SIZE_MAX,
    DAY_SIZE_MIN,
    STEP_COLUMN_MAX_WIDTH,
    WEEK_LENGTH_MAX,
    WEEK_LENGTH_MIN,
    WIZARD_TITLE,
    CalendarWizardDialog,
)

# ── fixtures / helpers ───────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _fresh_active_calendar():
    """The active calendar is a process global the wizard swaps around."""
    reset_current_calendar()
    yield
    reset_current_calendar()


@pytest.fixture(autouse=True)
def _qt(qapp):
    yield


#: A three-month game where «today's» September cannot exist at all.
_SMALL_CUSTOM = CustomCalendar(
    CalendarSpec(
        months=(MonthSpec("Таяль", 10), MonthSpec("Колодень", 10), MonthSpec("Гребень", 10)),
        week_names=("А", "Б", "В"),
    )
)

_CUSTOM_ORDER = (STEP_WEEK, STEP_MONTHS, STEP_INTERCALARY, STEP_DAY, STEP_PREVIEW)


def _vm(session, service=None, *, first_entry: bool = False) -> CalendarWizardViewModel:
    return CalendarWizardViewModel(
        GameSessionUoW(session), service or CalendarSettingsService(),
        first_entry=first_entry,
    )


def _dialog(qtbot, vm, theme=None) -> CalendarWizardDialog:
    dlg = CalendarWizardDialog(vm, theme=theme)
    qtbot.addWidget(dlg)
    return dlg


async def _walk_to(dialog: CalendarWizardDialog, target_step: str) -> None:
    """Click the real buttons from the choice screen to ``target_step`` on the
    untouched custom defaults (a valid form at every stage)."""
    dialog._custom_radio.click()
    for _ in range(_CUSTOM_ORDER.index(target_step) + 1):
        dialog._next_button.click()
        await dialog.wait_idle()
    assert dialog._stack.currentWidget() is dialog._pages[target_step]


async def _custom_months_3x10_on(dialog: CalendarWizardDialog) -> None:
    """Stand on «Месяцы» with the rows rebuilt as the 3×10 custom set — the
    calendar the report tests apply (the view model test twin, dialog clicks)."""
    await _walk_to(dialog, STEP_MONTHS)
    dialog._month_count_spin.setValue(3)
    for index, (name, length) in enumerate(
        (("Медвежарь", 10), ("Ледокол", 10), ("Травень", 10))
    ):
        name_edit, length_spin = dialog._month_rows[index]
        name_edit.setText(name)
        length_spin.setValue(length)


async def _add_event(session, name: str, start, end) -> EventModel:
    event = EventModel(name=name, start_date=start, end_date=end)
    session.add(event)
    await session.commit()
    return event


async def _setting(session, key: str) -> str | None:
    return (
        await session.execute(
            select(GameSettingsModel.value).where(GameSettingsModel.key == key)
        )
    ).scalars().first()


async def _event_dates(session):
    return (
        await session.execute(
            select(
                EventModel.__table__.c.start_date,
                EventModel.__table__.c.end_date,
            )
        )
    ).one()


async def _event_coords(session):
    session.expunge_all()  # the promote expired identity maps; re-read the row
    return (
        await session.execute(
            select(
                EventModel.__table__.c.start_coord,
                EventModel.__table__.c.end_coord,
            )
        )
    ).one()


def grid_page(grid: GameCalendarGrid) -> tuple[int, int]:
    """(year, 1-based month) the preview grid currently shows."""
    return grid._year_spin.value(), grid._month_combo.currentIndex() + 1


def chip_texts(grid: GameCalendarGrid) -> list[str]:
    return [chip.text() for chip in grid.findChildren(GameCalendarIntercalaryChip)]


def iter_parents(widget):
    while widget is not None:
        yield widget
        widget = widget.parentWidget()


# ════════════════════════ task 6.1 — the stacked flow ════════════════════════


class TestStepNavigation:
    async def test_choice_gates_buttons_and_walks_the_stack(
        self, async_session, qtbot
    ):
        dlg = _dialog(qtbot, _vm(async_session))
        await dlg.begin()

        assert dlg.windowTitle() == WIZARD_TITLE
        assert dlg._stack.currentWidget() is dlg._pages[STEP_CHOICE]
        assert dlg._standard_radio.isChecked()  # a preset game preselects it
        assert dlg._apply_button.isEnabled()
        assert not dlg._next_button.isEnabled()  # standard: no build flow
        assert not dlg._back_button.isEnabled()
        assert dlg._footer.isVisibleTo(dlg)

        dlg._custom_radio.click()
        assert dlg._next_button.isEnabled()
        assert not dlg._apply_button.isEnabled()

        for target in _CUSTOM_ORDER:
            dlg._next_button.click()
            await dlg.wait_idle()
            assert dlg._stack.currentWidget() is dlg._pages[target]
            assert dlg._back_button.isEnabled()

        # On the preview the flow moves through «Применить», not «Далее».
        assert dlg._apply_button.isEnabled()
        assert not dlg._next_button.isEnabled()

        dlg._back_button.click()
        assert dlg._stack.currentWidget() is dlg._pages[STEP_DAY]

    async def test_cancel_closes_and_keeps_the_draft_for_the_next_open(
        self, async_session, qtbot
    ):
        dlg = _dialog(qtbot, _vm(async_session))
        await dlg.begin()
        await _walk_to(dlg, STEP_MONTHS)  # week closed → the draft exists

        dlg._cancel_button.click()

        assert dlg.result() == QDialog.DialogCode.Rejected
        # spec «Черновик мастера»: closing is not a rollback
        assert await _setting(async_session, CALENDAR_SETTINGS_KEY) is None
        assert await _setting(async_session, CALENDAR_DRAFT_KEY) is not None

    async def test_reopening_opens_on_the_draft_screen_prefilled(
        self, async_session, qtbot
    ):
        first = _dialog(qtbot, _vm(async_session))
        await first.begin()
        await _walk_to(first, STEP_MONTHS)
        first._cancel_button.click()

        again = _dialog(qtbot, _vm(async_session))
        await again.begin()

        # spec scenario «Закрыл на середине — продолжил с неё же»
        assert again._stack.currentWidget() is again._pages[STEP_MONTHS]
        assert again._month_count_spin.value() == 12  # the stored defaults…
        assert again._month_rows[0][0].text() == "Январь"  # …are preloaded

    async def test_preview_is_the_inert_grid_opened_on_the_current_game_date(
        self, async_session, qtbot
    ):
        dlg = _dialog(qtbot, _vm(async_session))
        await dlg.begin()

        grid = dlg._preview
        assert isinstance(grid, GameCalendarGrid)
        assert not grid._bc_check.isVisible()  # show_era=False
        cells = [cell for cell in grid.findChildren(GameCalendarCell) if cell.text()]
        assert cells and all(not cell.isEnabled() for cell in cells)  # inert

        # «текущая игровая дата»: today projected into the assembled preset —
        # its page shown and its very cell pre-filled (clicking it inertly
        # would emit nothing, but the pre-fill itself is the placement).
        today = date.today()
        assert grid_page(grid) == (today.year, today.month)
        assert grid.selection() == MonthDay(today.year, today.month, today.day)

        # navigation by months and years stays alive on the preview.
        pages: list = []
        grid.page_changed.connect(lambda y, m: pages.append((y, m)))
        grid._next_btn.click()
        # December rolls the year too — the naive `month % 12 + 1` keeps the
        # old year and the pin failed every December.
        expected_next = (today.year + (1 if today.month == 12 else 0), today.month % 12 + 1)
        assert pages == [expected_next]
        # …and a repaint of another form state never yanks the page back
        dlg._custom_radio.click()
        assert grid_page(grid) == expected_next

    async def test_preview_falls_back_to_year_one_when_today_does_not_fit(
        self, async_session, qtbot
    ):
        # The game lives on a three-month calendar; «today's» September cannot
        # exist there → the grid simply opens on year 1 (spec «иначе год 1»).
        set_current_calendar(_SMALL_CUSTOM)

        dlg = _dialog(qtbot, _vm(async_session))  # the menu preselects «custom»

        assert grid_page(dlg._preview) == (1, 1)
        assert dlg._preview.selection() is None

    async def test_draft_resume_replaces_the_opening_page(
        self, async_session, qtbot
    ):
        # The dialog is built on the preset («today» fits), the draft then
        # repoints the preview at a three-month assembly where September
        # cannot exist → the opening placement is re-evaluated to year 1.
        await CalendarSettingsService().save_draft(
            async_session,
            CalendarDraft(spec=_SMALL_CUSTOM.spec, stage=DRAFT_STAGE_MONTHS),
        )
        dlg = _dialog(qtbot, _vm(async_session))

        assert grid_page(dlg._preview) != (1, 1)  # preset: «today's» page

        await dlg.begin()

        assert dlg._stack.currentWidget() is dlg._pages[STEP_MONTHS]
        assert grid_page(dlg._preview) == (1, 1)
        assert dlg._preview.selection() is None

    async def test_the_whole_flow_never_moves_the_active_calendar(
        self, async_session, qtbot
    ):
        # The preview's global swap (``_paint_preview``) must be invisible to
        # the game: the process-global is the preset before, during, after.
        dlg = _dialog(qtbot, _vm(async_session))
        await dlg.begin()
        assert isinstance(current_calendar(), StandardCalendar)
        await _walk_to(dlg, STEP_PREVIEW)
        assert isinstance(current_calendar(), StandardCalendar)
        # …while the preview panel itself painted the assembled custom form.
        assert isinstance(dlg._vm.state.preview_calendar, CustomCalendar)


# ════════════════════ task 6.2 — «Неделя» и «Месяцы» ═════════════════════════


class TestWeekScreen:
    async def test_seven_names_prefill_then_grow_empty_and_shrink_tail(
        self, async_session, qtbot
    ):
        dlg = _dialog(qtbot, _vm(async_session))
        await _walk_to(dlg, STEP_WEEK)

        # «предполнение 7 текущими именами при первой сборке»
        assert [edit.text() for edit in dlg._week_fields] == list(STANDARD_WEEK_NAMES)
        assert (
            dlg._week_length_spin.minimum(),
            dlg._week_length_spin.maximum(),
        ) == (WEEK_LENGTH_MIN, WEEK_LENGTH_MAX)  # «спин 2…168»

        dlg._week_length_spin.setValue(8)  # scenario «Восемь дней недели»

        assert len(dlg._week_fields) == 8
        assert dlg._week_fields[7].text() == ""  # growing adds empty fields
        assert not dlg._next_button.isEnabled()
        assert "у дня недели пустое название" in dlg._problems_label.text()

        dlg._next_button.click()  # a misfired «Далее» must not move the flow
        await dlg.wait_idle()
        assert dlg._stack.currentWidget() is dlg._pages[STEP_WEEK]

        dlg._week_fields[7].setText("Осьмидневик")
        assert dlg._next_button.isEnabled()
        assert dlg._problems_label.text() == ""

        dlg._week_length_spin.setValue(3)  # shrinking drops the tail names
        assert [edit.text() for edit in dlg._week_fields] == list(
            STANDARD_WEEK_NAMES[:3]
        )

    async def test_week_below_two_is_not_even_offerable(self, async_session, qtbot):
        # Scenario «Неделя короче двух»: the spin value 1 is «недоступно».
        dlg = _dialog(qtbot, _vm(async_session))
        await _walk_to(dlg, STEP_WEEK)
        assert dlg._week_length_spin.minimum() == 2


class TestMonthsScreen:
    async def test_gregorian_prefill_lives_in_scroll_rows(self, async_session, qtbot):
        dlg = _dialog(qtbot, _vm(async_session))
        await _walk_to(dlg, STEP_MONTHS)

        assert [edit.text() for edit, _ in dlg._month_rows] == [
            "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
            "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
        ]  # «предполнение 12 григорианскими месяцами»
        assert dlg._month_rows[1][1].value() == 28  # the common-year February
        assert any(
            isinstance(ancestor, QScrollArea)
            for ancestor in iter_parents(dlg._months_box)
        )  # «строки „имя | длина“ со скроллом»

    async def test_adding_uses_free_number_and_shrink_drops_the_tail(
        self, async_session, qtbot
    ):
        dlg = _dialog(qtbot, _vm(async_session))
        await _walk_to(dlg, STEP_MONTHS)

        dlg._month_count_spin.setValue(13)
        assert dlg._month_rows[12][0].text() == "Месяц 1"  # «со свободным номером N»
        assert dlg._month_rows[12][1].value() == 30  # …длиной 30

        dlg._month_count_spin.setValue(10)  # scenario «Сокращение числа месяцев»
        assert len(dlg._month_rows) == 10  # tail months removed
        assert dlg._next_button.isEnabled()  # no intercalary rules → no dangling
        assert dlg._problems_label.text() == ""

    async def test_empty_month_name_blocks_and_freezes_the_preview(
        self, async_session, qtbot
    ):
        dlg = _dialog(qtbot, _vm(async_session))
        await _walk_to(dlg, STEP_MONTHS)
        months_before = dlg._preview._month_combo.count()

        dlg._month_rows[0][0].clear()  # scenario «Невалидная форма не рисует мусор»

        assert not dlg._next_button.isEnabled()
        assert "у месяца пустое название" in dlg._problems_label.text()
        assert dlg._preview._month_combo.count() == months_before  # last valid view

        dlg._next_button.click()
        await dlg.wait_idle()
        assert dlg._stack.currentWidget() is dlg._pages[STEP_MONTHS]  # gate holds


# ════════════════ task 6.3 — вставные дни, предпросмотр, отчёт ═══════════════


class TestIntercalaryScreen:
    async def test_add_preselects_last_month_and_lists_the_rule(
        self, async_session, qtbot
    ):
        dlg = _dialog(qtbot, _vm(async_session))
        await _walk_to(dlg, STEP_INTERCALARY)

        assert dlg._rule_rows == []
        combo = dlg._rule_month_combo
        assert [combo.itemText(index) for index in range(combo.count())][:2] == [
            "Январь",
            "Февраль",
        ]
        assert combo.currentText() == "Декабрь"  # «предвыбором последнего месяца»

        dlg._rule_name_edit.setText("Громовик")
        dlg._rule_add_button.click()

        assert len(dlg._rule_rows) == 1
        assert dlg._rule_rows[0][0].text() == "Громовик → Декабрь"
        assert dlg._rule_name_edit.text() == ""  # the field reopens empty

    async def test_explicit_host_wins_and_survives_the_combo_reseed(
        self, async_session, qtbot
    ):
        dlg = _dialog(qtbot, _vm(async_session))
        await _walk_to(dlg, STEP_INTERCALARY)

        dlg._rule_month_combo.setCurrentIndex(1)  # «Февраль» chosen explicitly
        dlg._rule_name_edit.setText("Веха")
        dlg._rule_add_button.click()

        # the explicitly chosen host won over the preselect…
        assert dlg._vm.state.intercalary[0].after_month == 2
        # …and the reseeding render keeps the selection (no dragged tail)
        assert dlg._rule_month_combo.currentText() == "Февраль"

    async def test_rule_order_is_the_position_order_in_the_preview(
        self, async_session, qtbot
    ):
        dlg = _dialog(qtbot, _vm(async_session))
        await _walk_to(dlg, STEP_INTERCALARY)

        for name in ("Первый гром", "Второй гром"):
            dlg._rule_name_edit.setText(name)
            dlg._rule_add_button.click()
        assert [row[0].text() for row in dlg._rule_rows] == [
            "Первый гром → Декабрь",
            "Второй гром → Декабрь",
        ]

        # The two chips of one host live on the host-month page, in list order.
        dlg._preview._month_combo.setCurrentIndex(11)  # Декабрь
        assert chip_texts(dlg._preview) == ["Первый гром", "Второй гром"]

        # Scenario «Порядок правил значим»: swap via the row's «↑».
        dlg._rule_rows[1][2].click()
        assert [row[0].text() for row in dlg._rule_rows] == [
            "Второй гром → Декабрь",
            "Первый гром → Декабрь",
        ]
        assert chip_texts(dlg._preview) == ["Второй гром", "Первый гром"]

        dlg._rule_rows[0][1].click()  # «Удалить» the first row
        assert [row[0].text() for row in dlg._rule_rows] == ["Первый гром → Декабрь"]
        assert chip_texts(dlg._preview) == ["Первый гром"]

    async def test_host_trimmed_away_captions_by_number_and_blocks_next(
        self, async_session, qtbot
    ):
        # Scenario «Висячий вставной день блокирует» at the dialog level: the
        # kept-but-dangling rule stays listed (captioned by number of its lost
        # host) while «Далее» of the months screen refuses to move.
        dlg = _dialog(qtbot, _vm(async_session))
        await _walk_to(dlg, STEP_INTERCALARY)
        dlg._rule_name_edit.setText("Громовик")
        dlg._rule_add_button.click()  # host Декабрь (12), the preselect
        dlg._back_button.click()  # → месяцы

        dlg._month_count_spin.setValue(5)  # host month 12 is gone beneath it

        assert dlg._vm.state.intercalary[0].after_month == 12  # rule silently KEPT
        assert not dlg._next_button.isEnabled()
        assert (
            "вставной день ссылается на несуществующий месяц"
            in dlg._problems_label.text()
        )

        # The dangling rule still shows on its own screen when reached — the
        # host number now resolves into the re-added tail month («Месяц 1»…).
        dlg._vm.set_month_count(12)  # same list rebuilt → «Далее» valid again
        dlg._next_button.click()
        await dlg.wait_idle()
        assert dlg._stack.currentWidget() is dlg._pages[STEP_INTERCALARY]
        assert dlg._rule_rows[0][0].text() == "Громовик → Месяц 7"

        dlg._vm.add_intercalary("Дыра", 99)  # a host no list can offer
        assert dlg._rule_rows[1][0].text() == "Дыра → месяц №99"

    async def test_invalid_intercalary_name_blocks_next(
        self, async_session, qtbot
    ):
        dlg = _dialog(qtbot, _vm(async_session))
        await _walk_to(dlg, STEP_INTERCALARY)

        dlg._rule_add_button.click()  # adding with the name field left empty

        assert not dlg._next_button.isEnabled()
        assert "у вставного дня пустое название" in dlg._problems_label.text()
        assert dlg._rule_rows[0][0].text() == "«без названия» → Декабрь"


# ════════════════ NRI-0023 task 4.1 — экран «Сутки» ══════════════════════════


class TestDayScreen:
    """Spec «Экран „Сутки“» at the dialog level: two number fields prefilled
    24/60 (or by the draft), zero darkens «Далее» with the Russian reason,
    and the preview summary names the day size («Сводка называет сутки»)."""

    async def test_two_spins_prefilled_with_the_earthly_day(
        self, async_session, qtbot
    ):
        dlg = _dialog(qtbot, _vm(async_session))
        await _walk_to(dlg, STEP_DAY)

        assert [
            label.text()
            for label in dlg._pages[STEP_DAY].findChildren(QLabel)
            if label.property("uiRole") == "title"
        ] == ["Сутки"]
        # «два числовых поля … с предвыбором 24 и 60»
        assert dlg._day_hours_spin.value() == 24
        assert dlg._minutes_per_hour_spin.value() == 60
        # 0 is deliberately typeable — the «Ноль не проходит» gate catches it,
        # the spin does not hide the misuse (see DAY_SIZE_MIN's comment).
        assert (dlg._day_hours_spin.minimum(), dlg._day_hours_spin.maximum()) == (
            DAY_SIZE_MIN,
            DAY_SIZE_MAX,
        )
        assert (dlg._minutes_per_hour_spin.minimum(),) == (DAY_SIZE_MIN,)
        assert dlg._next_button.isEnabled()
        assert dlg._problems_label.text() == ""

    async def test_zero_freezes_next_with_the_russian_reason(
        self, async_session, qtbot
    ):
        dlg = _dialog(qtbot, _vm(async_session))
        await _walk_to(dlg, STEP_DAY)

        dlg._day_hours_spin.setValue(0)  # scenario «Ноль не проходит»

        assert not dlg._next_button.isEnabled()
        assert "в сутках меньше одного часа" in dlg._problems_label.text()
        dlg._next_button.click()  # a dark button stays a dark button
        await dlg.wait_idle()
        assert dlg._stack.currentWidget() is dlg._pages[STEP_DAY]

        dlg._day_hours_spin.setValue(10)
        dlg._minutes_per_hour_spin.setValue(0)  # the second field has its own floor
        assert not dlg._next_button.isEnabled()
        assert "в часе меньше одной минуты" in dlg._problems_label.text()

        dlg._minutes_per_hour_spin.setValue(100)
        assert dlg._next_button.isEnabled()
        assert dlg._problems_label.text() == ""

    async def test_alien_sizes_open_the_preview_and_name_themselves_in_summary(
        self, async_session, qtbot
    ):
        dlg = _dialog(qtbot, _vm(async_session))
        await _walk_to(dlg, STEP_DAY)

        dlg._day_hours_spin.setValue(10)
        dlg._minutes_per_hour_spin.setValue(100)
        dlg._next_button.click()
        await dlg.wait_idle()

        assert dlg._stack.currentWidget() is dlg._pages[STEP_PREVIEW]
        # scenario «Сводка называет сутки»: «10 часов в сутках, 100 минут в
        # часе» live in the summary beside the other parameters.
        assert dlg._summary_label.text() == (
            "Месяцев: 12 · Длина недели: 7 · Вставных дней: 0 · "
            "Часов в сутках: 10 · Минут в часе: 100"
        )

    async def test_draft_resume_prefills_the_day_spins(self, async_session, qtbot):
        # «или значения черновика»: the stored sizes are the preselect, and a
        # draft left on «Сутки» reopens exactly that screen.
        await CalendarSettingsService().save_draft(
            async_session,
            CalendarDraft(
                spec=CalendarSpec(
                    months=_SMALL_CUSTOM.spec.months,
                    week_names=_SMALL_CUSTOM.spec.week_names,
                    day_hours=10,
                    minutes_per_hour=100,
                ),
                stage=DRAFT_STAGE_DAY,
            ),
        )
        dlg = _dialog(qtbot, _vm(async_session))
        await dlg.begin()

        assert dlg._stack.currentWidget() is dlg._pages[STEP_DAY]
        assert dlg._day_hours_spin.value() == 10
        assert dlg._minutes_per_hour_spin.value() == 100


# ════════════════════════ report screen and application ══════════════════════


class TestReportAndApply:
    async def test_empty_report_applies_instantly_without_the_screen(
        self, async_session, qtbot
    ):
        # Scenario «Пустой отчёт не плодит экран» / «Пустая новая игра на пресете».
        dlg = _dialog(qtbot, _vm(async_session))
        await dlg.begin()
        assert dlg._apply_button.isEnabled()  # «Стандартный» preselected

        dlg._apply_button.click()
        await dlg.wait_idle()

        assert dlg.result() == QDialog.DialogCode.Accepted
        assert dlg._stack.currentWidget() is dlg._pages[STEP_CHOICE]  # never left it
        assert await _setting(async_session, CALENDAR_SETTINGS_KEY) == (
            encode_calendar(StandardCalendar())
        )
        assert isinstance(current_calendar(), StandardCalendar)  # activated

    async def test_report_carries_record_names_then_moves_on_confirm(
        self, async_session, qtbot
    ):
        await _add_event(
            async_session, "Бой у реки", date(2023, 1, 15), date(2023, 6, 1)
        )
        dlg = _dialog(qtbot, _vm(async_session))
        await dlg.begin()
        await _custom_months_3x10_on(dlg)
        await _walk_from_months_to_preview(dlg)

        dlg._apply_button.click()
        await dlg.wait_idle()

        assert dlg._stack.currentWidget() is dlg._pages[STEP_REPORT]
        assert not dlg._footer.isVisibleTo(dlg)  # the report carries its own pair
        table = dlg._report_table
        assert [
            [table.item(row, column).text() for column in range(4)]
            for row in range(table.rowCount())
        ] == [
            ["Бой у реки", "начало", "15 Январь 2023", "10 Медвежарь 2023"],
            ["Бой у реки", "конец", "01 Июнь 2023", "10 Травень 2023"],
        ]  # scenario «Отчёт с именами записей»

        dlg._transfer_cancel_button.click()  # «Отменить» — back, nothing applied
        assert dlg._stack.currentWidget() is dlg._pages[STEP_PREVIEW]
        assert dlg._footer.isVisibleTo(dlg)
        assert await _setting(async_session, CALENDAR_SETTINGS_KEY) is None
        assert await _event_dates(async_session) == (
            date(2023, 1, 15),
            date(2023, 6, 1),
        )  # the dry run changed nothing

        dlg._apply_button.click()
        await dlg.wait_idle()
        dlg._transfer_apply_button.click()  # «Перенести и применить»
        await dlg.wait_idle()

        assert dlg.result() == QDialog.DialogCode.Accepted
        assert await _event_coords(async_session) == (
            encode_coord(MonthDay(2023, 1, 10)),
            encode_coord(MonthDay(2023, 3, 10)),
        )
        assert await _setting(async_session, CALENDAR_DRAFT_KEY) is None
        assert isinstance(current_calendar(), CustomCalendar)

    async def test_apply_error_opens_the_reason_window_and_keeps_the_report(
        self, async_session, qtbot, monkeypatch
    ):
        await _add_event(async_session, "Бой у реки", date(2023, 1, 15), None)
        service = CalendarSettingsService()

        async def boom(*args, **kwargs):
            raise RuntimeError("диск отказал")

        monkeypatch.setattr(service, "promote_draft", boom)
        shown: list[tuple[str, str]] = []
        monkeypatch.setattr(
            calendar_wizard.QMessageBox,
            "warning",
            staticmethod(
                lambda parent, title, text, *a, **k: shown.append((title, text))
            ),
        )

        dlg = _dialog(qtbot, _vm(async_session, service))
        await dlg.begin()
        await _custom_months_3x10_on(dlg)
        await _walk_from_months_to_preview(dlg)
        dlg._apply_button.click()
        await dlg.wait_idle()
        assert dlg._stack.currentWidget() is dlg._pages[STEP_REPORT]

        dlg._transfer_apply_button.click()  # the promote falls over
        await dlg.wait_idle()

        # spec «Ошибки применения… окно с причиной»: the reason verbatim…
        assert shown == [(APPLY_ERROR_TITLE, "диск отказал")]
        # …and the wizard stays open on the report screen, list intact.
        assert dlg._stack.currentWidget() is dlg._pages[STEP_REPORT]
        assert dlg._report_table.rowCount() == 1
        assert await _setting(async_session, CALENDAR_SETTINGS_KEY) is None


async def _walk_from_months_to_preview(dlg: CalendarWizardDialog) -> None:
    dlg._next_button.click()  # months → intercalary
    await dlg.wait_idle()
    dlg._next_button.click()  # intercalary → «Сутки» (NRI-0023 task 4.1)
    await dlg.wait_idle()
    dlg._next_button.click()  # «Сутки» (defaults 24/60) → preview
    await dlg.wait_idle()
    assert dlg._stack.currentWidget() is dlg._pages[STEP_PREVIEW]


# ═══════════════════════ task 6.4 — кожа и отключённая тема ═════════════════


def _runtime(tmp_path, *, broken: bool) -> ThemeRuntime:
    tokens = tmp_path / "tokens.json"
    if not broken:
        tokens.write_text(
            tokens_file_path().read_text(encoding="utf-8"), encoding="utf-8"
        )
    return ThemeRuntime(prefs=UiPrefsManager(tmp_path / "ui.json"), tokens_path=tokens)


class TestSkin:
    async def test_dialog_is_a_chrome_root_of_catalog_roles(
        self, async_session, qtbot, tmp_path
    ):
        runtime = _runtime(tmp_path, broken=False)
        dlg = _dialog(qtbot, _vm(async_session), theme=runtime)
        await dlg.begin()
        await _walk_to(dlg, STEP_MONTHS)

        assert dlg.property("uiRole") == "chrome"  # attach_theme'd dialog root
        runtime.apply()
        assert dlg.styleSheet() == runtime.qss()  # the generated sheet reaches it
        # every input is a catalog «field», the problems readout «status-error»,
        # the screen caption a catalog title — no bespoke styling anywhere
        assert dlg._month_rows[0][0].property("uiRole") == "field"
        assert dlg._month_rows[0][1].property("uiRole") == "field"
        assert dlg._problems_label.property("uiRole") == "status-error"
        month_title = next(
            label
            for label in dlg._stack.currentWidget().findChildren(QLabel)
            if label.property("uiRole") == "title"
        )
        assert month_title.text() == "Месяцы"
        # the preview grid ships the style-facing class names for the popup sheet
        assert isinstance(dlg._preview, GameCalendarGrid)
        popup_sheet = runtime.popup_qss()
        for name in (
            "GameCalendarGrid",
            "GameCalendarCell",
            "GameCalendarIntercalaryChip",
            "GameCalendarDayName",
            # NRI-0018 Д8: the era flag of the popup grids is themed too
            "GameCalendarEraCheck",
            # PR-008: so is the month picker of the row the preview shows
            "GameCalendarMonthCombo",
        ):
            assert name in popup_sheet

    async def test_reopening_after_a_theme_switch_wears_the_skin(
        self, async_session, qtbot, tmp_path
    ):
        # QA 2026-09-30 F3: the runtime pushes the chrome QSS in apply() only,
        # so a wizard constructed after the session's theme switch stayed on
        # the OS palette (dark body under the light theme).  The constructor
        # now applies like every other widget window — the catalog sheet is
        # already on the root before the dialog is ever shown.
        runtime = _runtime(tmp_path, broken=False)
        assert runtime.set_theme("light")  # the earlier switch in the session
        dlg = _dialog(qtbot, _vm(async_session), theme=runtime)
        assert dlg.styleSheet() == runtime.qss() != ""

    async def test_scrollable_rule_list_viewport_wears_the_canvas_both_themes(
        self, async_session, qtbot, tmp_path
    ):
        # QA 2026-09-30 F3 re-check (2026-10-01, minor observation): the
        # scroll-area viewport is a separate widget no root sheet reaches, so
        # the strip behind the intercalary rows kept the OS fill in BOTH
        # themes — muted rule captions read 2.3:1 on it under the light
        # theme.  The chrome sheet's two-level child chain paints the content
        # box (which setWidgetResizable stretches over the viewport) with the
        # step canvas token; the pixel below is the strip a user sees.
        runtime = _runtime(tmp_path, broken=False)
        tokens = load_tokens(tokens_file_path())
        dlg = _dialog(qtbot, _vm(async_session), theme=runtime)
        await dlg.begin()
        await _walk_to(dlg, STEP_INTERCALARY)
        dlg._rule_name_edit.setText("Громовик")
        dlg._rule_add_button.click()
        scroll = dlg._stack.currentWidget().findChild(QScrollArea)
        assert scroll is not None
        dlg.resize(1477, 648)  # the screen size the live re-check measured on
        dlg.show()
        qtbot.waitExposed(dlg)

        def strip_wears_current_canvas() -> bool:
            # sample the empty strip below the single row, off the edge
            image = scroll.viewport().grab().toImage()
            strip = image.pixelColor(image.width() // 2, image.height() - 6)
            return strip == QColor(tokens["color.bg.canvas"][runtime.theme])

        # QSS re-polish into child widgets travels via posted events; on a
        # busy full-suite process the first grab can still precede it (the
        # W2a-review pump of test_theme_catalog).  Timing only — the hard
        # criterion stays the theme-pinned equalities below.
        qtbot.waitUntil(strip_wears_current_canvas, timeout=5000)
        image = scroll.viewport().grab().toImage()
        strip = image.pixelColor(image.width() // 2, image.height() - 6)
        assert strip == QColor(tokens["color.bg.canvas"]["dark"])
        assert runtime.set_theme("light")  # live switch, the same C++ widgets
        qtbot.waitUntil(strip_wears_current_canvas, timeout=5000)
        image = scroll.viewport().grab().toImage()
        assert image.pixelColor(image.width() // 2, image.height() - 6) == (
            QColor(tokens["color.bg.canvas"]["light"])
        )

    async def test_off_skin_theme_does_not_break_the_flow(
        self, async_session, qtbot, tmp_path
    ):
        runtime = _runtime(tmp_path, broken=True)
        assert runtime.is_valid is False  # theme switched off (design D7)

        dlg = _dialog(qtbot, _vm(async_session), theme=runtime)
        runtime.apply()  # off-skin apply is a no-op, not a crash
        # NRI-0018 Д8 (ui-widget-catalog «Off-skin не ломается»): with the
        # chrome sheet uncompiled the radios the walk below clicks keep the
        # native indicator — no invented color, no exception.
        assert runtime.qss() == ""
        await dlg.begin()

        await _walk_to(dlg, STEP_INTERCALARY)
        dlg._rule_name_edit.setText("Громовик")
        dlg._rule_add_button.click()
        dlg._next_button.click()
        await dlg.wait_idle()
        dlg._next_button.click()  # «Сутки» defaults 24/60 → preview
        await dlg.wait_idle()
        dlg._apply_button.click()  # empty report → instant apply on preview
        await dlg.wait_idle()

        assert dlg.result() == QDialog.DialogCode.Accepted
        assert await _setting(async_session, CALENDAR_SETTINGS_KEY) is not None
        assert isinstance(current_calendar(), CustomCalendar)


# ═════════ NRI-0015 task 2.2/2.3 — компактный предпросмотр, ряд кнопок, ═════
# ═════════ шаг у левого края (Д7 NRI-0018), числа токеном, радио через ══════
# ═════════ доступность ══════════════════════════════════════════════════════


def _centre_y(widget, relative_to) -> int:
    """Vertical centre of ``widget`` in the dialog's coordinate space."""
    return widget.mapTo(
        relative_to, QPoint(widget.width() // 2, widget.height() // 2)
    ).y()


async def _shown_at_audit_size(qtbot, vm) -> CalendarWizardDialog:
    """Dialog on the live-audit screen size (мастер 1477×648) with a real
    layout pass — the geometry the W1/W4 findings were measured on."""
    dlg = _dialog(qtbot, vm)
    await dlg.begin()
    dlg.resize(1477, 648)
    dlg.show()
    QApplication.processEvents()
    return dlg


class TestPreviewIsOneBlock:
    """W1 (spec «Экран-предпросмотр собран плотно и читаемо»): the weekday
    header and the numbers are one block — no more-than-a-row visual void —
    and the last week column keeps its margin from the panel border."""

    async def test_header_and_numbers_read_as_one_block(self, async_session, qtbot):
        dlg = await _shown_at_audit_size(qtbot, _vm(async_session))
        grid = dlg._preview
        headers = grid.findChildren(GameCalendarDayName)
        cells = [cell for cell in grid.findChildren(GameCalendarCell) if cell.text()]
        assert headers and cells

        header_centre = sum(_centre_y(label, dlg) for label in headers) / len(headers)
        first_row_centre = min(_centre_y(cell, dlg) for cell in cells)
        row_height = cells[0].sizeHint().height()
        # Spec forbids «разрыв шапки и чисел более чем в одну строку»: from the
        # caption centre to the first row of numbers at most a row and a half.
        assert first_row_centre - header_centre <= 2 * row_height, (
            f"между шапкой дней и числами {first_row_centre - header_centre} pt "
            f"при строке {row_height} pt"
        )
        # The header itself is not inflated by the panel's dead space.
        assert all(
            label.height() <= 2 * label.sizeHint().height() for label in headers
        )

    async def test_last_week_column_keeps_its_margin(self, async_session, qtbot):
        dlg = await _shown_at_audit_size(qtbot, _vm(async_session))
        grid = dlg._preview
        cells = [cell for cell in grid.findChildren(GameCalendarCell) if cell.text()]
        rightmost = max(
            cell.mapTo(dlg, QPoint(cell.width(), 0)).x() for cell in cells
        )
        assert dlg.width() - rightmost >= 4  # «не прижата к границе»

    async def test_content_breathes_off_the_panel_frame(self, async_session, qtbot):
        """Live audit 2026-10-06: the day-name caption ended ~1 pt from the
        panel's inner right frame and the frame closed ~1–2 pt under the last
        week.  The frame is painted on the grid widget itself, so the inset
        rides on THIS instance's root layout at the usage site (the popups
        keep the grid's native 2 px seat): between the outermost content
        edges and the frame the panel keeps its breath."""
        dlg = await _shown_at_audit_size(qtbot, _vm(async_session))
        grid = dlg._preview
        children = [c for c in grid.findChildren(QWidget) if c.isVisible()]
        assert children
        right = max(
            grid.mapFrom(child, QPoint(child.width() - 1, 0)).x()
            for child in children
        )
        bottom = max(
            grid.mapFrom(child, QPoint(0, child.height() - 1)).y()
            for child in children
        )
        assert grid.width() - 1 - right >= 2  # right breathes off the frame
        assert grid.height() - 1 - bottom >= 2  # bottom breathes off the frame
        # The inset is the space.xs token, and it sits on the right/bottom
        # only — the grid's own left/top seat stays untouched.
        margins = grid.layout().contentsMargins()
        assert (margins.right(), margins.bottom()) == (4, 4)


class TestPreviewNumberColour:
    """W5 (spec «числа предпросмотра SHALL иметь контраст не ниже текста
    содержимого экрана»): the inert preview cells are disabled widgets, so Qt
    paints them in the system disabled grey — the popup sheet must pin the
    number colour to the fg.primary token for both themes."""

    def test_disabled_cells_use_the_primary_foreground_token(self):
        tokens = load_tokens(tokens_file_path())
        for theme in ("light", "dark"):
            sheet = compile_popup_qss(tokens, theme)
            match = re.search(
                r"GameCalendarCell:disabled\s*\{[^}]*color:\s*([^;]+);", sheet
            )
            assert match, f"в теме {theme} числам предпросмотра не задан токен цвета"
            assert match.group(1).strip() == tokens["color.fg.primary"][theme]


class TestFooterOneRow:
    """W4 clause this package keeps intact (spec «Кнопки мастера — одна
    строка, шаг прижат к тексту», renamed in NRI-0018 only in its second
    half): «Отменить» and the «Назад/Далее/Применить» group share one row of
    one layout parent, the dismissal sitting at the opposite edge from the
    group — it must stop reading as the preview panel's button."""

    async def test_cancel_and_navigation_group_share_one_row(self, async_session, qtbot):
        dlg = await _shown_at_audit_size(qtbot, _vm(async_session))
        row = dlg._footer.layout()
        buttons = (
            dlg._cancel_button,
            dlg._back_button,
            dlg._next_button,
            dlg._apply_button,
        )
        for button in buttons:
            assert row.indexOf(button) >= 0  # one layout parent
        tallest = max(button.height() for button in buttons)
        first = _centre_y(dlg._cancel_button, dlg)
        for button in buttons:  # all on one line
            assert abs(_centre_y(button, dlg) - first) <= tallest
        # «Отменить» — от противного края содержательной группы (W4: right by
        # the preview it read as the preview's own button).
        assert dlg._cancel_button.x() + dlg._cancel_button.width() <= dlg._back_button.x()
        assert dlg._back_button.x() <= dlg._next_button.x() <= dlg._apply_button.x()


class TestStepContentOnTheLeftBorder:
    """NRI-0018 Д7 revises the second clause of W4 (spec RENAMED to «Кнопки
    мастера — одна строка, шаг прижат к тексту»): the choice step's radios
    stand on the common LEFT BORDER of the step's text — the indicator slices
    of «Стандартный» and «Кастомный» coincide and start at the left edge of
    the title and the hint, no switch centers itself.  The one-row button
    clause of the same spec (TestFooterOneRow above) and the toggled wiring
    (TestRadioChoiceThroughAccessibility below) stay exactly as they were."""

    @staticmethod
    def _indicator_left_in(widget, relative_to) -> int:
        """x of the indicator's left edge in ``relative_to`` coordinates —
        the visibly meaningful slice (the widget rect stretches to the
        column, NRI-0018 Д7)."""
        option = QStyleOptionButton()
        widget.initStyleOption(option)
        box = widget.style().subElementRect(
            QStyle.SubElement.SE_RadioButtonIndicator, option, widget
        )
        return widget.mapTo(relative_to, QPoint(box.left(), 0)).x()

    async def test_radios_share_the_step_texts_left_border(self, async_session, qtbot):
        dlg = await _shown_at_audit_size(qtbot, _vm(async_session))
        page = dlg._pages[STEP_CHOICE]
        labels = page.findChildren(QLabel)
        title_lbl = next(
            lbl for lbl in labels if lbl.property("uiRole") == "title"
        )
        kind_hint = next(
            lbl for lbl in labels if lbl.property("uiRole") == "hint"
        )

        border = title_lbl.mapTo(page, QPoint(0, 0)).x()
        assert kind_hint.mapTo(page, QPoint(0, 0)).x() == border  # spec baseline
        for radio in (dlg._standard_radio, dlg._custom_radio):
            edge = self._indicator_left_in(radio, page)
            # The old W4 AlignHCenter parked these at (page − width)/2 — at
            # the audit column width that is far outside this tolerance.
            assert abs(edge - border) <= 4, radio.text()
        assert self._indicator_left_in(
            dlg._standard_radio, page
        ) == self._indicator_left_in(dlg._custom_radio, page), (
            "переключатели разной ширины не делят один вертикальный срез"
        )

    def test_the_wizard_source_kept_no_step_centering(self):
        # «поштучное центрирование отдельных контролов SHALL отсутствовать»:
        # pinned at the source, not just on the two radios of the choice page.
        source = Path(calendar_wizard.__file__).read_text(encoding="utf-8")
        assert "AlignHCenter" not in source


class TestLeftColumnSizedByContent:
    """NRI-0018 Д7 (spec «Левая колонка мастера широка ровно по содержимому»):
    the old fixed 3:2 share is gone — the column is as wide as its widest
    natural content rounded UP to the ui-layout-grid step of 40 and not more
    than the cap; the leftover belongs to the preview.  A step-round width
    with less than a step of slack left over is what «справа от шага нет
    широкой мёртвой зоны» measures offscreen."""

    async def test_column_is_natural_content_climbed_to_the_step(
        self, async_session, qtbot
    ):
        dlg = _dialog(qtbot, _vm(async_session))
        dlg.show()
        QApplication.processEvents()

        column = dlg._step_column.width()
        # The left column's widest natural content: the step stack (the
        # QStackedWidget hint is the maximum over ALL pages) or the one-row
        # buttons — plus the column's own insets, which otherwise let the
        # rounding eat the padding off the content's room.
        col_margins = dlg._step_column.layout().contentsMargins()
        natural = (
            max(
                dlg._stack.sizeHint().width(),
                dlg._footer.sizeHint().width(),
            )
            + col_margins.left()
            + col_margins.right()
        )
        # Spec formula, spelled out once more here: ceiling to the step of
        # 40, the cap ~520 as the ceiling on the column's reach.
        assert column == min(-(-natural // WIDTH_STEP) * WIDTH_STEP,
                             STEP_COLUMN_MAX_WIDTH)
        assert column % WIDTH_STEP == 0
        # No dead zone below the cap: the slack left after the content is
        # strictly less than one step of the scale.
        assert column - natural < WIDTH_STEP

    async def test_the_wide_window_gives_the_leftover_to_the_preview(
        self, async_session, qtbot
    ):
        dlg = await _shown_at_audit_size(qtbot, _vm(async_session))
        # A fixed content column: the width the audit screen added belongs to
        # the preview panel, not to a share-proportional growth of the steps.
        # Since nri-0024 task 3.1 the content lives in the sheet's scrolling
        # body, so the sums read the BODY — the sheet's own chrome (header
        # row, scroll frame) stands above it.  This probe DIRECTLY resizes the
        # sheet past its frozen content width (the growth rule bypassed): even
        # a deliberately wide sheet still hands the leftover to the preview,
        # never to the step column.
        assert dlg._step_column.width() < dlg._body.width() // 2
        leftover_bound = (
            dlg._body.width()
            - dlg._step_column.width()
            - 2 * dlg._body.layout().contentsMargins().right()
            - WIDTH_STEP
        )
        assert dlg._preview.width() > leftover_bound


class TestPreviewFitsAtTheWindowMinimum:
    """NRI-0018 Д7 (spec scenario «Предпросмотр не сжат»): at the RECOUNTED
    minimum the step column has not eaten the preview's own needed width —
    the whole grid, day-name header to the last numeric column, stands inside
    the panel (the 3:2 share used to leave it a clipped 40 %).  Since
    nri-0024 task 3.1 the floor belongs to the sheet's scrolling BODY: the
    sheet itself may shrink with the window (the scroll takes the rest), but
    the body is never squeezed below the compact floor, and at that floor
    the grid still stands whole."""

    async def test_the_minimum_covers_the_new_column_sum(self, async_session, qtbot):
        dlg = _dialog(qtbot, _vm(async_session))
        body = dlg._body
        content = (
            dlg._step_column.minimumWidth()
            + dlg._preview.minimumSizeHint().width()
        )
        assert body.minimumWidth() >= content  # «минимум покрывает колонку+сетку»
        assert body.minimumWidth() % WIDTH_STEP == 0  # never leaves the scale
        # ...and the climb stops at the ceiling of that sum with the window's
        # own chrome — one step taller than the honest sum would already be
        # «больше прежнего без необходимости».
        root = body.layout()
        style_spacing = dlg.style().pixelMetric(QStyle.PM_LayoutHorizontalSpacing)
        spacing = root.spacing() if root.spacing() >= 0 else style_spacing
        chrome = (
            root.contentsMargins().left()
            + root.contentsMargins().right()
            + spacing
        )
        assert content + chrome <= body.minimumWidth() < content + chrome + WIDTH_STEP
        # the height of the body minimum is not part of the width scale
        assert body.minimumHeight() == 620
        # task 3.1: the SHEET no longer carries that floor — it may shrink
        # with the window, and the body scroll answers what stops fitting.
        assert dlg.minimumHeight() < body.minimumHeight()

    async def test_the_grid_fits_whole_at_the_minimum(self, async_session, qtbot):
        dlg = _dialog(qtbot, _vm(async_session))
        await dlg.begin()
        dlg.show()
        # The body floor plus the sheet header — the sheet's own default:
        # the viewport fits the body exactly, so no scroll bar eats the
        # width either way.
        dlg.resize(dlg._body.minimumWidth(), dlg._default_sheet_height())
        QApplication.processEvents()

        grid = dlg._preview
        assert grid.width() >= grid.minimumSizeHint().width()
        cells = [cell for cell in grid.findChildren(GameCalendarCell) if cell.text()]
        assert cells
        rightmost = max(
            cell.mapTo(grid, QPoint(cell.width(), 0)).x() for cell in cells
        )
        assert rightmost <= grid.width()  # nothing clipped away from the panel


class TestSheetHeightIsCappedByTheContent:
    """Live audit F4 (docs/qa/2026-10-01-modal-sheets.md): on a tall host
    window the wizard body sat at the top while the footer rode the bottom,
    leaving a ~330 pt empty band between them.  The growth rule answers F4
    (task 3.1): the sheet's height is the window-following value CAPPED at
    the content fit — a taller window buys no empty band, a shorter one
    shrinks the sheet to the window (min-height floor included), and only
    below the content floor does the body scroll take over.

    Live audit 2026-10-06 tightened the cap: the content fit is the number
    frozen once at construction (``_frozen_default_height``), not a live
    re-read — under the body's ``setWidgetResizable`` scroll area the live
    estimate chased its own geometry («height → hint → height») and a tall
    host landed the sheet at exactly «host − inset».  The cap is absolute:
    whatever the theme's font metrics do, the compact default stays compact.
    """

    def _on_host(self, qtbot, async_session, host_size):
        host = QWidget()
        qtbot.addWidget(host)
        host.resize(*host_size)
        dlg = CalendarWizardDialog(_vm(async_session), parent=host)
        qtbot.addWidget(dlg)
        return host, dlg

    async def test_a_tall_window_never_stretches_the_sheet_past_the_content(
        self, async_session, qtbot
    ):
        host, dlg = self._on_host(qtbot, async_session, (2560, 1400))
        await dlg.begin()
        # The cap is the height frozen at construction — the sheet opened at
        # the content fit, not at the window (the F4 band had nowhere to
        # appear), and the frozen field, not a re-warmable estimate, is what
        # the growth rule applied.
        assert dlg.height() == dlg._frozen_default_height
        # The absolute pin: a content-fit default on the frozen floor stays
        # compact at any host height — the old live inflation climbed toward
        # «host − inset» (here 1360), a compact default cannot pass 700.
        assert dlg._frozen_default_height <= 700
        assert dlg.height() < host.height()
        # …and nothing to scroll at that size (the sheet never outgrows
        # what the body can show).
        dlg.show()
        QApplication.processEvents()
        assert dlg._body_scroll.verticalScrollBar().maximum() == 0
        dlg.close()

    async def test_the_grid_keeps_its_natural_height_under_column_slack(
        self, async_session, qtbot
    ):
        """Live audit 2026-10-06, second half: the unfrozen sheet's surplus
        height landed in the preview — vertically growable, the grid spread
        its week rows ~30 → ~55 px.  The wizard's seat pins the grid's
        vertical to its live sizeHint, so the slack that EVER reaches the
        right column (an oversized sheet included — a direct resize bypasses
        the frozen growth rule) belongs to the trailing stretch, never to
        the rows."""
        host, dlg = self._on_host(qtbot, async_session, (2560, 1400))
        await dlg.begin()
        # The seat's policy pin (the calendar_grid class stays untouched —
        # the popups keep their native, unpinned seat).
        policy = dlg._preview.sizePolicy()
        assert policy.verticalPolicy() == QSizePolicy.Policy.Fixed
        assert policy.horizontalPolicy() == QSizePolicy.Policy.Preferred  # width still takes the leftover

        natural = dlg._preview.sizeHint().height()
        # Show first (the showEvent re-fit lands the sheet on its frozen cap),
        # then push the sheet far above its content: the right column now
        # shows more height than the grid asked for.
        dlg.show()
        QApplication.processEvents()
        dlg.resize(dlg.width(), 1200)
        QApplication.processEvents()
        # The body really got the slack (the slack exists; the grid declines it).
        assert dlg._body.height() > dlg._body.sizeHint().height()
        assert dlg._preview.height() == dlg._preview.sizeHint().height()
        assert dlg._preview.sizeHint().height() == natural  # rows not swollen
        cells = [c for c in dlg._preview.findChildren(GameCalendarCell) if c.text()]
        assert cells
        assert max(cell.height() for cell in cells) <= natural
        dlg.close()

    async def test_a_short_window_shrinks_the_sheet_floor_and_all(
        self, async_session, qtbot
    ):
        host, dlg = self._on_host(qtbot, async_session, (1200, 420))
        await dlg.begin()
        # Window − inset while that stays above the usability floor…
        assert dlg.height() == 420 - CalendarWizardDialog.HEIGHT_INSET
        # …the filter keeps tracking the host live (both widgets shown —
        # a hidden one gets no Resize events to filter)…
        host.show()
        dlg.show()
        QApplication.processEvents()
        assert dlg.height() == 420 - CalendarWizardDialog.HEIGHT_INSET
        host.resize(1200, 300)
        QApplication.processEvents()
        # …down to the floor, the sheet never shrinking below it.
        assert dlg.height() == CalendarWizardDialog.MIN_SHEET_HEIGHT
        # done() on the way out uninstalls the growth filter again.
        dlg.close()


class TestSheetWidthIsCappedByTheContent:
    """Owner ruling 2026-10-06 (retires the nri-0024 task-3.1 «широкий контент
    — на всю ширину главного окна» law; the calendar-wizard spec line is
    amended by the next stage): on a wide host the sheet is a compact block
    sized by its own content, not a strip across the screen.  The width
    freezes once at construction exactly like the height: the body's content
    formula — fixed step column + the preview at its NATURAL width (the warmed
    sizeHint, not the minimum) + the root layout's chrome — climbed to the 40
    step, so the frozen number itself stays on the width scale.  The narrowing
    task 3.1 pinned stays: a host narrower than the frozen number narrows the
    sheet back (never wider than its parent), the body keeps its own floor and
    the horizontal scroll answers the squeeze.
    """

    def _on_host(self, qtbot, async_session, host_size):
        host = QWidget()
        qtbot.addWidget(host)
        host.resize(*host_size)
        dlg = CalendarWizardDialog(_vm(async_session), parent=host)
        qtbot.addWidget(dlg)
        return host, dlg

    async def test_a_wide_window_never_stretches_the_sheet_past_the_content(
        self, async_session, qtbot
    ):
        host, dlg = self._on_host(qtbot, async_session, (2560, 1400))
        await dlg.begin()
        # The sheet opened at its content's own number, not at the window:
        # the growth rule applied the frozen width, not a host-width read.
        assert dlg.width() == dlg._frozen_default_width
        # The absolute pin against the retired full-width law — the twin of
        # the height's «≤ 700»: whatever the host and the theme's metrics do,
        # the content-fit sheet on this scale cannot cross 1100.  The margin
        # over the old 1000 is deliberate (live audit 2026-10-06 follow-up):
        # offscreen the frozen width is 880, live metrics land it at
        # ~1000–1020 (the formula now carries a scroll bar's extent), and the
        # pin needs slack past the live number to stay a cap, not a hairline.
        assert dlg._frozen_default_width <= 1100
        assert dlg.width() < host.width()
        # the frozen number itself rides the 40 step (квантование сохранено)…
        assert dlg._frozen_default_width % WIDTH_STEP == 0
        # …and it IS the body's content formula, not a new magic number:
        # step column at its fixed width + preview's natural width + chrome
        # + the seat of the body's vertical scroll bar (the live bar must
        # never force a horizontal one at the frozen width).
        root = dlg._body.layout()
        style_spacing = dlg.style().pixelMetric(QStyle.PM_LayoutHorizontalSpacing)
        spacing = root.spacing() if root.spacing() >= 0 else style_spacing
        chrome = (
            root.contentsMargins().left()
            + root.contentsMargins().right()
            + spacing
        )
        extent = dlg.style().pixelMetric(QStyle.PM_ScrollBarExtent)
        assert dlg._frozen_default_width == ceil_to_width_step(
            dlg._step_column.maximumWidth()
            + dlg._preview.sizeHint().width()
            + chrome
            + extent
        )
        # The grid is seated on its content-width column and takes the
        # leftover the frozen step column does not use (Д7: «излишек —
        # предпросмотру»), so it legitimately sits wider than its own
        # sizeHint; the guard is that it stays inside its own column and
        # does not shrink below its natural width.  The horizontal scrollbar
        # must stay silent (asserted below).
        dlg.show()
        QApplication.processEvents()
        column = dlg.width() - dlg._step_column.maximumWidth() - chrome
        assert dlg._preview.width() <= column
        assert dlg._preview.width() >= dlg._preview.sizeHint().width()
        # and the compact block still shows its whole body — no scroll needed.
        assert dlg._body_scroll.verticalScrollBar().maximum() == 0
        assert dlg._body_scroll.horizontalScrollBar().maximum() == 0
        dlg.close()

    async def test_a_narrower_host_still_narrows_the_sheet_and_the_scroll_answers(
        self, async_session, qtbot
    ):
        # The narrowing behavior is preserved as it stood before the freeze
        # (measured, not assumed): below the frozen width the sheet rides the
        # host — it is the BODY that never squeezes under its own floor.
        host, dlg = self._on_host(qtbot, async_session, (700, 1400))
        await dlg.begin()
        assert dlg.width() == 700 < dlg._frozen_default_width
        dlg.show()
        QApplication.processEvents()
        # what stops fitting answers horizontally, the body floor intact.
        assert dlg._body.width() >= dlg._body.minimumWidth()
        assert dlg._body_scroll.horizontalScrollBar().maximum() > 0
        dlg.close()


class TestFrozenNumbersCarryTheScrollBarSeat:
    """Live audit 2026-10-06 follow-up: the header DRAWS 42 pt live while its
    sizeHint says 41, and the exact hint sums froze the sheet ~1 pt short — a
    ~13.5 pt vertical bar stood permanently over a fully visible content and
    then ate into the frozen width until the horizontal bar joined (both bars
    visible, nothing to scroll).  Both frozen numbers now pay for one scroll
    bar's seat (PM_ScrollBarExtent): at live metrics neither bar appears at
    all, and at a genuine squeeze a vertical bar never forces a horizontal one
    at the frozen width.  The margin is a constructor-time number like the
    freeze itself — repeated showEvents and host Resizes only ride the frozen
    cap down, they can never move it."""

    def _on_host(self, qtbot, async_session, host_size):
        host = QWidget()
        qtbot.addWidget(host)
        host.resize(*host_size)
        dlg = CalendarWizardDialog(_vm(async_session), parent=host)
        qtbot.addWidget(dlg)
        return host, dlg

    async def test_first_show_on_a_wide_host_needs_no_scroll_at_all(
        self, async_session, qtbot
    ):
        host, dlg = self._on_host(qtbot, async_session, (2560, 1400))
        await dlg.begin()
        # The standard «Выбор типа» step — the screen the live audit walked.
        assert dlg._stack.currentWidget() is dlg._pages[STEP_CHOICE]
        dlg.show()
        QApplication.processEvents()
        body_scroll = dlg._body_scroll
        assert body_scroll.verticalScrollBar().maximum() == 0
        assert body_scroll.horizontalScrollBar().maximum() == 0
        dlg.close()

    async def test_both_frozen_numbers_hold_the_bar_seat(
        self, async_session, qtbot
    ):
        host, dlg = self._on_host(qtbot, async_session, (2560, 1400))
        await dlg.begin()
        extent = dlg.style().pixelMetric(QStyle.PM_ScrollBarExtent)
        assert extent > 0  # the metric answers on every platform's style
        # Height: the frozen cap is the body floor plus the header hint plus
        # a whole bar's extent on top — the live header may draw a pt or two
        # taller than its hint, but not a bar's width taller, so the vertical
        # bar has no content left to appear for.
        assert dlg._frozen_default_height >= (
            dlg._body.minimumHeight()
            + dlg.header.sizeHint().height()
            + extent
        )
        # Width: the frozen number covers the raw content sum (before its own
        # 40-step climb) plus the bar's seat, so the viewport — the sheet
        # minus a vertical bar, if one ever shows — still fits the content
        # with the root layout's chrome, right margin included.
        root = dlg._body.layout()
        style_spacing = dlg.style().pixelMetric(QStyle.PM_LayoutHorizontalSpacing)
        spacing = root.spacing() if root.spacing() >= 0 else style_spacing
        chrome = (
            root.contentsMargins().left()
            + root.contentsMargins().right()
            + spacing
        )
        assert dlg._frozen_default_width >= (
            dlg._step_column.maximumWidth()
            + dlg._preview.sizeHint().width()
            + chrome
            + extent
        )
        dlg.close()

    async def test_the_frozen_cap_does_not_spread_across_reshow_and_resize(
        self, async_session, qtbot
    ):
        """The margin may not turn the freeze into a moving target: hide and
        show again, resize the host both ways — the cap stays the constructor
        number and a wider host never pushes the sheet past it."""
        host, dlg = self._on_host(qtbot, async_session, (2560, 1400))
        await dlg.begin()
        height, width = dlg._frozen_default_height, dlg._frozen_default_width
        dlg.show()
        QApplication.processEvents()
        dlg.hide()
        host.resize(1400, 900)
        dlg.show()
        QApplication.processEvents()
        assert (dlg._frozen_default_height, dlg._frozen_default_width) == (
            height,
            width,
        )
        assert (dlg.height(), dlg.width()) == (min(height, 900 - dlg.HEIGHT_INSET), width)
        host.resize(2560, 1400)
        QApplication.processEvents()
        assert (dlg.height(), dlg.width()) == (height, width)
        dlg.close()


class TestRadioChoiceThroughAccessibility:
    """W2 (spec «Выбор пресета работает через доступность»): the radio's AX
    action «Toggle» flips the check mark through setChecked — the «clicked»
    handler never fired (the live debug insert saw no choose_kind call), the
    choice now hangs on «toggled» with the existing blockSignals contour of
    _render guarding the recursion."""

    def _spy_vm(self, async_session):
        vm = _vm(async_session)
        calls: list[str] = []
        original = vm.choose_kind

        def counting(kind: str) -> None:
            calls.append(kind)
            original(kind)

        vm.choose_kind = counting
        return vm, calls

    async def test_ax_toggle_of_custom_moves_the_model_exactly_once(
        self, async_session, qtbot
    ):
        vm, calls = self._spy_vm(async_session)
        dlg = _dialog(qtbot, vm)
        await dlg.begin()
        dlg.show()
        QApplication.processEvents()
        assert vm.state.kind == KIND_STANDARD

        iface = QAccessible.queryAccessibleInterface(dlg._custom_radio)
        assert iface is not None
        actions = iface.actionInterface()
        assert "Toggle" in actions.actionNames()  # the radio's AX press channel
        actions.doAction("Toggle")

        assert calls == [KIND_CUSTOM]  # exactly one intent per activation
        assert vm.state.kind == KIND_CUSTOM
        assert dlg._custom_radio.isChecked() and not dlg._standard_radio.isChecked()
        assert dlg._next_button.isEnabled()  # navigation reflects the choice

        actions.doAction("Toggle")  # already the choice: another press changes nothing
        assert calls == [KIND_CUSTOM]

    async def test_mouse_click_does_not_double_the_choice(self, async_session, qtbot):
        vm, calls = self._spy_vm(async_session)
        dlg = _dialog(qtbot, vm)
        await dlg.begin()

        dlg._custom_radio.click()
        assert calls == [KIND_CUSTOM]
        dlg._standard_radio.click()
        assert calls == [KIND_CUSTOM, KIND_STANDARD]
        dlg._standard_radio.click()  # re-clicking the checked radio toggles nothing
        assert calls == [KIND_CUSTOM, KIND_STANDARD]
        assert vm.state.kind == KIND_STANDARD


# ═════════ live audit 2026-10-05 — короткий шаг не держит мёртвую полосу ═════


def _top_in(widget, relative_to) -> int:
    """y of the widget's top edge in ``relative_to`` coordinates."""
    return widget.mapTo(relative_to, QPoint(0, 0)).y()


def _content_bottom_in(page, relative_to) -> int:
    """Lowest visible point of the step's own widgets in ``relative_to``
    coordinates.  Only the widgets count: a spacer is not content — the band it
    used to leave between the fields and the footer is exactly what these tests
    measure away."""
    leaves = [
        widget
        for widget in page.findChildren(QWidget)
        if widget.isVisible() and widget.height() > 0
        and not widget.findChildren(QWidget)
    ]
    assert leaves, f"{page}: шаг без видимого содержимого — мерить нечего"
    return max(
        widget.mapTo(relative_to, QPoint(widget.width(), widget.height())).y()
        for widget in leaves
    )


class TestShortStepsAreCompact:
    """Live audit 2026-10-05: the short steps («Выбор типа», «Сутки»,
    «Предпросмотр») held the whole body's height — the content was pinned to the
    top while the footer rode the bottom of the sheet across a band of empty
    canvas.  Now a compact step is as tall as its own content and the column's
    slack parks BELOW the footer; the scroll steps («Неделя», «Месяцы»,
    «Вставные дни») keep the stretch — there the list owns the vertical, and on
    «Отчёт» the table does.  The sheet's height cap and the body's 620 floor
    (WIZARD_MIN_HEIGHT) are untouched: the dead band disappears, the sheet does
    not shrink, and «Лист может оставаться высоким» stays true.

    Every threshold is counted in ROWS of the step's own content, never in raw
    pixels — the metrics move with the theme's font while the bands do not.
    """

    def test_the_compact_vocabulary_names_exactly_the_short_screens(self):
        # The set is the one switch behind the per-step stretch (a new step must
        # be placed in one of the two buckets on purpose, never by accident).
        assert COMPACT_STEPS == {STEP_CHOICE, STEP_DAY, STEP_PREVIEW}

    @staticmethod
    async def _advance(dlg: CalendarWizardDialog, target: str) -> None:
        """Stand on ``target`` on the untouched custom defaults.  The package's
        ``_walk_to`` is a one-shot from the choice screen (it re-picks the kind
        first); these tests visit several steps of one walk in a row, so this
        one only ever presses «Далее»."""
        if dlg._vm.state.step == STEP_CHOICE:
            dlg._custom_radio.click()
        while dlg._vm.state.step != target:
            dlg._next_button.click()
            await dlg.wait_idle()
        QApplication.processEvents()

    async def test_the_footer_follows_the_choice_step_content(self, async_session, qtbot):
        dlg = await _shown_at_audit_size(qtbot, _vm(async_session))
        page = dlg._pages[STEP_CHOICE]
        row = dlg._custom_radio.sizeHint().height()

        gap = _top_in(dlg._footer, dlg) - _content_bottom_in(page, dlg)
        assert 0 <= gap <= 3 * row, (
            f"между последней строкой шага и футером {gap} pt при строке {row} pt — "
            "футер обязан идти сразу за контентом"
        )
        # The very slack moved below the buttons: the sheet stays as tall as the
        # body's floor promises, the empty canvas is under the footer.
        below = (
            dlg._body.height() - _top_in(dlg._footer, dlg._body) - dlg._footer.height()
        )
        assert below >= 3 * row, f"под футером осталось лишь {below} pt пустого холста"

    async def test_the_other_short_steps_carry_their_footer_too(
        self, async_session, qtbot
    ):
        dlg = await _shown_at_audit_size(qtbot, _vm(async_session))
        for target, ruler in (
            (STEP_DAY, dlg._day_hours_spin),
            (STEP_PREVIEW, dlg._summary_label),
        ):
            await self._advance(dlg, target)
            row = ruler.sizeHint().height()
            gap = (
                _top_in(dlg._footer, dlg)
                - _content_bottom_in(dlg._pages[target], dlg)
            )
            assert 0 <= gap <= 3 * row, f"{target}: {gap} pt при строке {row} pt"
            # The strip under the footer, not the step's own rows, is what holds
            # the column's height here — otherwise the fields would merely be
            # spread apart across the same dead band.
            parking = dlg._steps_layout.itemAt(dlg._parking_index).geometry().height()
            assert parking >= 3 * row, f"{target}: под футером лишь {parking} pt"

    async def test_the_scroll_steps_keep_their_list_stretched(
        self, async_session, qtbot
    ):
        dlg = await _shown_at_audit_size(qtbot, _vm(async_session))
        for target in (STEP_WEEK, STEP_MONTHS, STEP_INTERCALARY):
            await self._advance(dlg, target)
            # The stack eats the column down to the footer — nothing parks under
            # it, the vertical belongs to the step's own scroll rows.
            parking = dlg._steps_layout.itemAt(dlg._parking_index).geometry().height()
            assert parking == 0, f"{target}: под футером припарковалось {parking} pt"
            page = dlg._pages[target]
            assert dlg._stack.height() >= 2 * page.sizeHint().height(), target
            if target == STEP_WEEK:
                scroll = page.findChild(QScrollArea)
                row = dlg._week_fields[0].sizeHint().height()
                assert scroll.height() >= 8 * row, (
                    f"список недельных дней взял лишь {scroll.height()} pt "
                    f"при строке {row} pt"
                )
