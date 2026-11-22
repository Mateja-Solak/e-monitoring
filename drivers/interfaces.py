from __future__ import annotations

import re
from typing import Optional
from xml.etree import ElementTree as ET

from drivers.base import Counters, DriverError, DriverNotSupportedError, Interface
from drivers.netconf import NetconfDriver
from drivers.ssh import SSHDriver
from drivers.yang_models import extract_module_name

IETF_INTERFACES_NS = "urn:ietf:params:xml:ns:yang:ietf-interfaces"
OPENCONFIG_INTERFACES_NS = "http://openconfig.net/yang/interfaces"

# openconfig-if-ethernet port-speed identities -> Mbps
_OPENCONFIG_SPEED_MBPS = {
    "SPEED_10MB": 10,
    "SPEED_100MB": 100,
    "SPEED_1GB": 1000,
    "SPEED_10GB": 10000,
    "SPEED_25GB": 25000,
    "SPEED_40GB": 40000,
    "SPEED_100GB": 100000,
}

_IFACE_HEADER_RE = re.compile(
    r"^(?P<name>\S+) is (?P<admin>administratively down|up|down), "
    r"line protocol is (?P<oper>up|down)",
    re.MULTILINE,
)
_DESCRIPTION_RE = re.compile(r"Description:\s*(.+)")
_MAC_RE = re.compile(r"address is ([0-9a-fA-F.]+)")
_IP_RE = re.compile(r"Internet address is ([\d.]+)/\d+")
_BW_RE = re.compile(r"BW (\d+) Kbit/sec")
_IN_RE = re.compile(r"(\d+) packets input, (\d+) bytes")
_OUT_RE = re.compile(r"(\d+) packets output, (\d+) bytes")
_IN_ERRORS_RE = re.compile(r"(\d+) input errors")
_OUT_ERRORS_RE = re.compile(r"(\d+) output errors")
_OUT_DROPS_RE = re.compile(r"Total output drops: (\d+)")


