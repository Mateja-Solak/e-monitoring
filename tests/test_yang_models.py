from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from ncclient.operations.errors import MissingCapabilityError

from drivers.netconf import NetconfDriver
from drivers.yang_models import (
    YangModelNotFoundError,
    extract_module_name,
    get_model,
    get_model_path,
    select_preferred_module,
)

LAB_ROUTER_CAPABILITIES = [
    "urn:ietf:params:netconf:base:1.1",
    "http://cisco.com/ns/yang/Cisco-IOS-XE-native?module=Cisco-IOS-XE-native",
    "urn:ietf:params:xml:ns:yang:ietf-interfaces?module=ietf-interfaces&revision=2018-02-20",
    "http://openconfig.net/yang/interfaces?module=openconfig-interfaces&revision=2021-04-06",
    "urn:ietf:params:xml:ns:yang:smiv2:IF-MIB?module=ietf-interfaces-ext",
]


def make_connected_driver() -> NetconfDriver:
    driver = NetconfDriver(host="81.93.69.126", username="admin", password="pass")
    driver._session = MagicMock()
    driver._session.server_capabilities = LAB_ROUTER_CAPABILITIES
    return driver


def test_extract_module_name_parses_capability_uri():
    assert extract_module_name("...?module=ietf-interfaces&revision=2018-02-20") == "ietf-interfaces"
    assert extract_module_name("urn:ietf:params:netconf:base:1.1") is None


def test_select_preferred_module_prefers_ietf_over_vendor():
    assert select_preferred_module(["Cisco-IOS-XE-native", "ietf-interfaces"]) == "ietf-interfaces"


def test_select_preferred_module_prefers_openconfig_over_vendor():
    assert select_preferred_module(["Cisco-IOS-XE-native", "openconfig-interfaces"]) == "openconfig-interfaces"


def test_select_preferred_module_falls_back_to_first_available():
    assert select_preferred_module(["Cisco-IOS-XE-native", "tailf-common"]) == "Cisco-IOS-XE-native"


def test_select_preferred_module_empty_raises():
    with pytest.raises(YangModelNotFoundError):
        select_preferred_module([])


def test_get_model_path_known_entry_points_to_real_file():
    path = get_model_path("Cisco", "CSR1000V", "ietf-interfaces")
    assert path.exists()
    assert path.read_text().startswith("module ietf-interfaces")


def test_get_model_path_unknown_entry_raises():
    with pytest.raises(YangModelNotFoundError):
        get_model_path("Juniper", "vMX", "ietf-interfaces")


def test_get_model_manual_selection_uses_local_catalog():
    content = get_model("Cisco", "CSR1000V")
    assert content.startswith("module ietf-interfaces")


def test_get_model_unknown_vendor_raises():
    with pytest.raises(YangModelNotFoundError):
        get_model("Juniper", "vMX")


def test_get_model_prefers_live_get_schema_when_driver_connected():
    driver = make_connected_driver()
    driver._session.get_schema.return_value = MagicMock(data="module ietf-interfaces { LIVE }")

    content = get_model("Cisco", "CSR1000V", netconf_driver=driver)

    assert content == "module ietf-interfaces { LIVE }"
    driver._session.get_schema.assert_called_once_with("ietf-interfaces")


def test_get_model_falls_back_to_local_when_get_schema_unsupported():
    driver = make_connected_driver()
    driver._session.get_schema.side_effect = MissingCapabilityError("no :netconf-monitoring")

    content = get_model("Cisco", "CSR1000V", netconf_driver=driver)

    assert content.startswith("module ietf-interfaces")


def test_get_model_uses_local_catalog_when_driver_not_connected():
    driver = NetconfDriver(host="81.93.69.126", username="admin", password="pass")
    assert driver._session is None

    content = get_model("Cisco", "CSR1000V", netconf_driver=driver)

    assert content.startswith("module ietf-interfaces")
