from __future__ import annotations

from pathlib import Path

import pytest

from db.engine import make_engine, make_session_factory
from db.interfaces import save_interfaces
from db.models import Device
from db.models import Interface as InterfaceRow
from drivers.base import Interface


@pytest.fixture
def engine(tmp_path: Path):
    return make_engine(tmp_path / "emonitoring.db")


def test_save_interfaces_inserts_new_rows(engine):
    Session = make_session_factory(engine)

    with Session() as session:
        device = Device(host="81.93.69.126")
        session.add(device)
        session.commit()
        device_id = device.id

        save_interfaces(
            session,
            device_id,
            [
                Interface(
                    name="GigabitEthernet1",
                    admin_status="up",
                    oper_status="up",
                    ip_address="10.0.2.1",
                    mac_address="0050.56bf.08f8",
                    speed_mbps=1000,
                    description="WAN",
                ),
                Interface(name="GigabitEthernet3", admin_status="down", oper_status="down"),
            ],
        )

    with Session() as session:
        rows = session.query(InterfaceRow).filter_by(device_id=device_id).order_by(InterfaceRow.name).all()
        assert len(rows) == 2
        gi1 = rows[0]
        assert gi1.name == "GigabitEthernet1"
        assert gi1.admin_up is True
        assert gi1.oper_up is True
        assert gi1.ip_address == "10.0.2.1"
        assert gi1.speed_mbps == 1000

        gi3 = rows[1]
        assert gi3.admin_up is False
        assert gi3.oper_up is False


def test_save_interfaces_updates_existing_row(engine):
    Session = make_session_factory(engine)

    with Session() as session:
        device = Device(host="81.93.69.126")
        session.add(device)
        session.commit()
        device_id = device.id

        save_interfaces(
            session,
            device_id,
            [Interface(name="GigabitEthernet1", admin_status="down", oper_status="down")],
        )

    with Session() as session:
        save_interfaces(
            session,
            device_id,
            [Interface(name="GigabitEthernet1", admin_status="up", oper_status="up", ip_address="10.0.2.1")],
        )

    with Session() as session:
        rows = session.query(InterfaceRow).filter_by(device_id=device_id).all()
        assert len(rows) == 1
        assert rows[0].admin_up is True
        assert rows[0].ip_address == "10.0.2.1"
