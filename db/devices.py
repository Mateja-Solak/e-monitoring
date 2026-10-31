from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from db.models import Device, utcnow


def get_or_create_device(session: Session, host: str, hostname: Optional[str] = None) -> Device:
    """Look up a device by its unique host (IP/DNS), creating it if this is the first time
    it's been seen (BE12 topology discovery)."""
    device = session.query(Device).filter_by(host=host).one_or_none()
    if device is None:
        device = Device(host=host, hostname=hostname)
        session.add(device)
    elif hostname and not device.hostname:
        device.hostname = hostname
    device.last_seen = utcnow()
    session.commit()
    return device
