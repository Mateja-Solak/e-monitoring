from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from drivers.base import DriverConnectionError, DriverError, DriverNotSupportedError
from drivers.netconf import NetconfDriver

ROUTE_PRESENT_XML = (
    '<data><native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native">'
    "<ip><route><ip-route-interface-forwarding-list>"
    "<prefix>172.16.2.0</prefix><mask>255.255.255.0</mask>"
    "<fwd-list><fwd>10.0.13.2</fwd></fwd-list>"
    "</ip-route-interface-forwarding-list></route></ip></native></data>"
)
# Primarna ruta iz lab/configs/R1.cfg: isti prefix/mask, drugi next-hop.
ONLY_PRIMARY_ROUTE_XML = (
    '<data><native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native">'
    "<ip><route><ip-route-interface-forwarding-list>"
    "<prefix>172.16.2.0</prefix><mask>255.255.255.0</mask>"
    "<fwd-list><fwd>10.0.12.2</fwd></fwd-list>"
    "</ip-route-interface-forwarding-list></route></ip></native></data>"
)
PRIMARY_AND_FAILOVER_ROUTE_XML = (
    '<data><native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native">'
    "<ip><route><ip-route-interface-forwarding-list>"
    "<prefix>172.16.2.0</prefix><mask>255.255.255.0</mask>"
    "<fwd-list><fwd>10.0.12.2</fwd></fwd-list>"
    "<fwd-list><fwd>10.0.13.2</fwd></fwd-list>"
    "</ip-route-interface-forwarding-list></route></ip></native></data>"
)
ROUTE_ABSENT_XML = (
    '<data><native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native"><ip><route/></ip></native></data>'
)


def make_driver_with_session(server_capabilities, destination_network="172.16.2.0/24", next_hop="10.0.13.2"):
    driver = NetconfDriver(
        host="81.93.69.126",
        username="admin",
        password="pass",
        destination_network=destination_network,
        next_hop=next_hop,
    )
    driver._session = MagicMock()
    driver._session.server_capabilities = server_capabilities
    return driver


def test_apply_failover_without_connection_raises():
    driver = NetconfDriver(
        host="81.93.69.126",
        username="admin",
        password="pass",
        destination_network="172.16.2.0/24",
        next_hop="10.0.13.2",
    )
    with pytest.raises(DriverConnectionError, match="konekcija nije otvorena"):
        driver.apply_failover("GigabitEthernet3")


def test_apply_failover_without_route_config_raises_not_supported():
    driver = make_driver_with_session([":candidate"], destination_network=None, next_hop=None)
    with pytest.raises(DriverNotSupportedError):
        driver.apply_failover("GigabitEthernet3")


def test_apply_failover_uses_candidate_and_commit_when_supported():
    driver = make_driver_with_session([":candidate"])
    driver._session.get.return_value = MagicMock(data_xml=ROUTE_PRESENT_XML)

    assert driver.apply_failover("GigabitEthernet3") is True

    driver._session.edit_config.assert_called_once()
    _, kwargs = driver._session.edit_config.call_args
    assert kwargs["target"] == "candidate"
    driver._session.validate.assert_called_once_with(source="candidate")
    driver._session.commit.assert_called_once()


def test_apply_failover_uses_rollback_on_error_when_candidate_unsupported():
    driver = make_driver_with_session([])
    driver._session.get.return_value = MagicMock(data_xml=ROUTE_PRESENT_XML)

    assert driver.apply_failover("GigabitEthernet3") is True

    _, kwargs = driver._session.edit_config.call_args
    assert kwargs["target"] == "running"
    assert kwargs["error_option"] == "rollback-on-error"
    driver._session.commit.assert_not_called()


def test_apply_failover_rolls_back_when_verification_fails():
    driver = make_driver_with_session([])
    # edit_config "succeeds" but the route is absent on verification read-back.
    driver._session.get.return_value = MagicMock(data_xml=ROUTE_ABSENT_XML)

    with pytest.raises(DriverError, match="nije potvrđen"):
        driver.apply_failover("GigabitEthernet3")

    assert driver._session.edit_config.call_count == 2  # original attempt + compensating delete
    _, rollback_kwargs = driver._session.edit_config.call_args
    assert "nc:operation=\"delete\"" in rollback_kwargs["config"]


