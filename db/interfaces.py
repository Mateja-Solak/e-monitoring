from __future__ import annotations

from sqlalchemy.orm import Session

from db.models import Interface as InterfaceRow
from drivers.base import Interface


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
