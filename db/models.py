from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


# --------------------------------------------------------------------------
# Enum vrijednosti (cuvaju se kao tekst u bazi)
# --------------------------------------------------------------------------
class FailbackMode(str, Enum):
    AUTO = "auto"
    MANUAL = "manual"


class FailoverState(str, Enum):
    NORMAL = "normal"                # saobracaj ide primarnim linkom
    PRIMARY_DOWN = "primary_down"    # pad primarnog potvrdjen, failover u toku (BE14)
    FAILED_OVER = "failed_over"      # saobracaj prebacen na sekundarni
    RECOVERING = "recovering"        # primarni stabilan, ceka se failback (BE16)


class EventLevel(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class EventType(str, Enum):
    LINK_DOWN = "link_down"
    LINK_UP = "link_up"
    FAILOVER = "failover"
    FAILBACK = "failback"
    CONNECTION_ERROR = "connection_error"
    DEVICE_DISCOVERED = "device_discovered"


# --------------------------------------------------------------------------
# devices
# --------------------------------------------------------------------------
class Device(Base):
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(primary_key=True)
    hostname: Mapped[str | None] = mapped_column(String(255))
    host: Mapped[str] = mapped_column(String(255), unique=True)  # IP ili DNS ime
    ssh_port: Mapped[int] = mapped_column(Integer, default=22)
    netconf_port: Mapped[int] = mapped_column(Integer, default=830)
    protocol: Mapped[str] = mapped_column(String(16), default="SSH")  # FE02 - preferovan protokol
    vendor: Mapped[str | None] = mapped_column(String(64))       # BE06
    model: Mapped[str | None] = mapped_column(String(64))
    os_version: Mapped[str | None] = mapped_column(String(64))
    driver: Mapped[str | None] = mapped_column(String(64))       # ime drivera iz BE03
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    interfaces: Mapped[list[Interface]] = relationship(
        back_populates="device", cascade="all, delete-orphan"
    )


# --------------------------------------------------------------------------
# interfaces
# --------------------------------------------------------------------------
class Interface(Base):
    __tablename__ = "interfaces"
    __table_args__ = (UniqueConstraint("device_id", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(64))               # npr. GigabitEthernet2
    description: Mapped[str | None] = mapped_column(String(255))
    ip_address: Mapped[str | None] = mapped_column(String(64))  # npr. 10.0.12.1/30
    mac_address: Mapped[str | None] = mapped_column(String(32))
    admin_up: Mapped[bool | None]
    oper_up: Mapped[bool | None]
    speed_mbps: Mapped[int | None]
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    device: Mapped[Device] = relationship(back_populates="interfaces")


# --------------------------------------------------------------------------
# credentials (BE09 - lozinka je uvijek sifrovana, nikad u citljivom obliku)
# --------------------------------------------------------------------------
class Credential(Base):
    __tablename__ = "credentials"

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), unique=True
    )
    username: Mapped[str] = mapped_column(String(128))
    encrypted_password: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )

    device: Mapped[Device] = relationship()


# --------------------------------------------------------------------------
# links (ivice grafa topologije, iz LLDP/CDP - BE11/BE12)
# --------------------------------------------------------------------------
class Link(Base):
    __tablename__ = "links"
    __table_args__ = (
        UniqueConstraint("a_interface_id", "b_interface_id"),
        CheckConstraint("a_interface_id <> b_interface_id", name="ck_link_not_self"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    a_interface_id: Mapped[int] = mapped_column(ForeignKey("interfaces.id", ondelete="CASCADE"))
    b_interface_id: Mapped[int] = mapped_column(ForeignKey("interfaces.id", ondelete="CASCADE"))
    discovered_via: Mapped[str] = mapped_column(String(8))      # "lldp" ili "cdp"
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    a_interface: Mapped[Interface] = relationship(foreign_keys=[a_interface_id])
    b_interface: Mapped[Interface] = relationship(foreign_keys=[b_interface_id])


# --------------------------------------------------------------------------
# failover_pairs (FE07 ih pravi, BE14 state machine ih koristi)
# --------------------------------------------------------------------------
class FailoverPair(Base):
    __tablename__ = "failover_pairs"
    __table_args__ = (
        CheckConstraint(
            "primary_interface_id <> secondary_interface_id",
            name="ck_pair_different_interfaces",
        ),
        CheckConstraint("hold_down_s >= 0", name="ck_pair_hold_down"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    primary_interface_id: Mapped[int] = mapped_column(
        ForeignKey("interfaces.id", ondelete="CASCADE")
    )
    secondary_interface_id: Mapped[int] = mapped_column(
        ForeignKey("interfaces.id", ondelete="CASCADE")
    )
    failback_mode: Mapped[FailbackMode] = mapped_column(
        SAEnum(FailbackMode, native_enum=False), default=FailbackMode.AUTO
    )
    hold_down_s: Mapped[int] = mapped_column(Integer, default=30)
    state: Mapped[FailoverState] = mapped_column(
        SAEnum(FailoverState, native_enum=False), default=FailoverState.NORMAL
    )
    state_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # Floating static route switched by NetconfDriver.apply_failover/apply_failback (BE15/FE08).
    destination_network: Mapped[str | None] = mapped_column(String(64))
    next_hop: Mapped[str | None] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    device: Mapped[Device] = relationship()
    primary_interface: Mapped[Interface] = relationship(foreign_keys=[primary_interface_id])
    secondary_interface: Mapped[Interface] = relationship(foreign_keys=[secondary_interface_id])


# --------------------------------------------------------------------------
# events (BE17)
# --------------------------------------------------------------------------
class Event(Base):
    __tablename__ = "events"
    __table_args__ = (
        Index("ix_events_ts", "ts"),
        Index("ix_events_device_ts", "device_id", "ts"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    device_id: Mapped[int | None] = mapped_column(ForeignKey("devices.id", ondelete="SET NULL"))
    interface_id: Mapped[int | None] = mapped_column(
        ForeignKey("interfaces.id", ondelete="SET NULL")
    )
    type: Mapped[EventType] = mapped_column(SAEnum(EventType, native_enum=False))
    level: Mapped[EventLevel] = mapped_column(
        SAEnum(EventLevel, native_enum=False), default=EventLevel.INFO
    )
    message: Mapped[str] = mapped_column(String(1000))


# --------------------------------------------------------------------------
# traffic_samples (BE13 upisuje svakih nekoliko sekundi; brisu se nakon 7 dana)
# Nije na kartici BE08 - dogovoriti s Matejom.
# --------------------------------------------------------------------------
class TrafficSample(Base):
    __tablename__ = "traffic_samples"
    __table_args__ = (Index("ix_traffic_iface_ts", "interface_id", "ts"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    interface_id: Mapped[int] = mapped_column(ForeignKey("interfaces.id", ondelete="CASCADE"))
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    in_octets: Mapped[int]       # sirovi brojaci s uredjaja
    out_octets: Mapped[int]
    in_bps: Mapped[float | None]  # izracunato iz razlike dva uzorka
    out_bps: Mapped[float | None]