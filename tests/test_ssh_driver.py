from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from netmiko.exceptions import NetmikoAuthenticationException, NetmikoTimeoutException

from drivers.base import DriverConnectionError, DriverTimeoutError
from drivers.ssh import SSHDriver

FIXTURES_DIR = Path(__file__).parent / "fixtures"
SHOW_VERSION_OUTPUT = (FIXTURES_DIR / "show_version.txt").read_text()


def make_driver() -> SSHDriver:
    return SSHDriver(host="81.93.69.126", username="user", password="pass", timeout=5)


@patch("drivers.ssh.ConnectHandler")
def test_connect_and_execute_show_version(mock_connect_handler):
    mock_session = MagicMock()
    mock_session.send_command.return_value = SHOW_VERSION_OUTPUT
    mock_connect_handler.return_value = mock_session

    driver = make_driver()
    driver.connect()
    output = driver.execute_command("show version")

    assert "Cisco IOS XE Software" in output
    mock_session.send_command.assert_called_once_with("show version")


@patch("drivers.ssh.ConnectHandler")
def test_connect_wrong_credentials_raises_connection_error(mock_connect_handler):
    mock_connect_handler.side_effect = NetmikoAuthenticationException("auth failed")

    driver = make_driver()
    with pytest.raises(DriverConnectionError, match="kredencijali"):
        driver.connect()


@patch("drivers.ssh.ConnectHandler")
def test_connect_timeout_raises_timeout_error(mock_connect_handler):
    mock_connect_handler.side_effect = NetmikoTimeoutException("timed out")

    driver = make_driver()
    with pytest.raises(DriverTimeoutError):
        driver.connect()


@patch("drivers.ssh.ConnectHandler")
def test_connect_unreachable_device_raises_connection_error(mock_connect_handler):
    mock_connect_handler.side_effect = OSError("No route to host")

    driver = make_driver()
    with pytest.raises(DriverConnectionError, match="nije dostupan"):
        driver.connect()


@patch("drivers.ssh.ConnectHandler")
def test_disconnect_closes_session_and_is_idempotent(mock_connect_handler):
    mock_session = MagicMock()
    mock_connect_handler.return_value = mock_session

    driver = make_driver()
    driver.connect()
    driver.disconnect()

    mock_session.disconnect.assert_called_once()
    assert driver._session is None

    driver.disconnect()  # second call must not raise
    mock_session.disconnect.assert_called_once()


def test_execute_command_without_connect_raises_connection_error():
    driver = make_driver()
    with pytest.raises(DriverConnectionError, match="konekcija nije otvorena"):
        driver.execute_command("show version")
