from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from ncclient.operations.errors import TimeoutExpiredError
from ncclient.transport.errors import AuthenticationError, SSHError

from drivers.base import DriverConnectionError, DriverTimeoutError
from drivers.netconf import NetconfDriver

SAMPLE_CAPABILITIES = [
    "urn:ietf:params:netconf:base:1.1",
    "urn:ietf:params:netconf:capability:writable-running:1.0",
]


def make_driver(timeout: int = 10) -> NetconfDriver:
    return NetconfDriver(host="81.93.69.126", username="admin", password="pass", timeout=timeout)


@patch("drivers.netconf.manager.connect")
def test_connect_and_get_capabilities(mock_connect):
    mock_session = MagicMock()
    mock_session.server_capabilities = SAMPLE_CAPABILITIES
    mock_connect.return_value = mock_session

    driver = make_driver()
    driver.connect()

    assert driver.get_capabilities() == SAMPLE_CAPABILITIES


@patch("drivers.netconf.manager.connect")
def test_connect_wrong_credentials_raises_connection_error(mock_connect):
    mock_connect.side_effect = AuthenticationError("auth failed")

    driver = make_driver()
    with pytest.raises(DriverConnectionError, match="kredencijali"):
        driver.connect()


@patch("drivers.netconf.time.monotonic", side_effect=[0.0, 9.5])
@patch("drivers.netconf.manager.connect")
def test_connect_timeout_raises_timeout_error(mock_connect, _mock_monotonic):
    mock_connect.side_effect = SSHError("Could not open socket")

    driver = make_driver(timeout=10)
    with pytest.raises(DriverTimeoutError):
        driver.connect()


@patch("drivers.netconf.time.monotonic", side_effect=[0.0, 0.5])
@patch("drivers.netconf.manager.connect")
def test_connect_unreachable_device_raises_connection_error(mock_connect, _mock_monotonic):
    mock_connect.side_effect = SSHError("Could not open socket")

    driver = make_driver(timeout=10)
    with pytest.raises(DriverConnectionError, match="nije dostupan"):
        driver.connect()


def test_get_capabilities_without_connect_raises_connection_error():
    driver = make_driver()
    with pytest.raises(DriverConnectionError, match="konekcija nije otvorena"):
        driver.get_capabilities()


@patch("drivers.netconf.manager.connect")
def test_get_with_filter_returns_data_xml(mock_connect):
    mock_session = MagicMock()
    mock_reply = MagicMock()
    mock_reply.data_xml = "<data><native/></data>"
    mock_session.get.return_value = mock_reply
    mock_connect.return_value = mock_session

    driver = make_driver()
    driver.connect()
    result = driver.get(filter=("subtree", "<native/>"))

    assert result == "<data><native/></data>"
    mock_session.get.assert_called_once_with(filter=("subtree", "<native/>"))


@patch("drivers.netconf.manager.connect")
def test_get_config_with_filter_returns_data_xml(mock_connect):
    mock_session = MagicMock()
    mock_reply = MagicMock()
    mock_reply.data_xml = "<data><interfaces/></data>"
    mock_session.get_config.return_value = mock_reply
    mock_connect.return_value = mock_session

    driver = make_driver()
    driver.connect()
    result = driver.get_config(filter=("subtree", "<interfaces/>"))

    assert result == "<data><interfaces/></data>"
    mock_session.get_config.assert_called_once_with(
        source="running", filter=("subtree", "<interfaces/>")
    )


@patch("drivers.netconf.manager.connect")
def test_get_timeout_raises_timeout_error(mock_connect):
    mock_session = MagicMock()
    mock_session.get.side_effect = TimeoutExpiredError("timed out")
    mock_connect.return_value = mock_session

    driver = make_driver()
    driver.connect()
    with pytest.raises(DriverTimeoutError):
        driver.get()


@patch("drivers.netconf.manager.connect")
def test_disconnect_closes_session_and_is_idempotent(mock_connect):
    mock_session = MagicMock()
    mock_connect.return_value = mock_session

    driver = make_driver()
    driver.connect()
    driver.disconnect()

    mock_session.close_session.assert_called_once()
    assert driver._session is None

    driver.disconnect()  # second call must not raise
    mock_session.close_session.assert_called_once()


@patch("drivers.netconf.manager.connect")
def test_disconnect_never_raises_when_close_session_times_out(mock_connect):
    """Regresija (GNS3 test 3.4): uređaj padne usred sesije -> close-session istekne.
    Ta greška ne smije izaći iz __exit__ i zamijeniti DriverError (to je gasilo polling)."""
    mock_session = MagicMock()
    mock_session.get.side_effect = TimeoutExpiredError("rpc timeout")
    mock_session.close_session.side_effect = TimeoutExpiredError("close timeout")
    mock_connect.return_value = mock_session

    with pytest.raises(DriverTimeoutError):
        with make_driver() as driver:
            driver.get()
    assert driver._session is None
