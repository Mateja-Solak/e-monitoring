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
    QLineEdit,
    QMessageBox,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
)
from sqlalchemy.orm import Session

from db.devices import list_devices
from db.failover_pairs import create_failover_pair, update_failover_pair
from db.interfaces import list_interfaces
from db.models import FailbackMode, FailoverPair

DEFAULT_HOLD_DOWN_S = 30


class FailoverPairDialog(QDialog):
    """Add/edit screen for a single failover pair (FE07).

    Primary/secondary interface dropdowns cascade off the chosen device's interfaces
    (BE08). Saving just persists the row - BE14's FailoverManager only sees the change
    on its next reload_pairs() call.
    """

    def __init__(self, session: Session, pair: Optional[FailoverPair] = None, parent=None):
        super().__init__(parent)
        self._session = session
        self._pair = pair

        self.setWindowTitle("Izmijeni failover par" if pair else "Dodaj failover par")
        self._build_ui()
        if pair is not None:
            self._load_from_pair(pair)
        else:
            self._on_device_changed()

    def _build_ui(self) -> None:
        self.device_combo = QComboBox()
        for device in list_devices(self._session):
            self.device_combo.addItem(device.hostname or device.host, device.id)
        self.device_combo.currentIndexChanged.connect(self._on_device_changed)

        self.primary_combo = QComboBox()
        self.secondary_combo = QComboBox()

        self.auto_radio = QRadioButton("Automatski")
        self.manual_radio = QRadioButton("Ručni")
        self.auto_radio.setChecked(True)
        self._mode_group = QButtonGroup(self)
        self._mode_group.addButton(self.auto_radio)
        self._mode_group.addButton(self.manual_radio)

        self.hold_down_spin = QSpinBox()
        self.hold_down_spin.setRange(0, 3600)
        self.hold_down_spin.setValue(DEFAULT_HOLD_DOWN_S)
        self.hold_down_spin.setSuffix(" s")

        self.destination_network_edit = QLineEdit()
        self.destination_network_edit.setPlaceholderText("npr. 172.16.2.0/24 (opciono)")
        self.next_hop_edit = QLineEdit()
        self.next_hop_edit.setPlaceholderText("npr. 10.0.13.2 (opciono)")

        form = QFormLayout()
        form.addRow("Uređaj:", self.device_combo)
        form.addRow("Primarni interfejs:", self.primary_combo)
        form.addRow("Sekundarni interfejs:", self.secondary_combo)

        mode_row = QHBoxLayout()
        mode_row.addWidget(self.auto_radio)
        mode_row.addWidget(self.manual_radio)
        form.addRow("Failback režim:", mode_row)
        form.addRow("Hold-down vrijeme:", self.hold_down_spin)
        form.addRow("Odredišna mreža (floating ruta):", self.destination_network_edit)
        form.addRow("Next-hop:", self.next_hop_edit)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        button_box.accepted.connect(self._on_save)
        button_box.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(button_box)

    def _on_device_changed(self) -> None:
        device_id = self.device_combo.currentData()
        self.primary_combo.clear()
        self.secondary_combo.clear()
        if device_id is None:
            return
        for iface in list_interfaces(self._session, device_id):
            self.primary_combo.addItem(iface.name, iface.id)
            self.secondary_combo.addItem(iface.name, iface.id)

    def _load_from_pair(self, pair: FailoverPair) -> None:
        index = self.device_combo.findData(pair.device_id)
        if index >= 0:
            self.device_combo.setCurrentIndex(index)
        self._on_device_changed()

        primary_index = self.primary_combo.findData(pair.primary_interface_id)
        if primary_index >= 0:
            self.primary_combo.setCurrentIndex(primary_index)
        secondary_index = self.secondary_combo.findData(pair.secondary_interface_id)
        if secondary_index >= 0:
            self.secondary_combo.setCurrentIndex(secondary_index)

        if pair.failback_mode == FailbackMode.MANUAL:
            self.manual_radio.setChecked(True)
        else:
            self.auto_radio.setChecked(True)
        self.hold_down_spin.setValue(pair.hold_down_s)
        self.destination_network_edit.setText(pair.destination_network or "")
        self.next_hop_edit.setText(pair.next_hop or "")

    def _validated_route_config(self) -> Optional[tuple[Optional[str], Optional[str]]]:
        """Returns (destination_network, next_hop), both None if left blank, or None on
        invalid input (caller should show a warning)."""
        destination_network = self.destination_network_edit.text().strip() or None
        next_hop = self.next_hop_edit.text().strip() or None
        if bool(destination_network) != bool(next_hop):
            return None
        if destination_network is not None:
            try:
                ipaddress.ip_network(destination_network, strict=False)
                ipaddress.ip_address(next_hop)
            except ValueError:
                return None
        return destination_network, next_hop

    def _on_save(self) -> None:
        device_id = self.device_combo.currentData()
        primary_id = self.primary_combo.currentData()
        secondary_id = self.secondary_combo.currentData()

        if device_id is None or primary_id is None or secondary_id is None:
            QMessageBox.warning(
                self, "Nevažeći unos", "Odaberite uređaj, primarni i sekundarni interfejs."
            )
            return
        if primary_id == secondary_id:
            QMessageBox.warning(
                self, "Nevažeći unos", "Primarni i sekundarni interfejs ne mogu biti isti."
            )
            return

        route_config = self._validated_route_config()
        if route_config is None:
            QMessageBox.warning(
                self,
                "Nevažeći unos",
                "Odredišna mreža i next-hop moraju biti popunjeni zajedno i u ispravnom formatu"
                " (npr. 172.16.2.0/24 i 10.0.13.2), ili oba prazna.",
            )
            return
        destination_network, next_hop = route_config

        failback_mode = FailbackMode.MANUAL if self.manual_radio.isChecked() else FailbackMode.AUTO
        hold_down_s = self.hold_down_spin.value()

        if self._pair is None:
            self._pair = create_failover_pair(
                self._session,
                device_id=device_id,
                primary_interface_id=primary_id,
                secondary_interface_id=secondary_id,
                failback_mode=failback_mode,
                hold_down_s=hold_down_s,
                destination_network=destination_network,
                next_hop=next_hop,
            )
        else:
            update_failover_pair(
                self._session,
                self._pair.id,
                device_id=device_id,
                primary_interface_id=primary_id,
                secondary_interface_id=secondary_id,
                failback_mode=failback_mode,
                hold_down_s=hold_down_s,
                destination_network=destination_network,
                next_hop=next_hop,
            )
        self.accept()

    @property
    def pair(self) -> Optional[FailoverPair]:
        return self._pair
