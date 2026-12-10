from __future__ import annotations

import ipaddress
from typing import Optional

from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from db.credentials import MasterPasswordError, get_device_credentials, set_device_credentials
from db.devices import create_device, update_device
from db.models import Credential, Device
from drivers.base import DriverError
from drivers.detect import VENDOR_DRIVER_MAP, detect_device
from drivers.netconf import NetconfDriver
from drivers.ssh import SSHDriver
from ui.manual_selection_dialog import ManualSelectionDialog
from ui.theme import COLORS

PROTOCOLS = ["SSH", "NETCONF", "RESTCONF"]
DEFAULT_PORTS = {"SSH": 22, "NETCONF": 830, "RESTCONF": 443}


class DeviceDialog(QDialog):
    """Add/edit screen for a single device (FE02).

    "Testiraj konekciju" opens a real SSH/NETCONF session (nothing is written to the DB
    yet) to confirm reachability and, in auto mode, to run vendor/model detection (BE06).
    Save persists the device row plus its encrypted credentials (BE09).
    """

    def __init__(
        self,
        session: Session,
        master_password: str,
        device: Optional[Device] = None,
        parent=None,
    ):
        super().__init__(parent)
        self._session = session
        self._master_password = master_password
        self._device = device
        self._has_credentials = False

        self.setWindowTitle("Izmijeni uređaj" if device else "Dodaj uređaj")
        self._build_ui()
        if device is not None:
            self._load_from_device(device)

    def _build_ui(self) -> None:
        self.name_edit = QLineEdit()
        self.ip_edit = QLineEdit()

        self.protocol_combo = QComboBox()
        self.protocol_combo.addItems(PROTOCOLS)
        self.protocol_combo.currentTextChanged.connect(self._on_protocol_changed)

        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(DEFAULT_PORTS["SSH"])

        self.username_edit = QLineEdit()

        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)

        self.auto_radio = QRadioButton("Automatska")
        self.manual_radio = QRadioButton("Ručna")
        self.auto_radio.setChecked(True)
        self._detection_group = QButtonGroup(self)
        self._detection_group.addButton(self.auto_radio)
        self._detection_group.addButton(self.manual_radio)
        self.manual_radio.toggled.connect(self._on_detection_mode_changed)

        self.vendor_edit = QLineEdit()
        self.model_edit = QLineEdit()
        self.os_version_edit = QLineEdit()

        self.test_button = QPushButton("Testiraj konekciju")
        self.test_button.clicked.connect(self._on_test_connection)
        self.test_result_label = QLabel("")
        self.test_result_label.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Naziv:", self.name_edit)
        form.addRow("IP adresa:", self.ip_edit)
        form.addRow("Protokol:", self.protocol_combo)
        form.addRow("Port:", self.port_spin)
        form.addRow("Korisničko ime:", self.username_edit)
        form.addRow("Lozinka:", self.password_edit)

        detection_row = QHBoxLayout()
        detection_row.addWidget(self.auto_radio)
        detection_row.addWidget(self.manual_radio)
        form.addRow("Detekcija:", detection_row)
        form.addRow("Vendor:", self.vendor_edit)
        form.addRow("Model:", self.model_edit)
        form.addRow("OS verzija:", self.os_version_edit)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self._on_save)
        button_box.rejected.connect(self.reject)

        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(14)
        layout.addLayout(form)
        layout.addWidget(self.test_button)
        layout.addWidget(self.test_result_label)
        layout.addWidget(button_box)

        self._on_detection_mode_changed(False)

    def _on_protocol_changed(self, protocol: str) -> None:
        self.port_spin.setValue(DEFAULT_PORTS.get(protocol, self.port_spin.value()))

    def _on_detection_mode_changed(self, manual: bool) -> None:
        for field in (self.vendor_edit, self.model_edit, self.os_version_edit):
            field.setEnabled(manual)

    def _load_from_device(self, device: Device) -> None:
        self.name_edit.setText(device.hostname or "")
        self.ip_edit.setText(device.host)
        self.protocol_combo.setCurrentText(device.protocol)
        if device.protocol == "NETCONF":
            self.port_spin.setValue(device.netconf_port)
        elif device.protocol == "SSH":
            self.port_spin.setValue(device.ssh_port)
        else:  # RESTCONF port se ne čuva u bazi
            self.port_spin.setValue(DEFAULT_PORTS.get(device.protocol, 443))
        # Kredencijali: korisničko ime se prikazuje, lozinka ostaje prazna = zadrži postojeću.
        credential = (
            self._session.query(Credential).filter_by(device_id=device.id).one_or_none()
            if device.id is not None
            else None
        )
        self._has_credentials = credential is not None
        if credential is not None:
            self.username_edit.setText(credential.username)
            self.password_edit.setPlaceholderText("ostavite prazno za postojeću lozinku")
        if device.vendor or device.model or device.os_version:
            self.manual_radio.setChecked(True)
            self.vendor_edit.setText(device.vendor or "")
            self.model_edit.setText(device.model or "")
            self.os_version_edit.setText(device.os_version or "")

    def _show_test_result(self, ok: bool, message: str) -> None:
        self.test_result_label.setText(("✓ " if ok else "✗ ") + message)
        color = COLORS["success"] if ok else COLORS["danger"]
        self.test_result_label.setStyleSheet(f"color: {color}; font-weight: 600;")

    def _validated_ip(self) -> Optional[str]:
        ip_text = self.ip_edit.text().strip()
        try:
            ipaddress.ip_address(ip_text)
        except ValueError:
            return None
        return ip_text

    def _on_test_connection(self) -> None:
        ip = self._validated_ip()
        if ip is None:
            self._show_test_result(False, "Nevažeća IP adresa.")
            return

        protocol = self.protocol_combo.currentText()
        port = self.port_spin.value()
        username = self.username_edit.text()
        password = self.password_edit.text()
        if not password and self._has_credentials:
            try:
                existing = get_device_credentials(self._session, self._device.id, self._master_password)
            except MasterPasswordError as exc:
                self._show_test_result(False, f"Postojeća lozinka nije dostupna: {exc}")
                return
            password = existing[1] if existing else ""

        if protocol == "RESTCONF":
            self._show_test_result(False, "RESTCONF konekcija još nije podržana.")
            return

        try:
            if protocol == "SSH":
                with SSHDriver(host=ip, username=username, password=password, port=port) as driver:
                    show_version_output = driver.execute_command("show version")
                detection_kwargs = {"show_version_output": show_version_output}
            else:  # NETCONF
                with NetconfDriver(host=ip, username=username, password=password, port=port) as driver:
                    capabilities = driver.get_capabilities()
                detection_kwargs = {"netconf_capabilities": capabilities}
        except DriverError as exc:
            if self.auto_radio.isChecked():
                # Ne ostavljati vendor/model iz prethodnog (uspješnog) testa drugog uređaja.
                for field in (self.vendor_edit, self.model_edit, self.os_version_edit):
                    field.clear()
            self._show_test_result(False, str(exc))
            return

        if self.auto_radio.isChecked():
            result = detect_device(**detection_kwargs)
            self.vendor_edit.setText(result.vendor or "")
            self.model_edit.setText(result.model or "")
            self.os_version_edit.setText(result.os_version or "")
            if result.manual_selection_required:
                self._open_manual_selection_dialog(result.reason)
                return

        self._show_test_result(True, "Konekcija uspješna.")

    def _open_manual_selection_dialog(self, reason: Optional[str]) -> None:
        dialog = ManualSelectionDialog(parent=self, reason=reason)
        if dialog.exec() != ManualSelectionDialog.DialogCode.Accepted:
            self._show_test_result(True, f"Konekcija uspješna, ali {reason}.")
            return

        self.manual_radio.setChecked(True)
        self.vendor_edit.setText(dialog.selected_vendor or "")
        self.model_edit.setText(dialog.selected_model or "")
        self._show_test_result(
            True, f"Konekcija uspješna. YANG model učitan za {dialog.selected_vendor}/{dialog.selected_model}."
        )

    def _on_save(self) -> None:
        ip = self._validated_ip()
        if ip is None:
            QMessageBox.warning(self, "Nevažeći unos", "Unesite ispravnu IP adresu.")
            return

        name = self.name_edit.text().strip()
        username = self.username_edit.text().strip()
        password = self.password_edit.text()
        keep_password = not password and self._has_credentials
        if not name or not username or (not password and not keep_password):
            QMessageBox.warning(
                self, "Nevažeći unos", "Naziv, korisničko ime i lozinka su obavezni."
            )
            return
        if keep_password:
            try:
                existing = get_device_credentials(self._session, self._device.id, self._master_password)
            except MasterPasswordError as exc:
                QMessageBox.warning(self, "Nevažeći unos", f"Postojeća lozinka nije dostupna: {exc}")
                return
            password = existing[1] if existing else ""

        protocol = self.protocol_combo.currentText()
        port = self.port_spin.value()
        ssh_port = port if protocol == "SSH" else 22
        netconf_port = port if protocol == "NETCONF" else 830

        vendor = self.vendor_edit.text().strip() or None
        model = self.model_edit.text().strip() or None
        os_version = self.os_version_edit.text().strip() or None
        driver = VENDOR_DRIVER_MAP.get(vendor) if vendor else None

        try:
            if self._device is None:
                device = create_device(
                    self._session,
                    host=ip,
                    hostname=name,
                    protocol=protocol,
                    ssh_port=ssh_port,
                    netconf_port=netconf_port,
                    vendor=vendor,
                    model=model,
                    os_version=os_version,
                    driver=driver,
                )
            else:
                device = update_device(
                    self._session,
                    self._device.id,
                    host=ip,
                    hostname=name,
                    protocol=protocol,
                    ssh_port=ssh_port,
                    netconf_port=netconf_port,
                    vendor=vendor,
                    model=model,
                    os_version=os_version,
                    driver=driver,
                )
        except IntegrityError:
            self._session.rollback()
            QMessageBox.warning(
                self, "Nevažeći unos", f"Uređaj sa IP adresom {ip} već postoji."
            )
            return

        set_device_credentials(self._session, device.id, username, password, self._master_password)
        self._device = device
        self.accept()

    @property
    def device(self) -> Optional[Device]:
        return self._device
