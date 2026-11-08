from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    yield instance


def test_window_has_three_panels_and_menus(app):
    window = MainWindow()

    assert window.device_list.count() == 0
    assert window.log_panel.toPlainText() == ""
    assert window.graph_area is not None

    menu_titles = [action.text() for action in window.menuBar().actions()]
    assert menu_titles == ["&Fajl", "&Prikaz", "&Pomoć"]


def test_status_bar_shows_device_count_and_polling_state(app):
    window = MainWindow()

    assert window.device_count_label.text() == "Uređaji: 0"
    assert window.polling_status_label.text() == "Polling: zaustavljen"

    window.set_device_count(5)
    window.set_polling_status(True)

    assert window.device_count_label.text() == "Uređaji: 5"
    assert window.polling_status_label.text() == "Polling: aktivan"
