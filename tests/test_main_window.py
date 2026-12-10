from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from db.credentials import set_device_credentials
from db.devices import create_device
from db.engine import make_engine, make_session_factory
from db.failover_pairs import create_failover_pair
from db.models import Interface
from drivers.base import DriverError, DriverNotSupportedError
from ui.main_window import MainWindow

MASTER_PASSWORD = "master-lozinka"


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
        device = create_device(session, host="10.0.0.1", hostname="R1")
        set_device_credentials(session, device.id, "admin", "cisco", MASTER_PASSWORD)

    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: "master-lozinka")

    with patch("ui.main_window.PollingService") as service_cls:
        window.device_list.setCurrentRow(0)
        service_cls.assert_called_once()
        service_cls.return_value.start.assert_called_once()

    assert window.polling_status_label.text() == "Polling: aktivan"


def test_polling_skips_devices_without_credentials(app, session_factory, monkeypatch):
    # Uređaji otkriveni preko LLDP/CDP nemaju kredencijale; pollanje bi ih na svakom
    # ciklusu prijavilo kao nedostupne.
    with session_factory() as session:
        managed = create_device(session, host="10.0.0.1", hostname="R1")
        set_device_credentials(session, managed.id, "admin", "cisco", MASTER_PASSWORD)
        create_device(session, host="10.0.0.2", hostname="R2.lab.local")

    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: "master-lozinka")

    with patch("ui.main_window.PollingService") as service_cls:
        window.device_list.setCurrentRow(0)
        device_ids = service_cls.call_args.args[1]

    assert device_ids == [managed.id]
    assert "Neupravljan" in window.device_list.item(1).text()


def test_device_unreachable_is_logged_once_until_reachable_again(app, session_factory, monkeypatch):
    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1")

    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: None)

    for _ in range(3):
        window._on_device_unreachable(device.id, "timeout")
    window._on_device_reachable(device.id)
    window._on_device_unreachable(device.id, "timeout")

    log = window.log_panel.toPlainText()
    assert log.count("R1 nedostupan") == 2
    assert log.count("R1 ponovo dostupan") == 1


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
        screen_cls.assert_called_once_with(
            session_factory,
            window._on_request_manual_failback,
            on_pairs_changed=window._on_failover_pairs_changed,
            parent=window,
        )
        screen_cls.return_value.exec.assert_called_once()


def test_request_manual_failback_without_master_password_returns_false(
    app, session_factory, monkeypatch
):
    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: None)

    assert window._on_request_manual_failback(1) is False


def test_request_manual_failback_delegates_to_failover_manager(
    app, session_factory, monkeypatch
):
    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ensure_master_password", lambda: "master-lozinka")
    monkeypatch.setattr(window, "_ensure_polling_running", lambda: None)

    fake_manager = MagicMock()
    fake_manager.request_manual_failback.return_value = True
    window._failover_manager = fake_manager

    assert window._on_request_manual_failback(42) is True
    fake_manager.request_manual_failback.assert_called_once_with(42)


def test_failover_pairs_changed_reloads_running_manager(app, session_factory):
    window = MainWindow(session_factory=session_factory)
    fake_manager = MagicMock()
    window._failover_manager = fake_manager

    window._on_failover_pairs_changed()

    fake_manager.reload_pairs.assert_called_once()


def _seed_netconf_pair(session_factory, with_route_config=True):
    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1", protocol="NETCONF")
        device.interfaces.extend(
            [Interface(name="GigabitEthernet1"), Interface(name="GigabitEthernet2")]
        )
        session.commit()
        set_device_credentials(session, device.id, "admin", "cisco", MASTER_PASSWORD)
        primary, secondary = device.interfaces
        pair = create_failover_pair(
            session,
            device_id=device.id,
            primary_interface_id=primary.id,
            secondary_interface_id=secondary.id,
            destination_network="172.16.2.0/24" if with_route_config else None,
            next_hop="10.0.13.2" if with_route_config else None,
        )
        return pair


def test_switch_failover_pair_without_master_password_raises(app, session_factory):
    pair = _seed_netconf_pair(session_factory)
    window = MainWindow(session_factory=session_factory)

    with pytest.raises(DriverNotSupportedError):
        window._switch_failover_pair(pair, to_secondary=True)


def test_switch_failover_pair_without_route_config_raises(app, session_factory, monkeypatch):
    pair = _seed_netconf_pair(session_factory, with_route_config=False)
    window = MainWindow(session_factory=session_factory)
    window._master_password = MASTER_PASSWORD

    with pytest.raises(DriverNotSupportedError):
        window._switch_failover_pair(pair, to_secondary=True)


