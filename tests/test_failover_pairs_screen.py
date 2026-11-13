from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from db.engine import make_engine, make_session_factory
from db.failover_pairs import create_failover_pair, list_failover_pairs
from db.models import Device, Interface
from ui.failover_pairs_screen import FailoverPairsScreen


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    yield instance


@pytest.fixture
def session_factory(tmp_path: Path):
    engine = make_engine(tmp_path / "emonitoring.db")
    return make_session_factory(engine)


def _seed_pair(session_factory) -> int:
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
        return pair.id


def test_screen_lists_existing_pairs(app, session_factory):
    _seed_pair(session_factory)

    screen = FailoverPairsScreen(session_factory)

    assert screen.table.rowCount() == 1
    assert screen.table.item(0, 0).text() == "R1"
    assert screen.table.item(0, 1).text() == "GigabitEthernet1"
    assert screen.table.item(0, 2).text() == "GigabitEthernet2"


def test_add_pair_refreshes_table(app, session_factory):
    with session_factory() as session:
        device = Device(host="10.0.0.1", hostname="R1")
        device.interfaces.extend(
            [Interface(name="GigabitEthernet1"), Interface(name="GigabitEthernet2")]
        )
        session.add(device)
        session.commit()

    screen = FailoverPairsScreen(session_factory)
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


def test_delete_without_selection_shows_message(app, session_factory):
    _seed_pair(session_factory)
    screen = FailoverPairsScreen(session_factory)

    with patch("PySide6.QtWidgets.QMessageBox.information") as info:
        screen._on_delete()
        info.assert_called_once()


def test_delete_removes_selected_pair(app, session_factory):
    _seed_pair(session_factory)
    screen = FailoverPairsScreen(session_factory)
    screen.table.setCurrentCell(0, 0)

    with patch("PySide6.QtWidgets.QMessageBox.question") as question:
        question.return_value = QMessageBox.StandardButton.Yes
        screen._on_delete()

    assert screen.table.rowCount() == 0
    with session_factory() as session:
        assert list_failover_pairs(session) == []


def test_edit_without_selection_shows_message(app, session_factory):
    _seed_pair(session_factory)
    screen = FailoverPairsScreen(session_factory)

    with patch("PySide6.QtWidgets.QMessageBox.information") as info:
        screen._on_edit()
        info.assert_called_once()
