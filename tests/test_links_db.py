from __future__ import annotations

from pathlib import Path

import pytest

from db.engine import make_engine, make_session_factory
from db.links import list_all_links, save_links
from db.models import Device
from db.models import Interface as InterfaceRow
from db.models import Link
from drivers.base import Neighbor


@pytest.fixture
def engine(tmp_path: Path):
    return make_engine(tmp_path / "emonitoring.db")


def _seed_device_with_interface(session, host: str, hostname: str, iface_name: str):
    device = Device(host=host, hostname=hostname)
    device.interfaces.append(InterfaceRow(name=iface_name))
    session.add(device)
    session.commit()
    return device


def test_save_links_creates_link_when_both_sides_known(engine):
    Session = make_session_factory(engine)

    with Session() as session:
        local_device = _seed_device_with_interface(session, "81.93.69.126", "R2", "GigabitEthernet2")
        remote_device = _seed_device_with_interface(session, "10.0.12.1", "R1.mtel.ba", "GigabitEthernet3")

        neighbor = Neighbor(
            local_interface="GigabitEthernet2",
            remote_hostname="R1.mtel.ba",
            remote_interface="GigabitEthernet3",
            protocol="cdp",
            remote_management_ip="10.0.12.1",
        )
        saved = save_links(session, local_device.id, [neighbor])
        assert len(saved) == 1

    with Session() as session:
        links = session.query(Link).all()
        assert len(links) == 1
        assert links[0].discovered_via == "cdp"


def test_save_links_skips_when_remote_device_unknown(engine):
    Session = make_session_factory(engine)

    with Session() as session:
        local_device = _seed_device_with_interface(session, "81.93.69.126", "R2", "GigabitEthernet2")

        neighbor = Neighbor(
            local_interface="GigabitEthernet2",
            remote_hostname="Unknown.mtel.ba",
            remote_interface="GigabitEthernet3",
            protocol="cdp",
        )
        saved = save_links(session, local_device.id, [neighbor])
        assert saved == []

    with Session() as session:
        assert session.query(Link).count() == 0


def test_save_links_skips_when_local_interface_unknown(engine):
    Session = make_session_factory(engine)

    with Session() as session:
        local_device = _seed_device_with_interface(session, "81.93.69.126", "R2", "GigabitEthernet2")
        _seed_device_with_interface(session, "10.0.12.1", "R1.mtel.ba", "GigabitEthernet3")

        neighbor = Neighbor(
            local_interface="GigabitEthernet99",
            remote_hostname="R1.mtel.ba",
            remote_interface="GigabitEthernet3",
            protocol="cdp",
        )
        saved = save_links(session, local_device.id, [neighbor])
        assert saved == []


def test_save_links_is_idempotent(engine):
    Session = make_session_factory(engine)

    with Session() as session:
        local_device = _seed_device_with_interface(session, "81.93.69.126", "R2", "GigabitEthernet2")
        _seed_device_with_interface(session, "10.0.12.1", "R1.mtel.ba", "GigabitEthernet3")

        neighbor = Neighbor(
            local_interface="GigabitEthernet2",
            remote_hostname="R1.mtel.ba",
            remote_interface="GigabitEthernet3",
            protocol="cdp",
        )
        save_links(session, local_device.id, [neighbor])
        save_links(session, local_device.id, [neighbor])

    with Session() as session:
        assert session.query(Link).count() == 1


def test_list_all_links_eager_loads_interfaces_and_devices(engine):
    Session = make_session_factory(engine)

    with Session() as session:
        local_device = _seed_device_with_interface(session, "81.93.69.126", "R2", "GigabitEthernet2")
        _seed_device_with_interface(session, "10.0.12.1", "R1.mtel.ba", "GigabitEthernet3")

        neighbor = Neighbor(
            local_interface="GigabitEthernet2",
            remote_hostname="R1.mtel.ba",
            remote_interface="GigabitEthernet3",
            protocol="cdp",
        )
        save_links(session, local_device.id, [neighbor])

    with Session() as session:
        links = list_all_links(session)
        assert len(links) == 1
        link = links[0]
        hostnames = {link.a_interface.device.hostname, link.b_interface.device.hostname}
        assert hostnames == {"R2", "R1.mtel.ba"}
        names = {link.a_interface.name, link.b_interface.name}
        assert names == {"GigabitEthernet2", "GigabitEthernet3"}
