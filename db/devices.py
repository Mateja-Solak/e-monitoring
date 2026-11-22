from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from db.models import Device, utcnow
from db.models import Interface as InterfaceRow


def _short_hostname(name: str) -> str:
    """"R2.lab.local" -> "r2": LLDP/CDP javljaju FQDN, a korisnik uređaj često nazove kratko."""
    return name.split(".", 1)[0].casefold()


def find_device_for_neighbor(
    session: Session, hostname: Optional[str], ip: Optional[str]
) -> Optional[Device]:
    """Find the already-known device behind an LLDP/CDP neighbor entry (BE11/BE12).

    The advertised address is not necessarily the device's management IP: IOS-XE puts the
    IP of the port the frame left on into LLDP/CDP (R3 seen over R1 Gi3 reports 10.0.13.2,
    not 192.168.245.13). So, in order: a device whose host is that IP, a device that owns an
    interface with that IP, then a device whose hostname matches (exact, then without the
    domain part). Returns None when the neighbor is not known yet.
    """
    if ip:
        device = session.query(Device).filter_by(host=ip).one_or_none()
        if device is not None:
            return device
        rows = session.query(InterfaceRow).filter(InterfaceRow.ip_address.like(f"{ip}%")).all()
        for row in rows:
            if row.ip_address.split("/", 1)[0] == ip:
                return row.device

    if hostname:
        named = [d for d in session.query(Device).filter(Device.hostname.isnot(None)).all()]
        exact = [d for d in named if d.hostname == hostname]
        if len(exact) == 1:
            return exact[0]
        short = _short_hostname(hostname)
        same_short = [d for d in named if _short_hostname(d.hostname) == short]
        if len(same_short) == 1:
            return same_short[0]
    return None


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
