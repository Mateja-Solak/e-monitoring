from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from db.engine import make_engine, make_session_factory
from db.failover_pairs import create_failover_pair, list_failover_pairs
from db.models import Device, FailoverPair, FailoverState, Interface
from ui.failover_pairs_screen import FailoverPairsScreen


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    yield instance


@pytest.fixture
def session_factory(tmp_path: Path):
    engine = make_engine(tmp_path / "emonitoring.db")
    return make_session_factory(engine)


def _seed_pair(session_factory, state: FailoverState = FailoverState.NORMAL) -> int:
    with session_factory() as session:
        device = Device(host="10.0.0.1", hostname="R1")
        primary = Interface(name="GigabitEthernet1")
        secondary = Interface(name="GigabitEthernet2")
        device.interfaces.extend([primary, secondary])
        session.add(device)
        session.commit()

        pair = create_failover_pair(
            session,
            device_id=device.id,
            primary_interface_id=primary.id,
            secondary_interface_id=secondary.id,
        )
        pair.state = state
        session.commit()
        return pair.id


def _make_screen(session_factory, request_manual_failback=None, on_pairs_changed=None):
    return FailoverPairsScreen(
        session_factory,
        request_manual_failback or MagicMock(return_value=True),
        on_pairs_changed=on_pairs_changed,
    )


def test_screen_lists_existing_pairs_with_state_and_timestamp(app, session_factory):
    _seed_pair(session_factory)

    screen = _make_screen(session_factory)

    assert screen.table.rowCount() == 1
    assert screen.table.item(0, 0).text() == "R1"
    assert screen.table.item(0, 1).text() == "GigabitEthernet1"
    assert screen.table.item(0, 2).text() == "GigabitEthernet2"
    assert screen.table.item(0, 5).text() == "Normalno"
    assert screen.table.item(0, 6).text() != ""


def test_add_pair_refreshes_table_and_notifies_caller(app, session_factory):
    with session_factory() as session:
        device = Device(host="10.0.0.1", hostname="R1")
        device.interfaces.extend(
            [Interface(name="GigabitEthernet1"), Interface(name="GigabitEthernet2")]
        )
        session.add(device)
        session.commit()

    on_pairs_changed = MagicMock()
    screen = _make_screen(session_factory, on_pairs_changed=on_pairs_changed)
    assert screen.table.rowCount() == 0

    with patch("ui.failover_pairs_screen.FailoverPairDialog") as dialog_cls:
        dialog_cls.return_value.exec.return_value = dialog_cls.DialogCode.Accepted
        with session_factory() as session:
            device = session.query(Device).one()
            primary, secondary = device.interfaces
            create_failover_pair(
                session,
                device_id=device.id,
                primary_interface_id=primary.id,
                secondary_interface_id=secondary.id,
            )
        screen._on_add()

    assert screen.table.rowCount() == 1
    on_pairs_changed.assert_called_once()


def test_delete_without_selection_shows_message(app, session_factory):
    _seed_pair(session_factory)
    screen = _make_screen(session_factory)

    with patch("PySide6.QtWidgets.QMessageBox.information") as info:
        screen._on_delete()
        info.assert_called_once()


def test_delete_removes_selected_pair_and_notifies_caller(app, session_factory):
    _seed_pair(session_factory)
    on_pairs_changed = MagicMock()
    screen = _make_screen(session_factory, on_pairs_changed=on_pairs_changed)
    screen.table.setCurrentCell(0, 0)

    with patch("PySide6.QtWidgets.QMessageBox.question") as question:
        question.return_value = QMessageBox.StandardButton.Yes
        screen._on_delete()

    assert screen.table.rowCount() == 0
    on_pairs_changed.assert_called_once()
    with session_factory() as session:
        assert list_failover_pairs(session) == []


def test_edit_without_selection_shows_message(app, session_factory):
    _seed_pair(session_factory)
    screen = _make_screen(session_factory)

    with patch("PySide6.QtWidgets.QMessageBox.information") as info:
        screen._on_edit()
        info.assert_called_once()


def test_failback_button_disabled_without_selection(app, session_factory):
    _seed_pair(session_factory, state=FailoverState.RECOVERING)
    screen = _make_screen(session_factory)

    assert screen.failback_button.isEnabled() is False


