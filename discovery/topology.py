from __future__ import annotations

from collections import deque
from typing import Callable, Optional

import networkx as nx
from sqlalchemy.orm import Session

from db.credentials import get_device_credentials
from db.devices import find_device_for_neighbor, get_or_create_device
from db.interfaces import save_interfaces
from db.links import save_links
from db.models import Device
from drivers.base import DriverError
from drivers.interfaces import enumerate_interfaces
from drivers.neighbors import enumerate_neighbors

DEFAULT_MAX_DEPTH = 5
DEFAULT_MAX_DEVICES = 50

# (username, password) for a device identified by its management IP/hostname, or None if unknown.
CredentialProvider = Callable[[str], Optional[tuple[str, str]]]


def make_db_credential_provider(session: Session, master_password: str) -> CredentialProvider:
    """Build a CredentialProvider backed by the encrypted credentials table (BE09)."""

    def provider(host: str) -> Optional[tuple[str, str]]:
        device = session.query(Device).filter_by(host=host).one_or_none()
        if device is None:
            return None
        return get_device_credentials(session, device.id, master_password)

    return provider


def discover_topology(
    session: Session,
    start_host: str,
    start_username: str,
    start_password: str,
    start_hostname: Optional[str] = None,
    credential_provider: Optional[CredentialProvider] = None,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_devices: int = DEFAULT_MAX_DEVICES,
    timeout: int = 10,
) -> nx.Graph:
    """BFS discovery of the network starting from start_host, via LLDP/CDP neighbors (BE11).

    Each reachable device has its interfaces (BE10) and links (BE11) persisted to the
    database as it's visited. A neighbor with no known credentials is added to the graph
    as unmanaged ("neupravljan") and is not connected to or traversed further.
    """
    graph = nx.Graph()
    graph.add_node(
        start_host, host=start_host, hostname=start_hostname, managed=True, status="upravljan", depth=0
    )

    visited = {start_host}
    queue = deque([(start_host, start_username, start_password, 0)])

    while queue:
        host, username, password, depth = queue.popleft()
        if depth >= max_depth:
            continue

        device = get_or_create_device(session, host, hostname=graph.nodes[host].get("hostname"))

        try:
            interfaces, _counters = enumerate_interfaces(host, username, password, timeout=timeout)
            save_interfaces(session, device.id, interfaces)

            neighbors, warnings = enumerate_neighbors(host, username, password, timeout=timeout)
        except DriverError as exc:
            graph.nodes[host]["discovery_error"] = str(exc)
            continue

        if warnings:
            graph.nodes[host]["warnings"] = warnings

        # Management interfejs (onaj čiji je IP adresa uređaja) je spojen na management
        # switch, ne na susjeda: LLDP/CDP kroz njega vidi sve uređaje u management mreži,
        # pa bi se na grafu pojavili lažni linkovi preko pravih. Susjede s njega koristimo
        # samo za otkrivanje uređaja (javljaju management IP), ne kao linkove.
        mgmt_interfaces = {
            iface.name
            for iface in interfaces
            if iface.ip_address and iface.ip_address.split("/", 1)[0] == host
        }
        # Prvo susjedi s management porta: oni javljaju IP preko kojeg se do uređaja
        # stvarno dolazi, pa se novi uređaj kreira s tim IP-om, a ne s IP-om tranzitnog porta.
        neighbors = sorted(neighbors, key=lambda n: n.local_interface not in mgmt_interfaces)
        save_links(session, device.id, [n for n in neighbors if n.local_interface not in mgmt_interfaces])

        for neighbor in neighbors:
            remote = find_device_for_neighbor(
                session, neighbor.remote_hostname, neighbor.remote_management_ip
            )
            if remote is None and neighbor.remote_management_ip:
                remote = get_or_create_device(
                    session, neighbor.remote_management_ip, hostname=neighbor.remote_hostname
                )
            elif remote is not None and neighbor.remote_hostname and not remote.hostname:
                # Backfills hostname on an already-created row too (e.g. the start device,
                # whose own hostname only becomes known once a neighbor reports it).
                remote.hostname = neighbor.remote_hostname
                session.commit()
            if remote is not None and remote.id == device.id:
                continue
            remote_key = remote.host if remote is not None else neighbor.remote_hostname

            if remote_key not in graph:
                graph.add_node(
                    remote_key,
                    host=remote.host if remote is not None else None,
                    hostname=(remote.hostname if remote is not None else None)
                    or neighbor.remote_hostname,
                    managed=False,
                    status="neupravljan",
                    depth=depth + 1,
                )

            if neighbor.local_interface not in mgmt_interfaces:
                graph.add_edge(
                    host,
                    remote_key,
                    local_interface=neighbor.local_interface,
                    remote_interface=neighbor.remote_interface,
                    protocol=neighbor.protocol,
                )

            if remote_key in visited:
                continue  # already queued/visited -- avoids duplicates and loops
            visited.add(remote_key)

            if len(visited) >= max_devices:
                continue

            creds = credential_provider(remote_key) if credential_provider else None
            if creds is None:
                continue  # stays "neupravljan" -- not connected to or traversed further

            graph.nodes[remote_key]["managed"] = True
            graph.nodes[remote_key]["status"] = "upravljan"
            queue.append((remote_key, creds[0], creds[1], depth + 1))

    return graph
