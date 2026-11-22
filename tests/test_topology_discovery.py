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


# -- GNS3 lab (docs/gns3_lab.md): kako IOS-XE stvarno javlja LLDP susjede --------------
#
# - System Name je FQDN ("R2.lab.local"), a korisnik je uređaj nazvao "R2";
# - "Management Address" je IP porta kroz koji je okvir poslan (R2 preko Gi2 -> 10.0.12.2),
#   ne management IP uređaja;
# - Gi1 su spojeni na management switch, pa preko njega svaki ruter vidi sve ostale.

LAB_MGMT = {"R1": "192.168.245.11", "R2": "192.168.245.12", "R3": "192.168.245.13"}
LAB_IPS = {
    "R1": {"GigabitEthernet1": LAB_MGMT["R1"], "GigabitEthernet2": "10.0.12.1", "GigabitEthernet3": "10.0.13.1"},
    "R2": {"GigabitEthernet1": LAB_MGMT["R2"], "GigabitEthernet2": "10.0.12.2", "GigabitEthernet3": "10.0.23.1"},
    "R3": {"GigabitEthernet1": LAB_MGMT["R3"], "GigabitEthernet2": "10.0.13.2", "GigabitEthernet3": "10.0.23.2"},
}
# (lokalni ruter, lokalni port) -> (udaljeni ruter, udaljeni port)
LAB_CABLES = {
    ("R1", "GigabitEthernet2"): ("R2", "GigabitEthernet2"),
    ("R1", "GigabitEthernet3"): ("R3", "GigabitEthernet2"),
    ("R2", "GigabitEthernet3"): ("R3", "GigabitEthernet3"),
}


def _lab_interfaces(name):
    return [
        Interface(name=port, admin_status="up", oper_status="up", ip_address=f"{ip}/24")
        for port, ip in LAB_IPS[name].items()
    ]


def _lab_neighbors(name):
    neighbors = []
    for other in LAB_MGMT:
        if other != name:  # preko management switcha
            neighbors.append(Neighbor("GigabitEthernet1", f"{other}.lab.local", "GigabitEthernet1",
                                      "lldp", LAB_MGMT[other]))
    for (a, a_port), (b, b_port) in LAB_CABLES.items():
        if a == name:
            neighbors.append(Neighbor(a_port, f"{b}.lab.local", b_port, "lldp", LAB_IPS[b][b_port]))
        elif b == name:
            neighbors.append(Neighbor(b_port, f"{a}.lab.local", a_port, "lldp", LAB_IPS[a][a_port]))
    return neighbors


def _lab_discovery(session, registered):
    """registered: imena rutera koje je korisnik dodao (s kredencijalima)."""
    by_host = {ip: name for name, ip in LAB_MGMT.items()}
    for name in registered:
        session.add(Device(host=LAB_MGMT[name], hostname=name, protocol="NETCONF"))
    session.commit()

    def creds(host):
        return ("admin", "pass") if by_host.get(host) in registered else None

    with patch("discovery.topology.enumerate_interfaces",
               side_effect=lambda host, *a, **k: (_lab_interfaces(by_host[host]), [])), \
         patch("discovery.topology.enumerate_neighbors",
               side_effect=lambda host, *a, **k: (_lab_neighbors(by_host[host]), [])):
        return discover_topology(session, start_host=LAB_MGMT[registered[0]], start_username="admin",
                                 start_password="pass", start_hostname=registered[0],
                                 credential_provider=creds)


def _link_set(session):
    return {
        frozenset({(l.a_interface.device.hostname, l.a_interface.name),
                   (l.b_interface.device.hostname, l.b_interface.name)})
        for l in session.query(Link).all()
    }


def test_lab_discovery_does_not_create_duplicates_for_per_port_lldp_addresses(session_factory):
    with session_factory() as session:
        graph = _lab_discovery(session, ["R1", "R2", "R3"])

        assert set(graph.nodes) == set(LAB_MGMT.values())
        assert graph.number_of_edges() == 3
        assert {(d.hostname, d.host) for d in session.query(Device).all()} == {
            ("R1", LAB_MGMT["R1"]), ("R2", LAB_MGMT["R2"]), ("R3", LAB_MGMT["R3"])
        }
        # samo pravi kablovi, bez Gi1–Gi1 linkova preko management switcha
        assert _link_set(session) == {
            frozenset({cable_a, cable_b}) for cable_a, cable_b in LAB_CABLES.items()
        }


def test_lab_discovery_creates_unknown_neighbors_with_management_ip(session_factory):
    with session_factory() as session:
        graph = _lab_discovery(session, ["R1"])

        assert {(d.hostname, d.host) for d in session.query(Device).all()} == {
            ("R1", LAB_MGMT["R1"]),
            ("R2.lab.local", LAB_MGMT["R2"]),
            ("R3.lab.local", LAB_MGMT["R3"]),
        }
        assert graph.nodes[LAB_MGMT["R2"]]["status"] == "neupravljan"


def test_lab_rediscovery_is_idempotent(session_factory):
    with session_factory() as session:
        _lab_discovery(session, ["R1", "R2", "R3"])
    with session_factory() as session:
        by_host = {ip: name for name, ip in LAB_MGMT.items()}
        with patch("discovery.topology.enumerate_interfaces",
                   side_effect=lambda host, *a, **k: (_lab_interfaces(by_host[host]), [])), \
             patch("discovery.topology.enumerate_neighbors",
                   side_effect=lambda host, *a, **k: (_lab_neighbors(by_host[host]), [])):
            discover_topology(session, start_host=LAB_MGMT["R1"], start_username="admin",
                              start_password="pass", start_hostname="R1",
                              credential_provider=lambda host: ("admin", "pass"))
        assert session.query(Device).count() == 3
        assert session.query(Link).count() == 3
