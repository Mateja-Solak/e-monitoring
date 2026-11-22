from __future__ import annotations

from sqlalchemy.orm import Session, joinedload

from db.devices import find_device_for_neighbor
from db.models import Interface as InterfaceRow, Link, utcnow
from drivers.base import Neighbor


def list_all_links(session: Session) -> list[Link]:
    """All discovered links with their interfaces/devices eager-loaded, for the topology
    graph (FE05)."""
    return (
        session.query(Link)
        .options(
            joinedload(Link.a_interface).joinedload(InterfaceRow.device),
            joinedload(Link.b_interface).joinedload(InterfaceRow.device),
        )
        .all()
    )


def save_links(session: Session, device_id: int, neighbors: list[Neighbor]) -> list[Link]:
    """Persist CDP/LLDP neighbor links (BE11) into the links table.

    Both sides of a link must already exist as interfaces rows (local device via BE10,
    remote device resolved by find_device_for_neighbor and already enumerated too) -- a
    neighbor whose remote device/interface isn't known yet is skipped rather than failing.
    """
    saved: list[Link] = []
    for neighbor in neighbors:
        local_row = (
            session.query(InterfaceRow)
            .filter_by(device_id=device_id, name=neighbor.local_interface)
            .one_or_none()
        )
        if local_row is None:
            continue

        remote_device = find_device_for_neighbor(
            session, neighbor.remote_hostname, neighbor.remote_management_ip
        )
        if remote_device is None or remote_device.id == device_id:
            continue

        remote_row = (
            session.query(InterfaceRow)
            .filter_by(device_id=remote_device.id, name=neighbor.remote_interface)
            .one_or_none()
        )
        if remote_row is None:
            continue

        a_id, b_id = sorted((local_row.id, remote_row.id))
        link = (
            session.query(Link)
            .filter_by(a_interface_id=a_id, b_interface_id=b_id)
            .one_or_none()
        )
        if link is None:
            link = Link(a_interface_id=a_id, b_interface_id=b_id, discovered_via=neighbor.protocol)
            session.add(link)
        else:
            link.discovered_via = neighbor.protocol
            link.last_seen = utcnow()
        saved.append(link)

    session.commit()
    return saved
