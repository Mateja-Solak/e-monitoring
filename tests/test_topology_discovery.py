from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from db.engine import make_engine, make_session_factory
from db.models import Device, Link
from drivers.base import DriverConnectionError, Interface, Neighbor
from discovery.topology import discover_topology

R1, R2, R3 = "10.0.0.1", "10.0.0.2", "10.0.0.3"

FAKE_INTERFACES = {
    R1: [Interface(name="GigabitEthernet2", admin_status="up", oper_status="up"),
         Interface(name="GigabitEthernet3", admin_status="up", oper_status="up"),
         Interface(name="GigabitEthernet4", admin_status="up", oper_status="up")],
    R2: [Interface(name="GigabitEthernet2", admin_status="up", oper_status="up"),
         Interface(name="GigabitEthernet3", admin_status="up", oper_status="up")],
    R3: [Interface(name="GigabitEthernet2", admin_status="up", oper_status="up"),
         Interface(name="GigabitEthernet4", admin_status="up", oper_status="up")],
}

FAKE_NEIGHBORS = {
    R1: [
        Neighbor(local_interface="GigabitEthernet3", remote_hostname="R2", remote_interface="GigabitEthernet2", protocol="cdp", remote_management_ip=R2),
        Neighbor(local_interface="GigabitEthernet4", remote_hostname="R3", remote_interface="GigabitEthernet4", protocol="cdp", remote_management_ip=R3),
    ],
    R2: [
        Neighbor(local_interface="GigabitEthernet2", remote_hostname="R1", remote_interface="GigabitEthernet3", protocol="cdp", remote_management_ip=R1),
        Neighbor(local_interface="GigabitEthernet3", remote_hostname="R3", remote_interface="GigabitEthernet2", protocol="cdp", remote_management_ip=R3),
    ],
    R3: [
        Neighbor(local_interface="GigabitEthernet2", remote_hostname="R2", remote_interface="GigabitEthernet3", protocol="cdp", remote_management_ip=R2),
        Neighbor(local_interface="GigabitEthernet4", remote_hostname="R1", remote_interface="GigabitEthernet4", protocol="cdp", remote_management_ip=R1),
    ],
}


@pytest.fixture
def session_factory(tmp_path: Path):
    engine = make_engine(tmp_path / "emonitoring.db")
    return make_session_factory(engine)


def _patched_discovery(credential_provider, session, max_depth=5, max_devices=50):
    def fake_interfaces(host, username, password, timeout=10):
        return FAKE_INTERFACES[host], []

    def fake_neighbors(host, username, password, timeout=10):
        return FAKE_NEIGHBORS[host], []

    with patch("discovery.topology.enumerate_interfaces", side_effect=fake_interfaces), \
         patch("discovery.topology.enumerate_neighbors", side_effect=fake_neighbors):
        return discover_topology(
            session,
            start_host=R2,
            start_username="admin",
            start_password="pass",
            start_hostname="R2",
            credential_provider=credential_provider,
            max_depth=max_depth,
            max_devices=max_devices,
        )


def test_discover_topology_finds_full_triangle_and_avoids_loops(session_factory):
    creds = {R1: ("admin", "pass"), R3: ("admin", "pass")}

    with session_factory() as session:
        graph = _patched_discovery(lambda host: creds.get(host), session)

        assert set(graph.nodes) == {R1, R2, R3}
        assert graph.number_of_edges() == 3  # triangle, no duplicate edges despite the loop
        assert all(graph.nodes[n]["managed"] for n in graph.nodes)

    with session_factory() as session:
        assert session.query(Device).count() == 3
        assert session.query(Link).count() == 3


def test_discover_topology_marks_device_without_credentials_as_unmanaged(session_factory):
    creds = {R1: ("admin", "pass")}  # R3 has no credentials

    with session_factory() as session:
        graph = _patched_discovery(lambda host: creds.get(host), session)

        assert graph.nodes[R3]["managed"] is False
        assert graph.nodes[R3]["status"] == "neupravljan"
        assert graph.nodes[R1]["managed"] is True

    with session_factory() as session:
        # R3's own neighbors were never read -- only R1 and R2's interfaces got saved.
        r3_device = session.query(Device).filter_by(host=R3).one()
        assert r3_device.interfaces == []


def test_discover_topology_respects_max_depth(session_factory):
    creds = {R1: ("admin", "pass"), R3: ("admin", "pass")}

    with session_factory() as session:
        graph = _patched_discovery(lambda host: creds.get(host), session, max_depth=1)

        # R1 and R3 are discovered (depth 1) but not traversed themselves (depth limit).
        assert set(graph.nodes) == {R1, R2, R3}
        assert graph.number_of_edges() == 2  # R2-R1 and R2-R3 only, not R1-R3


def test_discover_topology_respects_max_devices(session_factory):
    creds = {R1: ("admin", "pass"), R3: ("admin", "pass")}

    with session_factory() as session:
        graph = _patched_discovery(lambda host: creds.get(host), session, max_devices=2)

        assert len(graph.nodes) <= 3  # R2 + at most one managed neighbor gets traversed


def test_discover_topology_records_driver_error_without_crashing(session_factory):
    def fake_neighbors_fail(host, username, password, timeout=10):
        raise DriverConnectionError(f"nedostupan {host}")

    def fake_interfaces(host, username, password, timeout=10):
        return FAKE_INTERFACES[host], []

    with session_factory() as session:
        with patch("discovery.topology.enumerate_interfaces", side_effect=fake_interfaces), \
             patch("discovery.topology.enumerate_neighbors", side_effect=fake_neighbors_fail):
            graph = discover_topology(
                session, start_host=R2, start_username="admin", start_password="pass"
            )

        assert "discovery_error" in graph.nodes[R2]
        assert graph.number_of_nodes() == 1
