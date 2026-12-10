from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtGui import QBrush, QColor
from sqlalchemy.orm import Session

from db.interfaces import latest_traffic_sample, list_interfaces
from db.models import Device, Interface, TrafficSample
from ui.theme import COLORS

STATUS_COLORS = {
    "Aktivan": COLORS["success"],
    "Neaktivan": COLORS["danger"],
    "Administrativno isključen": COLORS["warning"],
}

COLUMNS = ["Naziv", "Status", "Brzina", "IP adresa", "Saobraćaj"]


def _format_speed(speed_mbps: Optional[int]) -> str:
    return f"{speed_mbps} Mbps" if speed_mbps else "-"


def _format_status(admin_up: Optional[bool], oper_up: Optional[bool]) -> str:
    if admin_up is False:
        return "Administrativno isključen"
    return "Aktivan" if oper_up else "Neaktivan"


def _format_traffic(sample: Optional[TrafficSample]) -> str:
    if sample is None or sample.in_bps is None or sample.out_bps is None:
        return "-"
    return f"↓ {sample.in_bps / 1_000_000:.2f} Mbps  ↑ {sample.out_bps / 1_000_000:.2f} Mbps"


class DeviceDetailPanel(QWidget):
    """Interface table + vendor/model/OS header for the selected device (FE04).

    Just renders whatever's currently in the DB - MainWindow re-calls load_device()
    whenever PollingService (BE10/BE13) reports new state for the selected device, so
    the table tracks live state without the user doing anything.
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        self.info_label = QLabel("Odaberite uređaj iz liste.")
        self.info_label.setWordWrap(True)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)

        layout = QVBoxLayout(self)
        layout.addWidget(self.info_label)
        layout.addWidget(self.table)

    def clear(self) -> None:
        self.info_label.setText("Odaberite uređaj iz liste.")
        self.table.setRowCount(0)

    def load_device(self, session: Session, device_id: int, status: str = "Nepoznato") -> None:
        device = session.get(Device, device_id)
        if device is None:
            self.clear()
            return

        name = device.hostname or device.host
        vendor = device.vendor or "-"
        model = device.model or "-"
        os_version = device.os_version or "-"
        self.info_label.setText(
            f"{name} ({device.host}) — {status}\n"
            f"Proizvođač: {vendor}    Model: {model}    OS verzija: {os_version}"
        )

        interfaces: list[Interface] = list_interfaces(session, device_id)
        self.table.setRowCount(len(interfaces))
        for row, iface in enumerate(interfaces):
            sample = latest_traffic_sample(session, iface.id)
            values = [
                iface.name,
                _format_status(iface.admin_up, iface.oper_up),
                _format_speed(iface.speed_mbps),
                iface.ip_address or "-",
                _format_traffic(sample),
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col == 1 and value in STATUS_COLORS:
                    item.setForeground(QBrush(QColor(STATUS_COLORS[value])))
                self.table.setItem(row, col, item)
