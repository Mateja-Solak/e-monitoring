from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from db.devices import create_device
from db.engine import make_engine, make_session_factory
from ui.main_window import MainWindow


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    yield instance


@pytest.fixture
def session_factory(tmp_path: Path):
    engine = make_engine(tmp_path / "emonitoring.db")
    return make_session_factory(engine)


def test_window_has_three_panels_and_menus(app, session_factory):
    window = MainWindow(session_factory=session_factory)

    assert window.device_list.count() == 0
    assert window.log_panel.toPlainText() == ""
    assert window.graph_area is not None

    menu_titles = [action.text() for action in window.menuBar().actions()]
    assert menu_titles == ["&Fajl", "&Prikaz", "&Pomoć"]


def test_status_bar_shows_device_count_and_polling_state(app, session_factory):
    window = MainWindow(session_factory=session_factory)

    assert window.device_count_label.text() == "Uređaji: 0"
    assert window.polling_status_label.text() == "Polling: zaustavljen"

    window.set_device_count(5)
    window.set_polling_status(True)

    assert window.device_count_label.text() == "Uređaji: 5"
    assert window.polling_status_label.text() == "Polling: aktivan"


def test_refresh_device_list_loads_devices_from_db(app, session_factory):
    with session_factory() as session:
        create_device(session, host="10.0.0.1", hostname="R1")
        create_device(session, host="10.0.0.2", hostname="R2")

    window = MainWindow(session_factory=session_factory)

    assert window.device_list.count() == 2
    assert window.device_count_label.text() == "Uređaji: 2"


def test_add_device_refreshes_list(app, session_factory, monkeypatch):
    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: "master-lozinka")

    with patch("ui.main_window.DeviceDialog") as dialog_cls:
        dialog_cls.return_value.exec.return_value = dialog_cls.DialogCode.Accepted
        with session_factory() as session:
            create_device(session, host="10.0.0.5", hostname="R5")
        window._on_add_device()

    assert window.device_list.count() == 1


def test_add_device_without_master_password_does_not_open_dialog(app, session_factory, monkeypatch):
    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: None)

    with patch("ui.main_window.DeviceDialog") as dialog_cls:
        window._on_add_device()
        dialog_cls.assert_not_called()


def test_delete_device_without_selection_shows_message(app, session_factory):
    window = MainWindow(session_factory=session_factory)

    with patch("PySide6.QtWidgets.QMessageBox.information") as info:
        window._on_delete_device()
        info.assert_called_once()


def test_delete_device_removes_selected_row(app, session_factory):
    with session_factory() as session:
        create_device(session, host="10.0.0.9", hostname="R9")

    window = MainWindow(session_factory=session_factory)
    window.device_list.setCurrentRow(0)

    with patch("PySide6.QtWidgets.QMessageBox.question") as question:
        question.return_value = QMessageBox.StandardButton.Yes
        window._on_delete_device()

    assert window.device_list.count() == 0
