from __future__ import annotations

import socket
import time
from typing import Optional

from ncclient import manager
from ncclient.operations.errors import TimeoutExpiredError
from ncclient.transport.errors import AuthenticationError, SSHError, TransportError

from drivers.base import (
    Counters,
    DeviceDriver,
    DeviceFacts,
    DriverConnectionError,
    DriverError,
    DriverNotSupportedError,
    DriverTimeoutError,
    Interface,
    Neighbor,
)


class NetconfDriver(DeviceDriver):
    """NETCONF DeviceDriver (ncclient), for reading capabilities/config via YANG."""

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        timeout: int = 10,
        port: int = 830,
        hostkey_verify: bool = False,
    ):
        super().__init__(host, username, password, timeout)
        self.port = port
        self.hostkey_verify = hostkey_verify

    def connect(self) -> None:
        started = time.monotonic()
        try:
            self._session = manager.connect(
                host=self.host,
                port=self.port,
                username=self.username,
                password=self.password,
                timeout=self.timeout,
                hostkey_verify=self.hostkey_verify,
                look_for_keys=False,
                allow_agent=False,
                device_params={"name": "default"},
            )
        except AuthenticationError as exc:
            raise DriverConnectionError(
                f"NETCONF: pogrešni kredencijali za {self.username}@{self.host}:{self.port}"
            ) from exc
        except (SSHError, TransportError, socket.error, OSError) as exc:
            elapsed = time.monotonic() - started
            if elapsed >= self.timeout * 0.9:
                raise DriverTimeoutError(
                    f"NETCONF: {self.host}:{self.port} nije odgovorio u roku od {self.timeout}s"
                ) from exc
            raise DriverConnectionError(
                f"NETCONF: uređaj {self.host}:{self.port} nije dostupan ({exc})"
            ) from exc
        self._session.timeout = self.timeout

    def disconnect(self) -> None:
        if self._session is not None:
            try:
                self._session.close_session()
            finally:
                self._session = None

    def get_capabilities(self) -> list[str]:
        if self._session is None:
            raise DriverConnectionError(
                "NETCONF: konekcija nije otvorena, pozovite connect() prije čitanja capabilities"
            )
        return list(self._session.server_capabilities)

    def get(self, filter: Optional[tuple[str, str]] = None) -> str:
        if self._session is None:
            raise DriverConnectionError(
                "NETCONF: konekcija nije otvorena, pozovite connect() prije get operacije"
            )
        try:
            reply = self._session.get(filter=filter)
        except TimeoutExpiredError as exc:
            raise DriverTimeoutError(
                f"NETCONF: get na {self.host} nije izvršen u roku od {self.timeout}s"
            ) from exc
        except Exception as exc:
            raise DriverError(f"NETCONF: get na {self.host} nije uspio ({exc})") from exc
        return reply.data_xml

    def get_config(self, source: str = "running", filter: Optional[tuple[str, str]] = None) -> str:
        if self._session is None:
            raise DriverConnectionError(
                "NETCONF: konekcija nije otvorena, pozovite connect() prije get-config operacije"
            )
        try:
            reply = self._session.get_config(source=source, filter=filter)
        except TimeoutExpiredError as exc:
            raise DriverTimeoutError(
                f"NETCONF: get-config na {self.host} nije izvršen u roku od {self.timeout}s"
            ) from exc
        except Exception as exc:
            raise DriverError(f"NETCONF: get-config na {self.host} nije uspio ({exc})") from exc
        return reply.data_xml

    def get_facts(self) -> DeviceFacts:
        raise DriverNotSupportedError("NetconfDriver.get_facts nije implementiran")

    def get_interfaces(self) -> list[Interface]:
        raise DriverNotSupportedError("NetconfDriver.get_interfaces nije implementiran")

    def get_neighbors(self) -> list[Neighbor]:
        raise DriverNotSupportedError("NetconfDriver.get_neighbors nije implementiran")

    def get_counters(self) -> list[Counters]:
        raise DriverNotSupportedError("NetconfDriver.get_counters nije implementiran")

    def apply_failover(self, target_interface: str) -> bool:
        raise DriverNotSupportedError("NetconfDriver.apply_failover nije implementiran")

    def apply_failback(self, target_interface: str) -> bool:
        raise DriverNotSupportedError("NetconfDriver.apply_failback nije implementiran")
