from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QLineEdit

from db.credentials import get_device_credentials
from db.devices import list_devices
from db.engine import make_engine, make_session_factory
from drivers.base import DriverConnectionError
from ui.device_dialog import DeviceDialog

MASTER_PASSWORD = "master-lozinka"
FIXTURES_DIR = Path(__file__).parent / "fixtures"
SHOW_VERSION_OUTPUT = (FIXTURES_DIR / "show_version.txt").read_text()


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    yield instance


@pytest.fixture
def session_factory(tmp_path: Path):
    engine = make_engine(tmp_path / "emonitoring.db")
    return make_session_factory(engine)


def _fill_valid_form(dialog: DeviceDialog) -> None:
    dialog.name_edit.setText("R1")
    dialog.ip_edit.setText("10.0.0.1")
    dialog.username_edit.setText("admin")
    dialog.password_edit.setText("cisco")


def test_password_field_is_hidden(app, session_factory):
    with session_factory() as session:
        dialog = DeviceDialog(session, MASTER_PASSWORD)
        assert dialog.password_edit.echoMode() == QLineEdit.EchoMode.Password


def test_invalid_ip_blocks_save(app, session_factory):
    with session_factory() as session:
        dialog = DeviceDialog(session, MASTER_PASSWORD)
        _fill_valid_form(dialog)
        dialog.ip_edit.setText("not-an-ip")

        with patch("PySide6.QtWidgets.QMessageBox.warning") as warning:
            dialog._on_save()
            warning.assert_called_once()

        assert list_devices(session) == []


def test_missing_required_fields_blocks_save(app, session_factory):
    with session_factory() as session:
        dialog = DeviceDialog(session, MASTER_PASSWORD)
        dialog.ip_edit.setText("10.0.0.1")
        # naziv/korisnicko ime/lozinka ostaju prazni

        with patch("PySide6.QtWidgets.QMessageBox.warning") as warning:
            dialog._on_save()
            warning.assert_called_once()

        assert list_devices(session) == []


def test_save_creates_device_and_credentials(app, session_factory):
    with session_factory() as session:
        dialog = DeviceDialog(session, MASTER_PASSWORD)
        _fill_valid_form(dialog)

        dialog._on_save()

        [device] = list_devices(session)
        assert device.host == "10.0.0.1"
        assert device.hostname == "R1"

        creds = get_device_credentials(session, device.id, MASTER_PASSWORD)
        assert creds == ("admin", "cisco")


def test_duplicate_ip_shows_clear_error_and_rolls_back(app, session_factory):
    with session_factory() as session:
        dialog = DeviceDialog(session, MASTER_PASSWORD)
        _fill_valid_form(dialog)
        dialog._on_save()

    with session_factory() as session:
        dialog = DeviceDialog(session, MASTER_PASSWORD)
        _fill_valid_form(dialog)
        dialog.name_edit.setText("R2-duplicate")

        with patch("PySide6.QtWidgets.QMessageBox.warning") as warning:
            dialog._on_save()
            warning.assert_called_once()
            assert "10.0.0.1" in warning.call_args[0][2]

        assert len(list_devices(session)) == 1


def test_test_connection_reports_failure_clearly(app, session_factory):
    with session_factory() as session:
        dialog = DeviceDialog(session, MASTER_PASSWORD)
        _fill_valid_form(dialog)

        with patch("ui.device_dialog.SSHDriver") as ssh_driver_cls:
            ssh_driver_cls.return_value.__enter__.side_effect = DriverConnectionError(
                "SSH: uređaj 10.0.0.1:22 nije dostupan"
            )
            dialog._on_test_connection()

        assert dialog.test_result_label.text().startswith("✗")
        assert "nije dostupan" in dialog.test_result_label.text()


def test_test_connection_reports_success(app, session_factory):
    with session_factory() as session:
        dialog = DeviceDialog(session, MASTER_PASSWORD)
        _fill_valid_form(dialog)

        with patch("ui.device_dialog.SSHDriver") as ssh_driver_cls:
            handle = ssh_driver_cls.return_value.__enter__.return_value
            handle.execute_command.return_value = SHOW_VERSION_OUTPUT
            dialog._on_test_connection()

        assert dialog.test_result_label.text().startswith("✓")
        assert dialog.vendor_edit.text() == "Cisco"
        assert dialog.model_edit.text() == "CSR1000V"


