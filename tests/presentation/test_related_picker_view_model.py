"""RelatedPickerViewModel — the state half of the «Выберите <тип>» sheet.

PR-020 moved the binding picker's MultiSelection from the (unprojectable)
QListWidget onto this VM: row loading keeps the retired QListWidgetItem duck
(name falls back to ``str``, id to ``None``), a toggle flips exactly its own
row, the accessibility select ticks for good, and the commit walk stays in
the candidates' order — the retired dialog's apply_selection, verbatim.

NRI-0029 Д1 adds the sheet's search half: ``filterText`` stamps every row
with a ``visible`` flag (name substring, case-insensitive) and re-announces
through ``rowsChanged``, while the selection, the toggles and the commit keep
reading the FULL rows — a ticked candidate the filter hides still commits.
"""
from __future__ import annotations

from types import SimpleNamespace

from app.presentation.viewmodels.related_picker_view_model import (
    RelatedPickerViewModel,
)
from tests.presentation.qml_helpers import track


def _vm(*entities):
    vm = RelatedPickerViewModel()
    vm.load(list(entities))
    return vm


def _visible(vm) -> list[bool]:
    return [row["visible"] for row in vm.rows]


def test_load_maps_rows_to_label_id_and_empties_the_selection():
    vm = _vm(SimpleNamespace(id=1, name="Алиса"), SimpleNamespace(id=None, name="Борис"))
    assert vm.rows == [
        {"id": 1, "label": "Алиса", "visible": True},
        {"id": None, "label": "Борис", "visible": True},
    ]
    assert vm.selectedIndex == []


def test_load_falls_back_like_the_retired_list_item():
    class _NoName:
        id = 7

        def __str__(self) -> str:
            return "безымянный"

    vm = _vm(_NoName())
    assert vm.rows == [{"id": 7, "label": "безымянный", "visible": True}]


def test_toggle_flips_only_its_own_row():
    vm = _vm(SimpleNamespace(id=1, name="a"), SimpleNamespace(id=2, name="b"))
    vm.toggleRow(0)
    vm.toggleRow(1)
    assert vm.selectedIndex == [0, 1]
    vm.toggleRow(0)
    assert vm.selectedIndex == [1]


def test_toggle_out_of_range_is_a_noop():
    vm = _vm(SimpleNamespace(id=1, name="a"))
    vm.toggleRow(-1)
    vm.toggleRow(5)
    assert vm.selectedIndex == []


def test_select_ticks_for_good_and_ignores_repeats_and_ranks():
    vm = _vm(SimpleNamespace(id=1, name="a"), SimpleNamespace(id=2, name="b"))
    vm.selectRow(0)
    vm.selectRow(0)  # already ticked — silent (no double emit churn)
    vm.selectRow(-1)
    vm.selectRow(9)
    assert vm.selectedIndex == [0]


def test_selected_entities_walks_the_candidates_in_order():
    entities = [SimpleNamespace(id=10, name="a"), SimpleNamespace(id=20, name="b")]
    vm = _vm(*entities)
    assert vm.selected_entities(entities) == []
    vm.toggleRow(1)
    vm.selectRow(0)
    assert vm.selected_entities(entities) == [entities[0], entities[1]]
    # A candidate that left the available list is simply not in the walk.
    assert vm.selected_entities([entities[1]]) == [entities[1]]


# ── NRI-0029 Д1: the sheet's search filter ───────────────────────────────────


_GUILDERS = (
    SimpleNamespace(id=1, name="Гильдия воров"),
    SimpleNamespace(id=2, name="Гильдия лютниста"),
    SimpleNamespace(id=3, name="Лавка свечника"),
)


def test_substring_filter_marks_only_the_matching_rows_visible():
    """Spec «Подстрока фильтрует список»: the needle lives inside the name,
    every other candidate gets ``visible`` false — and stays in ``rows``."""
    vm = _vm(*_GUILDERS)
    vm.filterText = "гильд"
    assert _visible(vm) == [True, True, False]
    assert vm.filterText == "гильд"


def test_the_filter_ignores_case_on_both_sides():
    """Spec «Регистр не влияет»: «ГИЛЬД» filters exactly like «гильд», and a
    upper-cased needle matches a lower-cased name too."""
    upper = _vm(*_GUILDERS)
    upper.filterText = "ГИЛЬД"
    lower = _vm(*_GUILDERS)
    lower.filterText = "гильд"
    assert _visible(upper) == _visible(lower)

    quiet = _vm(SimpleNamespace(id=1, name="гильдия"))
    quiet.filterText = "ГИЛЬД"
    assert _visible(quiet) == [True]


def test_a_needle_matching_nobody_hides_every_row():
    """Spec «Нет совпадений — честная пустота»: the hint is the island's job,
    the VM's half is that every row reads invisible."""
    vm = _vm(*_GUILDERS)
    vm.filterText = "дракон"
    assert _visible(vm) == [False, False, False]


def test_clearing_the_filter_shows_everybody_again():
    """Spec «Сброс фильтра возвращает всех»."""
    vm = _vm(*_GUILDERS)
    vm.filterText = "гильд"
    vm.filterText = ""
    assert _visible(vm) == [True, True, True]


def test_the_filter_rereports_through_rows_changed_only_when_it_moves():
    """The QML list rebinds on ``rowsChanged``; the filter is announced
    through that one signal, and an unchanged text costs no rebind."""
    vm = _vm(*_GUILDERS)
    rows_emits = track(vm.rowsChanged)
    vm.filterText = "гильд"
    assert len(rows_emits) == 1
    vm.filterText = "гильд"
    assert len(rows_emits) == 1
    vm.filterText = ""
    assert len(rows_emits) == 2


def test_a_hidden_candidate_ticked_before_the_filter_still_commits():
    """Spec «Скрытые совпадением кандидаты доезжают до ОК»: the index stays
    an index into the full list, so the filter costs the choice nothing."""
    entities = list(_GUILDERS)
    vm = _vm(*entities)
    vm.toggleRow(2)  # «Лавка свечника» ticked while it is still visible
    vm.filterText = "гильд"
    assert _visible(vm)[2] is False
    assert vm.selectedIndex == [2]  # the tick survives its own hiding
    assert vm.selected_entities(entities) == [entities[2]]


def test_selections_accumulated_across_filter_changes_commit_in_order():
    """The filtered pick plus the earlier hidden tick, committed in candidate
    order exactly as an unfiltered multi-select would."""
    entities = list(_GUILDERS)
    vm = _vm(*entities)
    vm.toggleRow(2)
    vm.filterText = "гильд"
    vm.toggleRow(0)  # a visible candidate joins the choice
    assert vm.selectedIndex == [0, 2]
    assert vm.selected_entities(entities) == [entities[0], entities[2]]


def test_load_starts_clean_with_an_earlier_filter_honoured():
    """Reloading a VM empties the selection (the sheet's fresh start) but the
    filter text stays the caller's — the rows are stamped against it."""
    entities = list(_GUILDERS)
    vm = _vm(*entities)
    vm.filterText = "гильд"
    vm.toggleRow(0)
    vm.load(entities)
    assert vm.selectedIndex == []
    assert _visible(vm) == [True, True, False]
