from __future__ import annotations

import socket

from netmiko import ConnectHandler
from netmiko.exceptions import NetmikoAuthenticationException, NetmikoTimeoutException

from drivers.base import (
    Counters,
    DeviceDriver,
    DeviceFacts,
    DriverConnectionError,
    DriverNotSupportedError,
    DriverTimeoutError,
    Interface,
    Neighbor,
)


class SSHDriver(DeviceDriver):
    """Generic SSH DeviceDriver (netmiko/paramiko), used as primary or backup access."""

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        timeout: int = 10,
        port: int = 22,
        device_type: str = "cisco_ios",
    ):
        super().__init__(host, username, password, timeout)
        self.port = port
        self.device_type = device_type

    def connect(self) -> None:
        try:
            self._session = ConnectHandler(
                device_type=self.device_type,
                host=self.host,
                port=self.port,
                username=self.username,
                password=self.password,
                timeout=self.timeout,
                conn_timeout=self.timeout,
            )
        except NetmikoAuthenticationException as exc:
            raise DriverConnectionError(
                f"SSH: pogrešni kredencijali za {self.username}@{self.host}:{self.port}"
            ) from exc
        except NetmikoTimeoutException as exc:
            raise DriverTimeoutError(
                f"SSH: {self.host}:{self.port} nije odgovorio u roku od {self.timeout}s"
            ) from exc
        except (socket.error, OSError) as exc:
            raise DriverConnectionError(
                f"SSH: uređaj {self.host}:{self.port} nije dostupan ({exc})"
            ) from exc

    def disconnect(self) -> None:
        if self._session is not None:
            try:
                self._session.disconnect()
            except Exception:  # noqa: BLE001 -- best effort, isto kao NetconfDriver.disconnect
                pass
            finally:
                self._session = None

    def execute_command(self, command: str) -> str:
        if self._session is None:
            raise DriverConnectionError(
                "SSH: konekcija nije otvorena, pozovite connect() prije izvršavanja komandi"
            )
        try:
            return self._session.send_command(command)
        except NetmikoTimeoutException as exc:
            raise DriverTimeoutError(
                f"SSH: komanda '{command}' na {self.host} nije izvršena u roku od {self.timeout}s"
            ) from exc

    def get_facts(self) -> DeviceFacts:
        raise DriverNotSupportedError("SSHDriver.get_facts nije implementiran")

    def get_interfaces(self) -> list[Interface]:
        raise DriverNotSupportedError("SSHDriver.get_interfaces nije implementiran")

    def get_neighbors(self) -> list[Neighbor]:
        raise DriverNotSupportedError("SSHDriver.get_neighbors nije implementiran")

    def get_counters(self) -> list[Counters]:
        raise DriverNotSupportedError("SSHDriver.get_counters nije implementiran")

    def apply_failover(self, target_interface: str) -> bool:
        raise DriverNotSupportedError("SSHDriver.apply_failover nije implementiran")

    def apply_failback(self, target_interface: str) -> bool:
        raise DriverNotSupportedError("SSHDriver.apply_failback nije implementiran")