def test_test_connection_opens_manual_selection_when_detection_is_ambiguous(app, session_factory):
    with session_factory() as session:
        dialog = DeviceDialog(session, MASTER_PASSWORD)
        _fill_valid_form(dialog)

        with patch("ui.device_dialog.SSHDriver") as ssh_driver_cls, patch(
            "ui.device_dialog.ManualSelectionDialog"
        ) as manual_dialog_cls:
            handle = ssh_driver_cls.return_value.__enter__.return_value
            handle.execute_command.return_value = "Cisco IOS Software, Version 17.03.05"

            manual_dialog = manual_dialog_cls.return_value
            manual_dialog.exec.return_value = manual_dialog_cls.DialogCode.Accepted
            manual_dialog.selected_vendor = "Cisco"
            manual_dialog.selected_model = "CSR1000V"

            dialog._on_test_connection()

            manual_dialog_cls.assert_called_once()
            assert "nije moguće utvrditi" in manual_dialog_cls.call_args.kwargs["reason"].lower()

        assert dialog.manual_radio.isChecked()
        assert dialog.vendor_edit.text() == "Cisco"
        assert dialog.model_edit.text() == "CSR1000V"
        assert dialog.test_result_label.text().startswith("✓")


def test_manual_selection_cancelled_keeps_auto_mode_and_shows_reason(app, session_factory):
    with session_factory() as session:
        dialog = DeviceDialog(session, MASTER_PASSWORD)
        _fill_valid_form(dialog)

        with patch("ui.device_dialog.SSHDriver") as ssh_driver_cls, patch(
            "ui.device_dialog.ManualSelectionDialog"
        ) as manual_dialog_cls:
            handle = ssh_driver_cls.return_value.__enter__.return_value
            handle.execute_command.return_value = "Cisco IOS Software, Version 17.03.05"

            manual_dialog = manual_dialog_cls.return_value
            manual_dialog.exec.return_value = manual_dialog_cls.DialogCode.Rejected

            dialog._on_test_connection()

        assert dialog.auto_radio.isChecked()
        assert dialog.model_edit.text() == ""
        assert dialog.test_result_label.text().startswith("✓")
        assert "ručni izbor" in dialog.test_result_label.text().lower()


def test_restconf_test_connection_is_clearly_unsupported(app, session_factory):
    with session_factory() as session:
        dialog = DeviceDialog(session, MASTER_PASSWORD)
        _fill_valid_form(dialog)
        dialog.protocol_combo.setCurrentText("RESTCONF")

        dialog._on_test_connection()

        assert dialog.test_result_label.text().startswith("✗")
        assert "RESTCONF" in dialog.test_result_label.text()


def test_edit_prefills_username_and_keeps_password_when_left_blank(app, session_factory):
    from db.credentials import set_device_credentials
    from db.devices import create_device

    with session_factory() as session:
        device = create_device(session, host="10.0.0.1", hostname="R1", protocol="NETCONF", netconf_port=830)
        set_device_credentials(session, device.id, "admin", "cisco", MASTER_PASSWORD)

        dialog = DeviceDialog(session, MASTER_PASSWORD, device=device)
        assert dialog.username_edit.text() == "admin"
        assert dialog.password_edit.text() == ""

        dialog.name_edit.setText("R1-novi")
        with patch("PySide6.QtWidgets.QMessageBox.warning") as warning:
            dialog._on_save()
        warning.assert_not_called()
        assert list_devices(session)[0].hostname == "R1-novi"
        assert get_device_credentials(session, device.id, MASTER_PASSWORD) == ("admin", "cisco")


def test_failed_connection_test_clears_previous_detection(app, session_factory):
    with session_factory() as session:
        dialog = DeviceDialog(session, MASTER_PASSWORD)
        _fill_valid_form(dialog)
        dialog.vendor_edit.setText("Cisco")
        dialog.model_edit.setText("CSR1000V")
        dialog.os_version_edit.setText("17.03.05")
        with patch("ui.device_dialog.SSHDriver") as ssh_driver_cls:
            ssh_driver_cls.return_value.__enter__.side_effect = DriverConnectionError("nije dostupan")
            dialog._on_test_connection()
        assert dialog.vendor_edit.text() == ""
        assert dialog.model_edit.text() == ""
        assert dialog.os_version_edit.text() == ""