def test_apply_failover_discards_candidate_changes_on_commit_failure():
    driver = make_driver_with_session([":candidate"])
    driver._session.commit.side_effect = RuntimeError("peer rejected commit")

    with pytest.raises(DriverError, match="nije uspjela"):
        driver.apply_failover("GigabitEthernet3")

    driver._session.discard_changes.assert_called_once()


def test_apply_failback_without_route_config_raises_not_supported():
    driver = make_driver_with_session([], destination_network=None, next_hop=None)
    with pytest.raises(DriverNotSupportedError):
        driver.apply_failback("GigabitEthernet3")


def test_apply_failback_removes_route_and_verifies_absence():
    driver = make_driver_with_session([])
    driver._session.get.return_value = MagicMock(data_xml=ROUTE_ABSENT_XML)

    assert driver.apply_failback("GigabitEthernet3") is True

    _, kwargs = driver._session.edit_config.call_args
    assert 'nc:operation="delete"' in kwargs["config"]


def test_apply_failback_raises_when_route_still_present():
    driver = make_driver_with_session([])
    driver._session.get.return_value = MagicMock(data_xml=ROUTE_PRESENT_XML)

    with pytest.raises(DriverError, match="i dalje prisutna"):
        driver.apply_failback("GigabitEthernet3")


def test_apply_failover_raises_driver_error_on_malformed_verification_xml():
    driver = make_driver_with_session([])
    driver._session.get.return_value = MagicMock(data_xml="<not-even-xml")  # neočekivan izlaz

    with pytest.raises(DriverError, match="neočekivan"):
        driver.apply_failover("GigabitEthernet3")


def test_apply_failback_deletes_only_failover_next_hop_not_primary_route():
    """Primarna ruta (via 10.0.12.2) dijeli prefix/mask s failover rutom; failback smije
    obrisati samo fwd-list entry za 10.0.13.2, ne cijeli route entry (BE19)."""
    driver = make_driver_with_session([])
    driver._session.get.return_value = MagicMock(data_xml=ONLY_PRIMARY_ROUTE_XML)

    assert driver.apply_failback("GigabitEthernet2") is True

    config = driver._session.edit_config.call_args.kwargs["config"]
    assert '<fwd-list nc:operation="delete"><fwd>10.0.13.2</fwd></fwd-list>' in config
    assert '<ip-route-interface-forwarding-list nc:operation' not in config


def test_apply_failover_not_confirmed_when_only_primary_next_hop_present():
    driver = make_driver_with_session([])
    driver._session.get.return_value = MagicMock(data_xml=ONLY_PRIMARY_ROUTE_XML)

    with pytest.raises(DriverError, match="nije potvrđen"):
        driver.apply_failover("GigabitEthernet3")


def test_apply_failover_confirmed_alongside_primary_next_hop():
    driver = make_driver_with_session([])
    driver._session.get.return_value = MagicMock(data_xml=PRIMARY_AND_FAILOVER_ROUTE_XML)

    assert driver.apply_failover("GigabitEthernet3") is True


def test_apply_failback_raises_when_failover_next_hop_still_present_with_primary():
    driver = make_driver_with_session([])
    driver._session.get.return_value = MagicMock(data_xml=PRIMARY_AND_FAILOVER_ROUTE_XML)

    with pytest.raises(DriverError, match="i dalje prisutna"):
        driver.apply_failback("GigabitEthernet2")


@pytest.mark.parametrize("delete", [False, True])
def test_static_route_payload_passes_ncclient_edit_config_validation(delete):
    """ncclient edit_config traži da payload bude ukorijenjen u <config> (base ns);
    inače baca XMLError prije slanja, pa failover na pravom ruteru nikad ne prođe."""
    from ncclient.xml_ import qualify, validated_element

    from drivers.netconf import _static_route_edit_config

    config = _static_route_edit_config("172.16.2.0", "255.255.255.0", "10.0.13.2", delete=delete)
    validated_element(config, ("config", qualify("config")))
