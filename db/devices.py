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


def list_devices(session: Session) -> list[Device]:
    return session.query(Device).order_by(Device.hostname, Device.host).all()


def create_device(
    session: Session,
    *,
    host: str,
    hostname: Optional[str] = None,
    protocol: str = "SSH",
    ssh_port: int = 22,
    netconf_port: int = 830,
    vendor: Optional[str] = None,
    model: Optional[str] = None,
    os_version: Optional[str] = None,
    driver: Optional[str] = None,
) -> Device:
    """Create a device row from the add/edit screen (FE02)."""
    device = Device(
        host=host,
        hostname=hostname,
        protocol=protocol,
        ssh_port=ssh_port,
        netconf_port=netconf_port,
        vendor=vendor,
        model=model,
        os_version=os_version,
        driver=driver,
    )
    session.add(device)
    session.commit()
    return device


def update_device(
    session: Session,
    device_id: int,
    *,
    host: str,
    hostname: Optional[str] = None,
    protocol: str = "SSH",
    ssh_port: int = 22,
    netconf_port: int = 830,
    vendor: Optional[str] = None,
    model: Optional[str] = None,
    os_version: Optional[str] = None,
    driver: Optional[str] = None,
) -> Device:
    """Update an existing device row from the add/edit screen (FE02)."""
    device = session.get(Device, device_id)
    if device is None:
        raise ValueError(f"Uređaj sa id={device_id} ne postoji")
    device.host = host
    device.hostname = hostname
    device.protocol = protocol
    device.ssh_port = ssh_port
    device.netconf_port = netconf_port
    device.vendor = vendor
    device.model = model
    device.os_version = os_version
    device.driver = driver
    session.commit()
    return device


def delete_device(session: Session, device_id: int) -> bool:
    device = session.get(Device, device_id)
    if device is None:
        return False
    session.delete(device)
    session.commit()
    return True
