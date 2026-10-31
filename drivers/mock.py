from __future__ import annotations

from drivers.base import (
    Counters,
    DeviceDriver,
    DeviceFacts,
    DriverConnectionError,
    Interface,
    Neighbor,
)


class MockDriver(DeviceDriver):
    """Fake driver returning static test data, for use before real vendor drivers exist."""

    def __init__(
        self,
        host: str = "mock-host",
        username: str = "mock",
        password: str = "mock",
        timeout: int = 10,
        fail_on_connect: bool = False,
    ):
        super().__init__(host, username, password, timeout)
        self.fail_on_connect = fail_on_connect
        self._connected = False

    def connect(self) -> None:
        if self.fail_on_connect:
            raise DriverConnectionError(f"MockDriver: simulated connection failure to {self.host}")
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    def get_facts(self) -> DeviceFacts:
        return DeviceFacts(
            vendor="MockVendor",
            model="MockRouter-1000",
            os_version="1.0.0-mock",
            hostname="mock-r1",
            serial_number="MOCK123456",
            uptime="10 weeks, 2 days",
        )

    def get_interfaces(self) -> list[Interface]:
        return [
            Interface(
                name="GigabitEthernet1",
                admin_status="up",
                oper_status="up",
                ip_address="192.0.2.1",
                mac_address="00:11:22:33:44:55",
                mtu=1500,
                speed_mbps=1000,
                description="WAN",
            ),
            Interface(
                name="GigabitEthernet2",
                admin_status="up",
                oper_status="down",
                ip_address="192.0.2.2",
                mac_address="00:11:22:33:44:56",
                mtu=1500,
                speed_mbps=1000,
                description="LAN",
            ),
        ]

    def get_neighbors(self) -> list[Neighbor]:
        return [
            Neighbor(
                local_interface="GigabitEthernet1",
                remote_hostname="mock-r2",
                remote_interface="GigabitEthernet3",
                protocol="cdp",
                capabilities=["router"],
            ),
        ]

    def get_counters(self) -> list[Counters]:
        return [
            Counters(
                interface="GigabitEthernet1",
                rx_bytes=123456,
                tx_bytes=654321,
                rx_packets=1000,
                tx_packets=900,
            ),
            Counters(
                interface="GigabitEthernet2",
                rx_bytes=0,
                tx_bytes=0,
                rx_packets=0,
                tx_packets=0,
            ),
        ]

    def apply_failover(self, target_interface: str, destination_network: str, next_hop: str) -> bool:
        return True

    def apply_failback(self, target_interface: str, destination_network: str, next_hop: str) -> bool:
        return True
