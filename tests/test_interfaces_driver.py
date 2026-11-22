from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from drivers.base import DriverConnectionError, DriverError
from drivers.interfaces import (
    _parse_ietf_interfaces,
    _parse_openconfig_interfaces,
    _parse_show_interfaces,
    enumerate_interfaces,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"
SHOW_INTERFACES_OUTPUT = (FIXTURES_DIR / "show_interfaces.txt").read_text()

SAMPLE_IETF_XML = """
<data>
  <interfaces xmlns="urn:ietf:params:xml:ns:yang:ietf-interfaces">
    <interface>
      <name>GigabitEthernet1</name>
      <description>WAN</description>
      <admin-status>up</admin-status>
      <oper-status>up</oper-status>
      <phys-address>00:50:56:bf:08:f8</phys-address>
      <speed>1000000000</speed>
      <ipv4 xmlns="urn:ietf:params:xml:ns:yang:ietf-ip">
        <address>
          <ip>10.0.2.1</ip>
          <prefix-length>24</prefix-length>
        </address>
      </ipv4>
      <statistics>
        <in-octets>7890123</in-octets>
        <in-unicast-pkts>123456</in-unicast-pkts>
        <in-errors>0</in-errors>
        <in-discards>0</in-discards>
        <out-octets>9876543</out-octets>
        <out-unicast-pkts>654321</out-unicast-pkts>
        <out-errors>2</out-errors>
        <out-discards>0</out-discards>
      </statistics>
    </interface>
  </interfaces>
</data>
"""

SAMPLE_OPENCONFIG_XML = """
<data>
  <interfaces xmlns="http://openconfig.net/yang/interfaces">
    <interface>
      <name>GigabitEthernet2</name>
      <state>
        <admin-status>UP</admin-status>
        <oper-status>UP</oper-status>
        <description>PRIMARNI-do-R1</description>
        <counters>
          <in-octets>65432100</in-octets>
          <in-pkts>987654</in-pkts>
          <in-errors>0</in-errors>
          <in-discards>0</in-discards>
          <out-octets>54321000</out-octets>
          <out-pkts>876543</out-pkts>
          <out-errors>0</out-errors>
          <out-discards>3</out-discards>
        </counters>
      </state>
      <subinterfaces>
        <subinterface>
          <ipv4 xmlns="http://openconfig.net/yang/interfaces/ip">
            <addresses>
              <address>
                <ip>10.1.2.2</ip>
              </address>
            </addresses>
          </ipv4>
        </subinterface>
      </subinterfaces>
    </interface>
  </interfaces>
</data>
"""


def test_parse_show_interfaces_fixture_extracts_all_interfaces():
    interfaces, counters = _parse_show_interfaces(SHOW_INTERFACES_OUTPUT)

    names = [i.name for i in interfaces]
    assert names == [
        "GigabitEthernet1",
        "GigabitEthernet2",
        "GigabitEthernet3",
        "GigabitEthernet4",
        "Loopback0",
    ]

    gi1 = interfaces[0]
    assert gi1.admin_status == "up"
    assert gi1.oper_status == "up"
    assert gi1.ip_address == "10.0.2.1"
    assert gi1.mac_address == "0050.56bf.08f8"
    assert gi1.description == "WAN"
    assert gi1.speed_mbps == 1000

    gi3 = interfaces[2]
    assert gi3.admin_status == "down"
    assert gi3.oper_status == "down"

    gi1_counters = counters[0]
    assert gi1_counters.rx_bytes == 7890123
    assert gi1_counters.tx_bytes == 9876543
    assert gi1_counters.rx_packets == 123456
    assert gi1_counters.tx_packets == 654321
    assert gi1_counters.tx_errors == 2
    assert gi1_counters.tx_discards == 0

    gi2_counters = counters[1]
    assert gi2_counters.tx_discards == 3


def test_parse_ietf_interfaces_xml():
    interfaces, counters = _parse_ietf_interfaces(SAMPLE_IETF_XML)

    assert len(interfaces) == 1
    iface = interfaces[0]
    assert iface.name == "GigabitEthernet1"
    assert iface.admin_status == "up"
    assert iface.oper_status == "up"
    assert iface.ip_address == "10.0.2.1"
    assert iface.speed_mbps == 1000
    assert iface.description == "WAN"

    assert len(counters) == 1
    assert counters[0].rx_bytes == 7890123
    assert counters[0].tx_errors == 2


def test_parse_openconfig_interfaces_xml():
    interfaces, counters = _parse_openconfig_interfaces(SAMPLE_OPENCONFIG_XML)

    assert len(interfaces) == 1
    iface = interfaces[0]
    assert iface.name == "GigabitEthernet2"
    assert iface.admin_status == "up"
    assert iface.oper_status == "up"
    assert iface.ip_address == "10.1.2.2"
    assert iface.description == "PRIMARNI-do-R1"

    assert len(counters) == 1
    assert counters[0].tx_discards == 3


@patch("drivers.interfaces.SSHDriver")
@patch("drivers.interfaces.NetconfDriver")
def test_enumerate_interfaces_uses_netconf_when_ietf_interfaces_available(mock_netconf_cls, mock_ssh_cls):
    mock_nd = MagicMock()
    mock_nd.get_capabilities.return_value = [
        "urn:ietf:params:xml:ns:yang:ietf-interfaces?module=ietf-interfaces&revision=2018-02-20",
    ]
    mock_nd.get.return_value = SAMPLE_IETF_XML
    mock_netconf_cls.return_value.__enter__.return_value = mock_nd

    interfaces, counters = enumerate_interfaces(host="81.93.69.126", username="admin", password="pass")

    assert interfaces[0].name == "GigabitEthernet1"
    mock_ssh_cls.assert_not_called()


@patch("drivers.interfaces.SSHDriver")
@patch("drivers.interfaces.NetconfDriver")
def test_enumerate_interfaces_falls_back_to_ssh_when_netconf_unavailable(mock_netconf_cls, mock_ssh_cls):
    mock_netconf_cls.return_value.__enter__.side_effect = DriverConnectionError("NETCONF down")

    mock_sd = MagicMock()
    mock_sd.execute_command.return_value = SHOW_INTERFACES_OUTPUT
    mock_ssh_cls.return_value.__enter__.return_value = mock_sd

    interfaces, counters = enumerate_interfaces(host="81.93.69.126", username="admin", password="pass")

    assert [i.name for i in interfaces] == [
        "GigabitEthernet1",
        "GigabitEthernet2",
        "GigabitEthernet3",
        "GigabitEthernet4",
        "Loopback0",
    ]
    mock_sd.execute_command.assert_called_once_with("show interfaces")


@patch("drivers.interfaces.SSHDriver")
@patch("drivers.interfaces.NetconfDriver")
def test_enumerate_interfaces_falls_back_to_ssh_when_no_known_yang_module(mock_netconf_cls, mock_ssh_cls):
    mock_nd = MagicMock()
    mock_nd.get_capabilities.return_value = ["urn:ietf:params:netconf:base:1.1"]
    mock_netconf_cls.return_value.__enter__.return_value = mock_nd

    mock_sd = MagicMock()
    mock_sd.execute_command.return_value = SHOW_INTERFACES_OUTPUT
    mock_ssh_cls.return_value.__enter__.return_value = mock_sd

    interfaces, _ = enumerate_interfaces(host="81.93.69.126", username="admin", password="pass")

    assert interfaces[0].name == "GigabitEthernet1"
    mock_sd.execute_command.assert_called_once_with("show interfaces")


def test_parse_ietf_interfaces_raises_driver_error_on_malformed_xml():
    with pytest.raises(DriverError, match="neočekivan"):
        _parse_ietf_interfaces("<not-even-xml")


def test_parse_openconfig_interfaces_raises_driver_error_on_malformed_xml():
    with pytest.raises(DriverError, match="neočekivan"):
        _parse_openconfig_interfaces("<not-even-xml")


@patch("drivers.interfaces.SSHDriver")
@patch("drivers.interfaces.NetconfDriver")
def test_enumerate_interfaces_falls_back_to_ssh_on_malformed_netconf_xml(mock_netconf_cls, mock_ssh_cls):
    mock_nd = MagicMock()
    mock_nd.get_capabilities.return_value = [
        "urn:ietf:params:xml:ns:yang:ietf-interfaces?module=ietf-interfaces&revision=2018-02-20",
    ]
    mock_nd.get.return_value = "<not-even-xml"  # neočekivan izlaz sa uređaja
    mock_netconf_cls.return_value.__enter__.return_value = mock_nd

    mock_sd = MagicMock()
    mock_sd.execute_command.return_value = SHOW_INTERFACES_OUTPUT
    mock_ssh_cls.return_value.__enter__.return_value = mock_sd

    interfaces, _ = enumerate_interfaces(host="81.93.69.126", username="admin", password="pass")

    assert interfaces[0].name == "GigabitEthernet1"
    mock_sd.execute_command.assert_called_once_with("show interfaces")


# IOS-XE 17.3 (CSR1000v u GNS3 labu): /interfaces nosi samo konfiguraciju, a
# admin/oper status i brojači su samo u /interfaces-state.
IOSXE_173_CONFIG_XML = """
<data xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">
  <interfaces xmlns="urn:ietf:params:xml:ns:yang:ietf-interfaces">
    <interface>
      <name>GigabitEthernet2</name>
      <description>PRIMARNI-do-R2</description>
      <enabled>true</enabled>
      <ipv4 xmlns="urn:ietf:params:xml:ns:yang:ietf-ip">
        <address><ip>10.0.12.1</ip><netmask>255.255.255.252</netmask></address>
      </ipv4>
    </interface>
  </interfaces>
</data>
"""

IOSXE_173_STATE_XML = """
<data xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">
  <interfaces-state xmlns="urn:ietf:params:xml:ns:yang:ietf-interfaces">
    <interface>
      <name>GigabitEthernet2</name>
      <admin-status>down</admin-status>
      <oper-status>down</oper-status>
      <phys-address>0c:d2:8d:0b:00:01</phys-address>
      <speed>1000000000</speed>
      <statistics>
        <in-octets>1000</in-octets>
        <out-octets>2000</out-octets>
      </statistics>
    </interface>
  </interfaces-state>
</data>
"""


def test_parse_ietf_interfaces_merges_config_and_interfaces_state():
    interfaces, counters = _parse_ietf_interfaces(IOSXE_173_CONFIG_XML, IOSXE_173_STATE_XML)

    assert len(interfaces) == 1
    iface = interfaces[0]
    assert iface.name == "GigabitEthernet2"
    assert iface.admin_status == "down"
    assert iface.oper_status == "down"
    assert iface.ip_address == "10.0.12.1"
    assert iface.description == "PRIMARNI-do-R2"
    assert iface.mac_address == "0c:d2:8d:0b:00:01"
    assert iface.speed_mbps == 1000

    assert len(counters) == 1
    assert counters[0].rx_bytes == 1000
    assert counters[0].tx_bytes == 2000


@patch("drivers.interfaces.SSHDriver")
@patch("drivers.interfaces.NetconfDriver")
def test_enumerate_interfaces_reads_interfaces_state_for_status(mock_netconf_cls, mock_ssh_cls):
    mock_nd = MagicMock()
    mock_nd.get_capabilities.return_value = [
        "urn:ietf:params:xml:ns:yang:ietf-interfaces?module=ietf-interfaces&revision=2014-05-08",
    ]
    mock_nd.get.side_effect = [IOSXE_173_CONFIG_XML, IOSXE_173_STATE_XML]
    mock_netconf_cls.return_value.__enter__.return_value = mock_nd

    interfaces, _ = enumerate_interfaces(host="192.168.245.11", username="admin", password="x")

    assert interfaces[0].admin_status == "down"
    assert mock_nd.get.call_count == 2
    mock_ssh_cls.assert_not_called()