def _local(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _child_text(element: ET.Element, name: str) -> Optional[str]:
    for child in element:
        if _local(child.tag) == name:
            return (child.text or "").strip() or None
    return None


def _find_descendant(element: ET.Element, name: str) -> Optional[ET.Element]:
    for child in element.iter():
        if _local(child.tag) == name:
            return child
    return None


def _parse_xml(xml_text: str) -> ET.Element:
    try:
        return ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise DriverError(f"neočekivan XML izlaz sa uređaja ({exc})") from exc


def _parse_ietf_interfaces(*xml_texts: str) -> tuple[list[Interface], list[Counters]]:
    """Parse ietf-interfaces replies, merging /interfaces and /interfaces-state by name.

    IOS-XE 17.3 (CSR1000v in the GNS3 lab) returns only configuration under /interfaces
    (name, description, enabled, ipv4) and keeps operational data (admin-status,
    oper-status, phys-address, speed, statistics) in the deprecated /interfaces-state
    subtree. Newer NMDA devices put everything under /interfaces. Either layout, or both
    replies passed as separate xml_texts, yields one Interface per name.
    """
    by_name: dict[str, list[ET.Element]] = {}
    for xml_text in xml_texts:
        root = _parse_xml(xml_text)
        for container in root.iter():
            if _local(container.tag) not in ("interfaces", "interfaces-state"):
                continue
            for iface_el in container:
                if _local(iface_el.tag) != "interface":
                    continue
                name = _child_text(iface_el, "name")
                if name:
                    by_name.setdefault(name, []).append(iface_el)

    interfaces: list[Interface] = []
    counters: list[Counters] = []

    for name, elements in by_name.items():

        def leaf(leaf_name: str) -> Optional[str]:
            for element in elements:
                value = _child_text(element, leaf_name)
                if value:
                    return value
            return None

        def descendant(tag: str) -> Optional[ET.Element]:
            for element in elements:
                found = _find_descendant(element, tag)
                if found is not None:
                    return found
            return None

        speed_text = leaf("speed")
        speed_mbps = int(speed_text) // 1_000_000 if speed_text else None

        ip_address = None
        ipv4_el = descendant("ipv4")
        if ipv4_el is not None:
            address_el = _find_descendant(ipv4_el, "address")
            if address_el is not None:
                ip_address = _child_text(address_el, "ip")

        interfaces.append(
            Interface(
                name=name,
                admin_status=leaf("admin-status") or "unknown",
                oper_status=leaf("oper-status") or "unknown",
                ip_address=ip_address,
                mac_address=leaf("phys-address"),
                speed_mbps=speed_mbps,
                description=leaf("description"),
            )
        )

        stats_el = descendant("statistics")
        if stats_el is not None:

            def stat(leaf_name: str) -> int:
                value = _child_text(stats_el, leaf_name)
                return int(value) if value else 0

            counters.append(
                Counters(
                    interface=name,
                    rx_bytes=stat("in-octets"),
                    tx_bytes=stat("out-octets"),
                    rx_packets=stat("in-unicast-pkts"),
                    tx_packets=stat("out-unicast-pkts"),
                    rx_errors=stat("in-errors"),
                    tx_errors=stat("out-errors"),
                    rx_discards=stat("in-discards"),
                    tx_discards=stat("out-discards"),
                )
            )

    return interfaces, counters


def _parse_openconfig_interfaces(xml_text: str) -> tuple[list[Interface], list[Counters]]:
    root = _parse_xml(xml_text)
    interfaces: list[Interface] = []
    counters: list[Counters] = []

    for iface_el in root.iter():
        if _local(iface_el.tag) != "interface":
            continue
        name = _child_text(iface_el, "name")
        if not name:
            continue

        state_el = _find_descendant(iface_el, "state")
        if state_el is None:
            state_el = iface_el
        admin_status = (_child_text(state_el, "admin-status") or "unknown").lower()
        oper_status = (_child_text(state_el, "oper-status") or "unknown").lower()
        description = _child_text(state_el, "description")

        mac_el = _find_descendant(iface_el, "mac-address")
        mac_address = mac_el.text.strip() if mac_el is not None and mac_el.text else None

        speed_mbps = None
        speed_el = _find_descendant(iface_el, "port-speed")
        if speed_el is None:
            speed_el = _find_descendant(iface_el, "negotiated-port-speed")
        if speed_el is not None and speed_el.text:
            speed_mbps = _OPENCONFIG_SPEED_MBPS.get(_local(speed_el.text.strip()))

        ip_address = None
        ip_el = _find_descendant(iface_el, "ipv4")
        if ip_el is not None:
            address_el = _find_descendant(ip_el, "address")
            if address_el is not None:
                ip_address = _child_text(address_el, "ip")

        interfaces.append(
            Interface(
                name=name,
                admin_status=admin_status,
                oper_status=oper_status,
                ip_address=ip_address,
                mac_address=mac_address,
                speed_mbps=speed_mbps,
                description=description,
            )
        )

        counters_el = _find_descendant(state_el, "counters")
        if counters_el is not None:

            def stat(leaf: str) -> int:
                value = _child_text(counters_el, leaf)
                return int(value) if value else 0

            counters.append(
                Counters(
                    interface=name,
                    rx_bytes=stat("in-octets"),
                    tx_bytes=stat("out-octets"),
                    rx_packets=stat("in-pkts"),
                    tx_packets=stat("out-pkts"),
                    rx_errors=stat("in-errors"),
                    tx_errors=stat("out-errors"),
                    rx_discards=stat("in-discards"),
                    tx_discards=stat("out-discards"),
                )
            )

    return interfaces, counters


def _parse_show_interfaces(output: str) -> tuple[list[Interface], list[Counters]]:
    interfaces: list[Interface] = []
    counters: list[Counters] = []

    headers = list(_IFACE_HEADER_RE.finditer(output))
    for i, header in enumerate(headers):
        name = header.group("name")
        admin_status = "down" if header.group("admin") == "administratively down" else "up"
        oper_status = header.group("oper")
        block_end = headers[i + 1].start() if i + 1 < len(headers) else len(output)
        block = output[header.end():block_end]

        description_match = _DESCRIPTION_RE.search(block)
        mac_match = _MAC_RE.search(block)
        ip_match = _IP_RE.search(block)
        bw_match = _BW_RE.search(block)

        interfaces.append(
            Interface(
                name=name,
                admin_status=admin_status,
                oper_status=oper_status,
                ip_address=ip_match.group(1) if ip_match else None,
                mac_address=mac_match.group(1) if mac_match else None,
                mtu=None,
                speed_mbps=int(bw_match.group(1)) // 1000 if bw_match else None,
                description=description_match.group(1).strip() if description_match else None,
            )
        )

        in_match = _IN_RE.search(block)
        out_match = _OUT_RE.search(block)
        in_errors_match = _IN_ERRORS_RE.search(block)
        out_errors_match = _OUT_ERRORS_RE.search(block)
        out_drops_match = _OUT_DROPS_RE.search(block)

        counters.append(
            Counters(
                interface=name,
                rx_bytes=int(in_match.group(2)) if in_match else 0,
                tx_bytes=int(out_match.group(2)) if out_match else 0,
                rx_packets=int(in_match.group(1)) if in_match else 0,
                tx_packets=int(out_match.group(1)) if out_match else 0,
                rx_errors=int(in_errors_match.group(1)) if in_errors_match else 0,
                tx_errors=int(out_errors_match.group(1)) if out_errors_match else 0,
                rx_discards=0,
                tx_discards=int(out_drops_match.group(1)) if out_drops_match else 0,
            )
        )

    return interfaces, counters


def enumerate_interfaces(
    host: str,
    username: str,
    password: str,
    timeout: int = 10,
    netconf_port: int = 830,
    ssh_port: int = 22,
) -> tuple[list[Interface], list[Counters]]:
    """Read interfaces + counters: ietf-interfaces/OpenConfig over NETCONF, SSH fallback."""
    try:
        with NetconfDriver(
            host=host, username=username, password=password, timeout=timeout, port=netconf_port
        ) as nd:
            modules = {extract_module_name(cap) for cap in nd.get_capabilities()}
            if "ietf-interfaces" in modules:
                xml_text = nd.get(filter=("subtree", f'<interfaces xmlns="{IETF_INTERFACES_NS}"/>'))
                # Pre-NMDA devices (IOS-XE 17.3) keep admin/oper status and counters only
                # in /interfaces-state; NMDA devices may not implement it at all.
                try:
                    state_xml = nd.get(
                        filter=("subtree", f'<interfaces-state xmlns="{IETF_INTERFACES_NS}"/>')
                    )
                except DriverError:
                    state_xml = "<data/>"
                return _parse_ietf_interfaces(xml_text, state_xml)
            if "openconfig-interfaces" in modules:
                xml_text = nd.get(
                    filter=("subtree", f'<interfaces xmlns="{OPENCONFIG_INTERFACES_NS}"/>')
                )
                return _parse_openconfig_interfaces(xml_text)
            raise DriverNotSupportedError(
                "NETCONF: uređaj ne podržava ni ietf-interfaces ni openconfig-interfaces"
            )
    except DriverError:
        pass  # NETCONF nedostupan/nepodržan -- nastavi na SSH fallback

    with SSHDriver(host=host, username=username, password=password, timeout=timeout, port=ssh_port) as sd:
        output = sd.execute_command("show interfaces")
        return _parse_show_interfaces(output)
