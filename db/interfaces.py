from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from db.models import Interface as InterfaceRow
from db.models import TrafficSample
from drivers.base import Interface


def list_interfaces(session: Session, device_id: int) -> list[InterfaceRow]:
    """Interfaces of a device, for the interface table (FE04)."""
    return (
        session.query(InterfaceRow)
        .filter_by(device_id=device_id)
        .order_by(InterfaceRow.name)
        .all()
    )


def latest_traffic_sample(session: Session, interface_id: int) -> Optional[TrafficSample]:
    """Most recent traffic sample for an interface, for the "saobraćaj" column (FE04)."""
    return (
        session.query(TrafficSample)
        .filter_by(interface_id=interface_id)
        .order_by(TrafficSample.ts.desc())
        .first()
    )


def save_interfaces(session: Session, device_id: int, interfaces: list[Interface]) -> list[InterfaceRow]:
    """Upsert enumerated interfaces (BE10) into the interfaces table for device_id."""
    saved: list[InterfaceRow] = []
    for iface in interfaces:
        row = (
            session.query(InterfaceRow)
            .filter_by(device_id=device_id, name=iface.name)
            .one_or_none()
        )
        if row is None:
            row = InterfaceRow(device_id=device_id, name=iface.name)
            session.add(row)
        row.description = iface.description
        row.ip_address = iface.ip_address
        row.mac_address = iface.mac_address
        row.admin_up = iface.admin_status == "up"
        row.oper_up = iface.oper_status == "up"
        row.speed_mbps = iface.speed_mbps
        saved.append(row)
    session.commit()
    return saved
