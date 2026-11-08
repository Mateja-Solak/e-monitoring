from __future__ import annotations

from pathlib import Path

import pytest

from db.devices import create_device, delete_device, list_devices, update_device
from db.engine import make_engine, make_session_factory


@pytest.fixture
def session_factory(tmp_path: Path):
    engine = make_engine(tmp_path / "emonitoring.db")
    return make_session_factory(engine)


def test_create_device_persists_fields(session_factory):
    with session_factory() as session:
        device = create_device(
            session,
            host="10.0.0.1",
            hostname="R1",
            protocol="SSH",
            ssh_port=22,
            vendor="Cisco",
            model="CSR1000V",
            os_version="17.03.05",
            driver="cisco_ios",
        )
        device_id = device.id

    with session_factory() as session:
        [device] = list_devices(session)
        assert device.id == device_id
        assert device.host == "10.0.0.1"
        assert device.hostname == "R1"
        assert device.protocol == "SSH"
        assert device.vendor == "Cisco"


def test_create_device_duplicate_host_raises(session_factory):
    with session_factory() as session:
        create_device(session, host="10.0.0.1", hostname="R1")

    with session_factory() as session:
        with pytest.raises(Exception):
            create_device(session, host="10.0.0.1", hostname="R2")


def test_update_device_changes_fields(session_factory):
    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1", protocol="SSH")
        device_id = device.id

    with session_factory() as session:
        update_device(
            session,
            device_id,
            host="10.0.0.1",
            hostname="R1-renamed",
            protocol="NETCONF",
            netconf_port=831,
        )

    with session_factory() as session:
        [device] = list_devices(session)
        assert device.hostname == "R1-renamed"
        assert device.protocol == "NETCONF"
        assert device.netconf_port == 831


def test_update_device_missing_raises(session_factory):
    with session_factory() as session:
        with pytest.raises(ValueError):
            update_device(session, 999, host="10.0.0.1")


def test_delete_device_removes_row(session_factory):
    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1")
        device_id = device.id

    with session_factory() as session:
        assert delete_device(session, device_id) is True
        assert list_devices(session) == []


def test_delete_device_missing_returns_false(session_factory):
    with session_factory() as session:
        assert delete_device(session, 999) is False
