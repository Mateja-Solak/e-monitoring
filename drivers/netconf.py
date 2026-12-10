from __future__ import annotations

import ipaddress
import socket
import time
from typing import Optional
from xml.etree import ElementTree as ET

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

CISCO_NATIVE_NS = "http://cisco.com/ns/yang/Cisco-IOS-XE-native"
NETCONF_BASE_NS = "urn:ietf:params:xml:ns:netconf:base:1.0"


def _prefix_to_network_mask(destination_network: str) -> tuple[str, str]:
    """'172.16.2.0/24' -> ('172.16.2.0', '255.255.255.0')."""
    net = ipaddress.ip_network(destination_network, strict=False)
    return str(net.network_address), str(net.netmask)


def _static_route_edit_config(prefix: str, mask: str, next_hop: str, delete: bool = False) -> str:
    """Build edit-config XML for one next-hop of a Cisco-IOS-XE-native static route.

    In Cisco-IOS-XE-native the route list is keyed by (prefix, mask) and next-hops are a
    nested fwd-list keyed by fwd. The primary route (e.g. 172.16.2.0/24 via 10.0.12.2)
    and the failover route (same prefix via 10.0.13.2) are therefore the SAME list entry,
    so a delete must target only the failover fwd-list entry - deleting the whole
    ip-route-interface-forwarding-list entry would also remove the primary route.

    The payload is rooted in <config> (base namespace): ncclient's edit_config rejects
    anything else with XMLError before sending it to the device.
    """
    op_attr = ' nc:operation="delete"' if delete else ""
    return (
        f'<config xmlns="{NETCONF_BASE_NS}" xmlns:nc="{NETCONF_BASE_NS}">'
        f'<native xmlns="{CISCO_NATIVE_NS}">'
        "<ip><route>"
        "<ip-route-interface-forwarding-list>"
        f"<prefix>{prefix}</prefix><mask>{mask}</mask>"
        f"<fwd-list{op_attr}><fwd>{next_hop}</fwd></fwd-list>"
        "</ip-route-interface-forwarding-list>"
        "</route></ip></native></config>"
    )


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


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
        destination_network: Optional[str] = None,
        next_hop: Optional[str] = None,
    ):
        super().__init__(host, username, password, timeout)
        self.port = port
        self.hostkey_verify = hostkey_verify
        # Floating static route switched on apply_failover/apply_failback (BE15).
        self.destination_network = destination_network
        self.next_hop = next_hop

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
        """Close the session, never raising: when the device went away mid-session,
        close-session itself times out, and that must not replace the original error
        (or, worse, escape the DriverError handling of the caller and kill polling)."""
        if self._session is not None:
            try:
                self._session.close_session()
            except Exception:  # noqa: BLE001 -- best effort, session is dead anyway
                pass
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

    def _apply_static_route_change(self, config: str) -> None:
        if self._session is None:
            raise DriverConnectionError(
                "NETCONF: konekcija nije otvorena, pozovite connect() prije izmjene rute"
            )
        supports_candidate = ":candidate" in self._session.server_capabilities
        try:
            if supports_candidate:
                self._session.edit_config(target="candidate", config=config)
                self._session.validate(source="candidate")
                self._session.commit()
            else:
                self._session.edit_config(target="running", config=config, error_option="rollback-on-error")
        except TimeoutExpiredError as exc:
            raise DriverTimeoutError(
                f"NETCONF: izmjena rute na {self.host} nije izvršena u roku od {self.timeout}s"
            ) from exc
        except Exception as exc:
            if supports_candidate:
                try:
                    self._session.discard_changes()
                except Exception:
                    pass
            raise DriverError(f"NETCONF: izmjena rute na {self.host} nije uspjela ({exc})") from exc

    def _static_route_exists(self, prefix: str, mask: str, next_hop: str) -> bool:
        """True if prefix/mask has next_hop in its fwd-list (other next-hops are ignored)."""
        xml_text = self.get(filter=("subtree", f'<native xmlns="{CISCO_NATIVE_NS}"><ip><route/></ip></native>'))
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as exc:
            raise DriverError(f"NETCONF: neočekivan XML izlaz sa {self.host} ({exc})") from exc
        for entry in root.iter():
            if _local(entry.tag) != "ip-route-interface-forwarding-list":
                continue
            entry_prefix = next((c.text for c in entry if _local(c.tag) == "prefix"), None)
            entry_mask = next((c.text for c in entry if _local(c.tag) == "mask"), None)
            if entry_prefix != prefix or entry_mask != mask:
                continue
            for fwd_entry in entry:
                if _local(fwd_entry.tag) != "fwd-list":
                    continue
                fwd = next((c.text for c in fwd_entry if _local(c.tag) == "fwd"), None)
                if fwd == next_hop:
                    return True
        return False

    def _require_route_config(self) -> tuple[str, str]:
        if not self.destination_network or not self.next_hop:
            raise DriverNotSupportedError(
                "NETCONF: apply_failover/apply_failback zahtijeva destination_network i "
                "next_hop konfigurisane na NetconfDriver-u"
            )
        return self.destination_network, self.next_hop

    def apply_failover(self, target_interface: str) -> bool:
        """Switch traffic to the secondary path (target_interface) by adding a floating
        static route to self.destination_network via self.next_hop."""
        destination_network, next_hop = self._require_route_config()
        prefix, mask = _prefix_to_network_mask(destination_network)
        self._apply_static_route_change(_static_route_edit_config(prefix, mask, next_hop))

        if not self._static_route_exists(prefix, mask, next_hop):
            try:
                self._apply_static_route_change(_static_route_edit_config(prefix, mask, next_hop, delete=True))
            except DriverError:
                pass
            raise DriverError(
                f"NETCONF: apply_failover na {self.host} nije potvrđen nakon izmjene, promjena poništena"
            )
        return True

    def apply_failback(self, target_interface: str) -> bool:
        """Revert a previously applied failover by removing only the failover next-hop
        (self.next_hop) from the static route; the primary next-hop stays untouched."""
        destination_network, next_hop = self._require_route_config()
        prefix, mask = _prefix_to_network_mask(destination_network)
        self._apply_static_route_change(_static_route_edit_config(prefix, mask, next_hop, delete=True))

        if self._static_route_exists(prefix, mask, next_hop):
            raise DriverError(
                f"NETCONF: apply_failback na {self.host} nije potvrđen, ruta je i dalje prisutna"
            )
        return True