def test_switch_failover_pair_non_netconf_device_raises(app, session_factory):
    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1", protocol="SSH")
        device.interfaces.extend(
            [Interface(name="GigabitEthernet1"), Interface(name="GigabitEthernet2")]
        )
        session.commit()
        primary, secondary = device.interfaces
        pair = create_failover_pair(
            session,
            device_id=device.id,
            primary_interface_id=primary.id,
            secondary_interface_id=secondary.id,
            destination_network="172.16.2.0/24",
            next_hop="10.0.13.2",
        )

    window = MainWindow(session_factory=session_factory)
    window._master_password = MASTER_PASSWORD

    with pytest.raises(DriverNotSupportedError):
        window._switch_failover_pair(pair, to_secondary=True)


def test_apply_failover_switches_onto_secondary_via_netconf(app, session_factory):
    pair = _seed_netconf_pair(session_factory)
    window = MainWindow(session_factory=session_factory)
    window._master_password = MASTER_PASSWORD

    with patch("ui.main_window.NetconfDriver") as driver_cls:
        handle = driver_cls.return_value.__enter__.return_value
        handle.apply_failover.return_value = True

        assert window._apply_failover(pair) is True

        driver_cls.assert_called_once_with(
            host="10.0.0.1",
            username="admin",
            password="cisco",
            port=830,
            destination_network="172.16.2.0/24",
            next_hop="10.0.13.2",
        )
        handle.apply_failover.assert_called_once_with("GigabitEthernet2")


def test_apply_failback_switches_onto_primary_via_netconf(app, session_factory):
    pair = _seed_netconf_pair(session_factory)
    window = MainWindow(session_factory=session_factory)
    window._master_password = MASTER_PASSWORD

    with patch("ui.main_window.NetconfDriver") as driver_cls:
        handle = driver_cls.return_value.__enter__.return_value
        handle.apply_failback.return_value = True

        assert window._apply_failback(pair) is True

        handle.apply_failback.assert_called_once_with("GigabitEthernet1")


def test_apply_failback_propagates_driver_error(app, session_factory):
    pair = _seed_netconf_pair(session_factory)
    window = MainWindow(session_factory=session_factory)
    window._master_password = MASTER_PASSWORD

    with patch("ui.main_window.NetconfDriver") as driver_cls:
        handle = driver_cls.return_value.__enter__.return_value
        handle.apply_failback.side_effect = DriverError("NETCONF: izmjena rute nije uspjela")

        with pytest.raises(DriverError):
            window._apply_failback(pair)


def test_wrong_master_password_is_rejected_and_reprompted(app, session_factory, monkeypatch):
    """Regresija (GNS3 test 2.14): pogrešna master lozinka se ne kešira."""
    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1")
        set_device_credentials(session, device.id, "admin", "cisco", MASTER_PASSWORD)

    window = MainWindow(session_factory=session_factory)
    answers = iter(["pogresna", MASTER_PASSWORD])
    prompts = []

    def fake_ask(prompt):
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr(window, "_ask_master_password", fake_ask)
    assert window._ensure_master_password() == MASTER_PASSWORD
    assert len(prompts) == 2
    assert "Pogrešna" in prompts[1]
    assert window._master_password == MASTER_PASSWORD


def test_cancelled_master_password_prompt_caches_nothing(app, session_factory, monkeypatch):
    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1")
        set_device_credentials(session, device.id, "admin", "cisco", MASTER_PASSWORD)

    window = MainWindow(session_factory=session_factory)
    monkeypatch.setattr(window, "_ask_master_password", lambda prompt: None)
    assert window._ensure_master_password() is None
    assert window._master_password is None


def test_status_of_deleted_device_is_not_kept(app, session_factory, monkeypatch):
    """Polling signal za upravo obrisan uređaj ne smije ostaviti status za taj id
    (SQLite ga može ponovo dodijeliti novom uređaju)."""
    window = MainWindow(session_factory=session_factory)
    window._on_device_unreachable(999, "uređaj 999 ne postoji u bazi")
    assert 999 not in window._device_status
    assert window.log_panel.toPlainText() == ""


def test_help_menu_has_about_action(app, session_factory):
    window = MainWindow(session_factory=session_factory)
    help_menu = window.menuBar().actions()[2].menu()
    assert [a.text() for a in help_menu.actions()] == ["&O aplikaciji..."]


def test_back_online_message_logged_even_if_interface_signal_arrives_first(app, session_factory):
    """Na labu: interface_state_changed stiže prije device_reachable, pa se poruka
    "ponovo dostupan" nikad nije ispisivala."""
    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1")
    window = MainWindow(session_factory=session_factory)
    window._on_device_unreachable(device.id, "timeout")
    window._on_polling_activity(device.id, "Gi1", True, True)
    window._on_device_reachable(device.id)
    log = window.log_panel.toPlainText()
    assert "ponovo dostupan" in log
    assert log.count("ponovo dostupan") == 1
    assert "Dostupan" in window.device_list.item(0).text()
