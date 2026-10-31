from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET

from drivers.detect import detect_device

FIXTURES_DIR = Path(__file__).parent / "fixtures"
SHOW_VERSION_OUTPUT = (FIXTURES_DIR / "show_version.txt").read_text()
NETCONF_HELLO_XML = (FIXTURES_DIR / "netconf_hello.xml").read_text()


def _hello_capabilities() -> list[str]:
    # Raw capture includes the NETCONF 1.0 end-of-message framing marker; strip it.
    xml_text = NETCONF_HELLO_XML.split("]]>]]>")[0]
    root = ET.fromstring(xml_text)
    return [el.text.strip() for el in root.iter() if el.tag.endswith("capability") and el.text]


def test_detect_lab_router_from_show_version_fixture():
    result = detect_device(show_version_output=SHOW_VERSION_OUTPUT)

    assert result.vendor == "Cisco"
    assert result.model == "CSR1000V"
    assert result.os_version == "17.03.05"
    assert result.driver == "cisco_ios"
    assert result.manual_selection_required is False


def test_detect_from_netconf_capabilities_fixture_alone():
    result = detect_device(netconf_capabilities=_hello_capabilities())

    assert result.vendor == "Cisco"
    assert result.model is None
    assert result.manual_selection_required is True
    assert "model" in result.reason


def test_detect_combines_show_version_and_netconf_capabilities():
    result = detect_device(
        show_version_output=SHOW_VERSION_OUTPUT,
        netconf_capabilities=_hello_capabilities(),
    )

    assert result.vendor == "Cisco"
    assert result.model == "CSR1000V"
    assert result.manual_selection_required is False


def test_detect_from_ssh_banner_only_still_requires_manual_selection_for_model():
    result = detect_device(ssh_banner="SSH-2.0-Cisco-1.25")

    assert result.vendor == "Cisco"
    assert result.model is None
    assert result.manual_selection_required is True


def test_detect_unknown_device_requires_manual_selection_instead_of_error():
    result = detect_device(
        ssh_banner="SSH-2.0-OpenSSH_8.9",
        show_version_output="Welcome to UnknownOS Router v1.0\n",
    )

    assert result.vendor is None
    assert result.model is None
    assert result.driver is None
    assert result.manual_selection_required is True
    assert result.reason is not None


def test_detect_with_no_input_requires_manual_selection():
    result = detect_device()

    assert result.manual_selection_required is True
    assert result.vendor is None
