from __future__ import annotations

import re

from drivers.base import Neighbor
from drivers.ssh import SSHDriver

_ABBREV_PREFIXES = {
    "Gi": "GigabitEthernet",
    "Te": "TenGigabitEthernet",
    "Fa": "FastEthernet",
    "Lo": "Loopback",
    "Po": "Port-channel",
    "Eth": "Ethernet",
}
_ABBREV_RE = re.compile(r"^(Gi|Te|Fa|Lo|Po|Eth)(\d[\d/.]*)$")

_CDP_BLOCK_RE = re.compile(r"-{5,}\s*\n(.*?)(?=-{5,}|\Z)", re.DOTALL)
_CDP_DEVICE_ID_RE = re.compile(r"Device ID:\s*(\S+)")
_CDP_IP_RE = re.compile(r"IP address:\s*([\d.]+)")
_CDP_INTERFACE_RE = re.compile(r"Interface:\s*([^\s,]+),\s*Port ID \(outgoing port\):\s*(\S+)")

_LLDP_BLOCK_RE = re.compile(r"-{5,}\s*\n(.*?)(?=-{5,}|\Z)", re.DOTALL)
_LLDP_LOCAL_INTF_RE = re.compile(r"Local Intf:\s*(\S+)")
_LLDP_PORT_ID_RE = re.compile(r"Port id:\s*(\S+)")
_LLDP_SYSTEM_NAME_RE = re.compile(r"System Name:\s*(\S+)")
_LLDP_MGMT_IP_RE = re.compile(r"Management Addresses:\s*\n\s*IP:\s*([\d.]+)")

LLDP_DISABLED_MARKER = "% LLDP is not enabled"


def normalize_interface_name(raw: str) -> str:
    """Expand short interface names (Gi2 -> GigabitEthernet2); full names pass through unchanged."""
    raw = raw.strip()
    match = _ABBREV_RE.match(raw)
    if not match:
        return raw
    prefix, rest = match.groups()
    return _ABBREV_PREFIXES[prefix] + rest


def parse_cdp_entries(output: str) -> list[Neighbor]:
    neighbors: list[Neighbor] = []
    for block in _CDP_BLOCK_RE.findall(output):
        device_match = _CDP_DEVICE_ID_RE.search(block)
        interface_match = _CDP_INTERFACE_RE.search(block)
        if not device_match or not interface_match:
            continue
        ip_match = _CDP_IP_RE.search(block)
        neighbors.append(
            Neighbor(
                local_interface=normalize_interface_name(interface_match.group(1)),
                remote_hostname=device_match.group(1),
                remote_interface=normalize_interface_name(interface_match.group(2)),
                protocol="cdp",
                remote_management_ip=ip_match.group(1) if ip_match else None,
            )
        )
    return neighbors


def parse_lldp_neighbors_detail(output: str) -> list[Neighbor]:
    if LLDP_DISABLED_MARKER in output:
        return []

    neighbors: list[Neighbor] = []
    for block in _LLDP_BLOCK_RE.findall(output):
        local_match = _LLDP_LOCAL_INTF_RE.search(block)
        port_match = _LLDP_PORT_ID_RE.search(block)
        name_match = _LLDP_SYSTEM_NAME_RE.search(block)
        if not local_match or not port_match or not name_match:
            continue
        ip_match = _LLDP_MGMT_IP_RE.search(block)
        neighbors.append(
            Neighbor(
                local_interface=normalize_interface_name(local_match.group(1)),
                remote_hostname=name_match.group(1),
                remote_interface=normalize_interface_name(port_match.group(1)),
                protocol="lldp",
                remote_management_ip=ip_match.group(1) if ip_match else None,
            )
        )
    return neighbors


def enumerate_neighbors(
    host: str,
    username: str,
    password: str,
    timeout: int = 10,
    ssh_port: int = 22,
) -> tuple[list[Neighbor], list[str]]:
    """Read CDP and LLDP neighbors over SSH. Returns (neighbors, warnings) -- a disabled
    protocol produces a warning, not an exception."""
    neighbors: list[Neighbor] = []
    warnings: list[str] = []

    with SSHDriver(host=host, username=username, password=password, timeout=timeout, port=ssh_port) as sd:
        lldp_output = sd.execute_command("show lldp neighbors detail")
        if LLDP_DISABLED_MARKER in lldp_output:
            warnings.append(f"LLDP nije uključen na uređaju {host}")
        else:
            neighbors.extend(parse_lldp_neighbors_detail(lldp_output))

        cdp_output = sd.execute_command("show cdp entry *")
        if "% CDP is not enabled" in cdp_output:
            warnings.append(f"CDP nije uključen na uređaju {host}")
        else:
            neighbors.extend(parse_cdp_entries(cdp_output))

    return neighbors, warnings
