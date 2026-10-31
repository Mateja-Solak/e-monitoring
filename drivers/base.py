from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional


class DriverError(Exception):
    """Base exception for all DeviceDriver errors."""


class DriverConnectionError(DriverError):
    """Raised when a connection to the device cannot be established or is lost."""


class DriverTimeoutError(DriverError):
    """Raised when the device does not respond within the configured timeout."""


class DriverNotSupportedError(DriverError):
    """Raised when the requested operation is not supported by the device/platform."""


@dataclass
class DeviceFacts:
    vendor: str
    model: str
    os_version: str
    hostname: str
    serial_number: Optional[str] = None
    uptime: Optional[str] = None


@dataclass
class Interface:
    name: str
    admin_status: str
    oper_status: str
    ip_address: Optional[str] = None
    mac_address: Optional[str] = None
    mtu: Optional[int] = None
    speed_mbps: Optional[int] = None
    description: Optional[str] = None


@dataclass
class Neighbor:
    local_interface: str
    remote_hostname: str
    remote_interface: str
    protocol: str
    remote_management_ip: Optional[str] = None
    capabilities: list[str] = field(default_factory=list)


@dataclass
class Counters:
    interface: str
    rx_bytes: int
    tx_bytes: int
    rx_packets: int
    tx_packets: int
    rx_errors: int = 0
    tx_errors: int = 0
    rx_discards: int = 0
    tx_discards: int = 0


class DeviceDriver(ABC):
    def __init__(self, host: str, username: str, password: str, timeout: int = 10):
        self.host = host
        self.username = username
        self.password = password
        self.timeout = timeout
        self._session = None

    def __enter__(self) -> "DeviceDriver":
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.disconnect()

    @abstractmethod
    def connect(self) -> None:
        """Open a session with the device.

        Raises:
            DriverConnectionError: if the session cannot be established.
            DriverTimeoutError: if the device does not respond in time.
        """

    @abstractmethod
    def disconnect(self) -> None:
        """Close the session with the device."""

    @abstractmethod
    def get_facts(self) -> DeviceFacts:
        """Return vendor/model/OS/hostname info for the device."""

    @abstractmethod
    def get_interfaces(self) -> list[Interface]:
        """Return all interfaces on the device."""

    @abstractmethod
    def get_neighbors(self) -> list[Neighbor]:
        """Return LLDP/CDP neighbors. Empty list if neighbor discovery is disabled."""

    @abstractmethod
    def get_counters(self) -> list[Counters]:
        """Return per-interface traffic counters."""

    @abstractmethod
    def apply_failover(self, target_interface: str, destination_network: str, next_hop: str) -> bool:
        """Apply failover: route destination_network via next_hop, reachable through target_interface.

        Returns:
            True on success.

        Raises:
            DriverError (or a subclass) if the failover could not be applied.
        """

    @abstractmethod
    def apply_failback(self, target_interface: str, destination_network: str, next_hop: str) -> bool:
        """Revert a previously applied failover for destination_network/next_hop/target_interface.

        Returns:
            True on success.

        Raises:
            DriverError (or a subclass) if the failback could not be applied.
        """