def test_failback_button_enabled_only_when_recovering(app, session_factory):
    _seed_pair(session_factory, state=FailoverState.FAILED_OVER)
    screen = _make_screen(session_factory)
    screen.table.setCurrentCell(0, 0)

    assert screen.failback_button.isEnabled() is False


def test_failback_button_enabled_when_recovering(app, session_factory):
    _seed_pair(session_factory, state=FailoverState.RECOVERING)
    screen = _make_screen(session_factory)
    screen.table.setCurrentCell(0, 0)

    assert screen.failback_button.isEnabled() is True


def test_manual_failback_requires_confirmation_before_calling_back(app, session_factory):
    pair_id = _seed_pair(session_factory, state=FailoverState.RECOVERING)
    request_manual_failback = MagicMock(return_value=True)
    screen = _make_screen(session_factory, request_manual_failback=request_manual_failback)
    screen.table.setCurrentCell(0, 0)

    with patch("PySide6.QtWidgets.QMessageBox.question") as question:
        question.return_value = QMessageBox.StandardButton.No
        screen._on_manual_failback()
        question.assert_called_once()

    request_manual_failback.assert_not_called()


def test_manual_failback_confirmed_calls_back_with_pair_id(app, session_factory):
    pair_id = _seed_pair(session_factory, state=FailoverState.RECOVERING)
    request_manual_failback = MagicMock(return_value=True)
    screen = _make_screen(session_factory, request_manual_failback=request_manual_failback)
    screen.table.setCurrentCell(0, 0)

    with patch("PySide6.QtWidgets.QMessageBox.question") as question:
        question.return_value = QMessageBox.StandardButton.Yes
        screen._on_manual_failback()

    request_manual_failback.assert_called_once_with(pair_id)


def test_screen_polls_status_periodically_while_open(app, session_factory):
    _seed_pair(session_factory)
    screen = _make_screen(session_factory)

    assert screen._refresh_timer.isActive() is True
    assert screen._refresh_timer.interval() == 3000


def test_closing_screen_stops_the_refresh_timer(app, session_factory):
    _seed_pair(session_factory)
    screen = _make_screen(session_factory)

    screen.close()

    assert screen._refresh_timer.isActive() is False


def test_refresh_preserves_selection_and_picks_up_new_state(app, session_factory):
    pair_id = _seed_pair(session_factory, state=FailoverState.FAILED_OVER)
    screen = _make_screen(session_factory)
    screen.table.setCurrentCell(0, 0)
    assert screen.failback_button.isEnabled() is False

    with session_factory() as session:
        pair = session.get(FailoverPair, pair_id)
        pair.state = FailoverState.RECOVERING
        session.commit()

    screen.refresh()

    assert screen.table.currentRow() == 0
    assert screen.table.item(0, 5).text() == "Oporavak (primarni ponovo up)"
    assert screen.failback_button.isEnabled() is True


def test_manual_failback_failure_shows_warning(app, session_factory):
    _seed_pair(session_factory, state=FailoverState.RECOVERING)
    request_manual_failback = MagicMock(return_value=False)
    screen = _make_screen(session_factory, request_manual_failback=request_manual_failback)
    screen.table.setCurrentCell(0, 0)

    with patch("PySide6.QtWidgets.QMessageBox.question") as question, patch(
        "PySide6.QtWidgets.QMessageBox.warning"
    ) as warning:
        question.return_value = QMessageBox.StandardButton.Yes
        screen._on_manual_failback()
        warning.assert_called_once()


def test_state_changed_at_is_shown_in_local_time(app, session_factory):
    """Regresija: state_changed_at je u bazi UTC, a prikazuje se lokalno (kao u logu)."""
    from datetime import datetime, timezone

    pair_id = _seed_pair(session_factory)
    utc = datetime(2026, 12, 10, 10, 3, 35, tzinfo=timezone.utc)
    with session_factory() as session:
        session.get(FailoverPair, pair_id).state_changed_at = utc
        session.commit()

    screen = _make_screen(session_factory)
    expected = utc.astimezone().strftime("%d.%m.%Y %H:%M:%S")
    assert screen.table.item(0, 6).text() == expected
