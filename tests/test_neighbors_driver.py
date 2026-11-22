from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from drivers.neighbors import (
    enumerate_neighbors,
    normalize_interface_name,
    parse_cdp_entries,
    parse_lldp_neighbors_detail,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"
CDP_ENTRY_OUTPUT = (FIXTURES_DIR / "show_cdp_entry.txt").read_text()
LLDP_DISABLED_OUTPUT = (FIXTURES_DIR / "show_lldp_neighbors_detail_disabled.txt").read_text()
LLDP_ENABLED_OUTPUT = (FIXTURES_DIR / "show_lldp_neighbors_detail.txt").read_text()


def test_normalize_interface_name_expands_known_abbreviations():
    assert normalize_interface_name("Gi2") == "GigabitEthernet2"
    assert normalize_interface_name("Te1/0/1") == "TenGigabitEthernet1/0/1"
    assert normalize_interface_name("Lo0") == "Loopback0"


def test_normalize_interface_name_passes_through_full_names():
    assert normalize_interface_name("GigabitEthernet2") == "GigabitEthernet2"


def test_parse_cdp_entries_fixture():
    neighbors = parse_cdp_entries(CDP_ENTRY_OUTPUT)

    assert len(neighbors) == 3
    first = neighbors[0]
    assert first.local_interface == "GigabitEthernet2"
    assert first.remote_hostname == "R1.mtel.ba"
    assert first.remote_interface == "GigabitEthernet3"
    assert first.remote_management_ip == "10.0.12.1"
    assert first.protocol == "cdp"

    third = neighbors[2]
    assert third.remote_hostname == "R3.mtel.ba"
    assert third.local_interface == "GigabitEthernet3"
    assert third.remote_interface == "GigabitEthernet2"


def test_parse_lldp_neighbors_detail_disabled_returns_empty():
    assert parse_lldp_neighbors_detail(LLDP_DISABLED_OUTPUT) == []


def test_parse_lldp_neighbors_detail_enabled():
    neighbors = parse_lldp_neighbors_detail(LLDP_ENABLED_OUTPUT)

    assert len(neighbors) == 1
    neighbor = neighbors[0]
    assert neighbor.local_interface == "GigabitEthernet2"
    assert neighbor.remote_hostname == "R2.mtel.ba"
    assert neighbor.remote_interface == "GigabitEthernet3"
    assert neighbor.remote_management_ip == "10.0.12.2"
    assert neighbor.protocol == "lldp"


@patch("drivers.neighbors.SSHDriver")
def test_enumerate_neighbors_warns_on_disabled_lldp_and_parses_cdp(mock_ssh_cls):
    mock_sd = MagicMock()

    def fake_execute(command: str) -> str:
        if command == "show lldp neighbors detail":
            return LLDP_DISABLED_OUTPUT
        if command == "show cdp entry *":
            return CDP_ENTRY_OUTPUT
        raise AssertionError(f"unexpected command: {command}")

    mock_sd.execute_command.side_effect = fake_execute
    mock_ssh_cls.return_value.__enter__.return_value = mock_sd

    neighbors, warnings = enumerate_neighbors(host="81.93.69.126", username="admin", password="pass")

    assert len(neighbors) == 3
    assert all(n.protocol == "cdp" for n in neighbors)
    assert any("LLDP nije uključen" in w for w in warnings)


def test_parse_cdp_entries_handles_unexpected_garbage_output():
    assert parse_cdp_entries("ovo nije cdp izlaz\nnego neočekivan tekst\n") == []


def test_parse_lldp_neighbors_detail_handles_unexpected_garbage_output():
    assert parse_lldp_neighbors_detail("ovo nije lldp izlaz\nnego neočekivan tekst\n") == []
