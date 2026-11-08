from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from db.devices import create_device
from db.engine import make_engine, make_session_factory
from db.interfaces import save_interfaces
from db.models import TrafficSample
from drivers.base import Interface
from ui.device_detail_panel import DeviceDetailPanel


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    yield instance


@pytest.fixture
def session_factory(tmp_path: Path):
    engine = make_engine(tmp_path / "emonitoring.db")
    return make_session_factory(engine)


def test_clear_shows_placeholder_and_empty_table(app):
    panel = DeviceDetailPanel()
    panel.table.setRowCount(3)

    panel.clear()

    assert panel.info_label.text() == "Odaberite uređaj iz liste."
    assert panel.table.rowCount() == 0


def test_load_device_shows_vendor_model_os_and_status(app, session_factory):
    with session_factory() as session:
        device = create_device(
            session, host="10.0.0.1", hostname="R1", vendor="Cisco", model="CSR1000V", os_version="17.3.5"
        )

        panel = DeviceDetailPanel()
        panel.load_device(session, device.id, status="Dostupan")

    assert "R1 (10.0.0.1) — Dostupan" in panel.info_label.text()
    assert "Cisco" in panel.info_label.text()
    assert "CSR1000V" in panel.info_label.text()
    assert "17.3.5" in panel.info_label.text()


def test_load_device_renders_administratively_down_interface(app, session_factory):
    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1")
        save_interfaces(
            session,
            device.id,
            [Interface(name="Gi2", admin_status="down", oper_status="down", speed_mbps=None)],
        )

        panel = DeviceDetailPanel()
        panel.load_device(session, device.id)

    assert panel.table.rowCount() == 1
    assert panel.table.item(0, 0).text() == "Gi2"
    assert panel.table.item(0, 1).text() == "Administrativno isključen"
    assert panel.table.item(0, 2).text() == "-"
    assert panel.table.item(0, 3).text() == "-"
    assert panel.table.item(0, 4).text() == "-"


def test_load_device_renders_latest_traffic_sample(app, session_factory):
    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1")
        [row] = save_interfaces(
            session, device.id, [Interface(name="Gi1", admin_status="up", oper_status="up")]
        )
        session.add(TrafficSample(interface_id=row.id, in_octets=100, out_octets=200, in_bps=None, out_bps=None))
        session.add(
            TrafficSample(
                interface_id=row.id, in_octets=200, out_octets=400, in_bps=8_000_000.0, out_bps=16_000_000.0
            )
        )
        session.commit()

        panel = DeviceDetailPanel()
        panel.load_device(session, device.id)

    assert panel.table.item(0, 1).text() == "Aktivan"
    assert panel.table.item(0, 4).text() == "↓ 8.00 Mbps  ↑ 16.00 Mbps"


def test_load_device_unknown_id_clears_panel(app, session_factory):
    with session_factory() as session:
        panel = DeviceDetailPanel()
        panel.load_device(session, 999)

    assert panel.info_label.text() == "Odaberite uređaj iz liste."
    assert panel.table.rowCount() == 0
