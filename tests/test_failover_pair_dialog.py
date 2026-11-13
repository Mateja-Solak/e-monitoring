from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from db.engine import make_engine, make_session_factory
from db.failover_pairs import list_failover_pairs
from db.models import Device, FailbackMode, Interface
from ui.failover_pair_dialog import FailoverPairDialog


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    yield instance


@pytest.fixture
def session_factory(tmp_path: Path):
    engine = make_engine(tmp_path / "emonitoring.db")
    return make_session_factory(engine)


def _seed_device_with_interfaces(session) -> Device:
    device = Device(host="10.0.0.1", hostname="R1")
    device.interfaces.extend(
        [Interface(name="GigabitEthernet1"), Interface(name="GigabitEthernet2")]
    )
    session.add(device)
    session.commit()
    return device


def test_device_combo_populated_and_interfaces_cascade(app, session_factory):
    with session_factory() as session:
        _seed_device_with_interfaces(session)
        dialog = FailoverPairDialog(session)

        assert dialog.device_combo.count() == 1
        assert dialog.primary_combo.count() == 2
        assert dialog.secondary_combo.count() == 2


def test_same_interface_blocks_save(app, session_factory):
    with session_factory() as session:
        _seed_device_with_interfaces(session)
        dialog = FailoverPairDialog(session)
        dialog.primary_combo.setCurrentIndex(0)
        dialog.secondary_combo.setCurrentIndex(0)

        with patch("PySide6.QtWidgets.QMessageBox.warning") as warning:
            dialog._on_save()
            warning.assert_called_once()

        assert list_failover_pairs(session) == []


def test_save_creates_pair_with_chosen_fields(app, session_factory):
    with session_factory() as session:
        _seed_device_with_interfaces(session)
        dialog = FailoverPairDialog(session)
        dialog.primary_combo.setCurrentIndex(0)
        dialog.secondary_combo.setCurrentIndex(1)
        dialog.manual_radio.setChecked(True)
        dialog.hold_down_spin.setValue(60)

        dialog._on_save()

        [pair] = list_failover_pairs(session)
        assert pair.primary_interface.name == "GigabitEthernet1"
        assert pair.secondary_interface.name == "GigabitEthernet2"
        assert pair.failback_mode == FailbackMode.MANUAL
        assert pair.hold_down_s == 60


def test_editing_existing_pair_preloads_fields(app, session_factory):
    with session_factory() as session:
        device = _seed_device_with_interfaces(session)
        primary, secondary = device.interfaces
        from db.failover_pairs import create_failover_pair

        pair = create_failover_pair(
            session,
            device_id=device.id,
            primary_interface_id=primary.id,
            secondary_interface_id=secondary.id,
            failback_mode=FailbackMode.MANUAL,
            hold_down_s=75,
        )

        dialog = FailoverPairDialog(session, pair=pair)

        assert dialog.primary_combo.currentData() == primary.id
        assert dialog.secondary_combo.currentData() == secondary.id
        assert dialog.manual_radio.isChecked()
        assert dialog.hold_down_spin.value() == 75


def test_editing_existing_pair_updates_instead_of_creating(app, session_factory):
    with session_factory() as session:
        device = _seed_device_with_interfaces(session)
        primary, secondary = device.interfaces
        from db.failover_pairs import create_failover_pair

        pair = create_failover_pair(
            session,
            device_id=device.id,
            primary_interface_id=primary.id,
            secondary_interface_id=secondary.id,
        )

        dialog = FailoverPairDialog(session, pair=pair)
        dialog.hold_down_spin.setValue(120)
        dialog._on_save()

        pairs = list_failover_pairs(session)
        assert len(pairs) == 1
        assert pairs[0].hold_down_s == 120


def test_save_persists_route_config(app, session_factory):
    with session_factory() as session:
        _seed_device_with_interfaces(session)
        dialog = FailoverPairDialog(session)
        dialog.primary_combo.setCurrentIndex(0)
        dialog.secondary_combo.setCurrentIndex(1)
        dialog.destination_network_edit.setText("172.16.2.0/24")
        dialog.next_hop_edit.setText("10.0.13.2")

        dialog._on_save()

        [pair] = list_failover_pairs(session)
        assert pair.destination_network == "172.16.2.0/24"
        assert pair.next_hop == "10.0.13.2"


def test_save_blocks_when_only_destination_network_filled(app, session_factory):
    with session_factory() as session:
        _seed_device_with_interfaces(session)
        dialog = FailoverPairDialog(session)
        dialog.primary_combo.setCurrentIndex(0)
        dialog.secondary_combo.setCurrentIndex(1)
        dialog.destination_network_edit.setText("172.16.2.0/24")

        with patch("PySide6.QtWidgets.QMessageBox.warning") as warning:
            dialog._on_save()
            warning.assert_called_once()

        assert list_failover_pairs(session) == []


def test_save_blocks_invalid_route_config_format(app, session_factory):
    with session_factory() as session:
        _seed_device_with_interfaces(session)
        dialog = FailoverPairDialog(session)
        dialog.primary_combo.setCurrentIndex(0)
        dialog.secondary_combo.setCurrentIndex(1)
        dialog.destination_network_edit.setText("not-a-network")
        dialog.next_hop_edit.setText("also-not-an-ip")

        with patch("PySide6.QtWidgets.QMessageBox.warning") as warning:
            dialog._on_save()
            warning.assert_called_once()

        assert list_failover_pairs(session) == []


def test_editing_existing_pair_preloads_route_config(app, session_factory):
    with session_factory() as session:
        device = _seed_device_with_interfaces(session)
        primary, secondary = device.interfaces
        from db.failover_pairs import create_failover_pair

        pair = create_failover_pair(
            session,
            device_id=device.id,
            primary_interface_id=primary.id,
            secondary_interface_id=secondary.id,
            destination_network="172.16.2.0/24",
            next_hop="10.0.13.2",
        )

        dialog = FailoverPairDialog(session, pair=pair)

        assert dialog.destination_network_edit.text() == "172.16.2.0/24"
        assert dialog.next_hop_edit.text() == "10.0.13.2"
