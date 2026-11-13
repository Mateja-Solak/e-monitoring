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


def test_delete_device_removes_selected_row(app, session_factory, monkeypatch):
    with session_factory() as session:
        create_device(session, host="10.0.0.9", hostname="R9")

    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: None)
    window.device_list.setCurrentRow(0)

    with patch("PySide6.QtWidgets.QMessageBox.question") as question:
        question.return_value = QMessageBox.StandardButton.Yes
        window._on_delete_device()

    assert window.device_list.count() == 0


def test_selecting_device_loads_detail_panel_from_db(app, session_factory, monkeypatch):
    with session_factory() as session:
        device = create_device(
            session, host="10.0.0.1", hostname="R1", vendor="Cisco", model="CSR1000V", os_version="17.3.5"
        )
        from db.interfaces import save_interfaces
        from drivers.base import Interface

        save_interfaces(
            session,
            device.id,
            [Interface(name="Gi1", admin_status="up", oper_status="up", ip_address="10.0.0.1", speed_mbps=1000)],
        )

    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: None)
    window.device_list.setCurrentRow(0)

    assert "Cisco" in window.detail_panel.info_label.text()
    assert window.detail_panel.table.rowCount() == 1
    assert window.detail_panel.table.item(0, 0).text() == "Gi1"


def test_deselecting_device_clears_detail_panel(app, session_factory, monkeypatch):
    with session_factory() as session:
        create_device(session, host="10.0.0.1", hostname="R1")

    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: None)
    window.device_list.setCurrentRow(0)
    window.device_list.setCurrentRow(-1)

    assert window.detail_panel.table.rowCount() == 0


def test_selecting_device_starts_polling_when_master_password_known(app, session_factory, monkeypatch):
    with session_factory() as session:
        create_device(session, host="10.0.0.1", hostname="R1")

    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: "master-lozinka")

    with patch("ui.main_window.PollingService") as service_cls:
        window.device_list.setCurrentRow(0)
        service_cls.assert_called_once()
        service_cls.return_value.start.assert_called_once()

    assert window.polling_status_label.text() == "Polling: aktivan"


def test_device_reachable_signal_updates_list_status_and_detail(app, session_factory, monkeypatch):
    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1")

    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: None)
    window.device_list.setCurrentRow(0)

    window._on_device_reachable(device.id)

    assert "Dostupan" in window.device_list.item(0).text()
    assert "Dostupan" in window.detail_panel.info_label.text()


def test_device_unreachable_signal_updates_status_and_logs_message(app, session_factory, monkeypatch):
    with session_factory() as session:
        create_device(session, host="10.0.0.1", hostname="R1")

    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: None)

    window._on_device_unreachable(1, "SSH: nedostupan")

    assert "Nedostupan" in window.device_list.item(0).text()
    assert "nedostupan" in window.log_panel.toPlainText().lower()


def test_polling_activity_signal_refreshes_selected_device_detail(app, session_factory, monkeypatch):
    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1")

    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: None)
    window.device_list.setCurrentRow(0)

    window._on_polling_activity(device.id, "Gi1", True, True)

    assert "Dostupan" in window.detail_panel.info_label.text()


def test_polling_activity_refreshes_graph_live_state_without_full_rebuild(
    app, session_factory, monkeypatch
):
    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1")

    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: None)

    with patch.object(window.graph_area, "update_live_state") as update_live_state, patch.object(
        window.graph_area, "load_topology"
    ) as load_topology:
        window._on_polling_activity(device.id, "Gi1", True, True)

        update_live_state.assert_called_once()
        load_topology.assert_not_called()


def test_rediscover_topology_without_devices_shows_message(app, session_factory):
    window = MainWindow(session_factory=session_factory)

    with patch.object(QMessageBox, "information") as info:
        window._on_rediscover_topology()
        info.assert_called_once()


def test_graph_node_click_selects_matching_device_in_list(app, session_factory, monkeypatch):
    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1")

    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: None)

    window._on_graph_device_selected(device.id)

    assert window._selected_device_id() == device.id


def test_open_failover_pairs_opens_screen(app, session_factory):
    window = MainWindow(session_factory=session_factory)

    with patch("ui.main_window.FailoverPairsScreen") as screen_cls:
        window._on_open_failover_pairs()
        screen_cls.assert_called_once_with(session_factory, parent=window)
        screen_cls.return_value.exec.assert_called_once()
