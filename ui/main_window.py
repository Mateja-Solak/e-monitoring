from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import Qt

from db.credentials import MasterPasswordError, get_device_credentials
from db.devices import delete_device, list_devices
from db.engine import make_engine, make_session_factory
from db.models import Device
from discovery.topology import discover_topology, make_db_credential_provider
from monitoring.polling import PollingService
from ui.device_detail_panel import DeviceDetailPanel
from ui.device_dialog import DeviceDialog
from ui.failover_pairs_screen import FailoverPairsScreen
from ui.topology_graph_view import TopologyGraphWidget

UNKNOWN_STATUS = "Nepoznato"
REACHABLE_STATUS = "Dostupan"
UNREACHABLE_STATUS = "Nedostupan"


class MainWindow(QMainWindow):
    """Main application window (FE01), wired to the device add/edit/delete screen (FE02)
    and the device list / interface detail screen (FE04).

    Lays out the device list, the device-detail/graph area, and the log panel. Selecting
    a device loads its interfaces from the DB and starts PollingService (BE10/BE13) if a
    master password is already known; polling signals keep the list status and the
    interface table current without any manual refresh.
    """

    def __init__(self, session_factory=None) -> None:
        super().__init__()
        self.setWindowTitle("E-Monitoring")
        self.resize(1100, 700)

        self._session_factory = session_factory or make_session_factory(make_engine())
        self._master_password: Optional[str] = None
        self._polling_service: Optional[PollingService] = None
        self._device_status: dict[int, str] = {}
        self._selected_device_id_for_detail: Optional[int] = None

        self._build_menu_bar()
        self._build_central_widget()
        self._build_status_bar()
        self.refresh_device_list()

    def _build_menu_bar(self) -> None:
        menu_bar = self.menuBar()

        file_menu = menu_bar.addMenu("&Fajl")
        exit_action = file_menu.addAction("&Izlaz")
        exit_action.triggered.connect(self.close)

        view_menu = menu_bar.addMenu("&Prikaz")
        failover_pairs_action = view_menu.addAction("&Failover parovi...")
        failover_pairs_action.triggered.connect(self._on_open_failover_pairs)

        menu_bar.addMenu("&Pomoć")

    def _build_central_widget(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.device_list = QListWidget()
        self.device_list.itemSelectionChanged.connect(self._on_device_selected)

        self.add_device_button = QPushButton("Dodaj")
        self.add_device_button.clicked.connect(self._on_add_device)
        self.edit_device_button = QPushButton("Izmijeni")
        self.edit_device_button.clicked.connect(self._on_edit_device)
        self.delete_device_button = QPushButton("Obriši")
        self.delete_device_button.clicked.connect(self._on_delete_device)

        device_buttons = QHBoxLayout()
        device_buttons.addWidget(self.add_device_button)
        device_buttons.addWidget(self.edit_device_button)
        device_buttons.addWidget(self.delete_device_button)

        splitter.addWidget(self._panel("Uređaji", self.device_list, device_buttons))

        middle_splitter = QSplitter(Qt.Orientation.Vertical)

        self.detail_panel = DeviceDetailPanel()
        middle_splitter.addWidget(self._panel("Detalji uređaja", self.detail_panel))

        self.graph_area = TopologyGraphWidget()
        self.graph_area.deviceSelected.connect(self._on_graph_device_selected)
        self.graph_area.rediscoverRequested.connect(self._on_rediscover_topology)
        middle_splitter.addWidget(self._panel("Graf", self.graph_area))

        middle_splitter.setSizes([400, 250])
        splitter.addWidget(middle_splitter)

        self.log_panel = QPlainTextEdit()
        self.log_panel.setReadOnly(True)
        splitter.addWidget(self._panel("Log", self.log_panel))

        splitter.setSizes([250, 550, 300])
        self.setCentralWidget(splitter)

    @staticmethod
    def _panel(title: str, content: QWidget, extra_layout=None) -> QGroupBox:
        box = QGroupBox(title)
        layout = QVBoxLayout(box)
        layout.addWidget(content)
        if extra_layout is not None:
            layout.addLayout(extra_layout)
        return box

    def _build_status_bar(self) -> None:
        self.device_count_label = QLabel("Uređaji: 0")
        self.polling_status_label = QLabel("Polling: zaustavljen")

        status_bar = self.statusBar()
        status_bar.addWidget(self.device_count_label)
        status_bar.addPermanentWidget(self.polling_status_label)

    def set_device_count(self, count: int) -> None:
        self.device_count_label.setText(f"Uređaji: {count}")

    def set_polling_status(self, running: bool) -> None:
        text = "Polling: aktivan" if running else "Polling: zaustavljen"
        self.polling_status_label.setText(text)

    def closeEvent(self, event) -> None:
        if self._polling_service is not None:
            self._polling_service.stop()
        super().closeEvent(event)

    # -- device list ---------------------------------------------------

    @staticmethod
    def _device_item_text(device: Device, status: str) -> str:
        name = device.hostname or device.host
        return f"{name} ({device.host}) — {status}"

    def refresh_device_list(self) -> None:
        self.device_list.clear()
        with self._session_factory() as session:
            devices = list_devices(session)
            for device in devices:
                status = self._device_status.get(device.id, UNKNOWN_STATUS)
                item = QListWidgetItem(self._device_item_text(device, status))
                item.setData(Qt.ItemDataRole.UserRole, device.id)
                self.device_list.addItem(item)
            self.graph_area.load_topology(session)
        self.set_device_count(self.device_list.count())
        if self._master_password is not None:
            self._start_polling()

    def _item_for_device(self, device_id: int) -> Optional[QListWidgetItem]:
        for row in range(self.device_list.count()):
            item = self.device_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == device_id:
                return item
        return None

    def _selected_device_id(self) -> Optional[int]:
        item = self.device_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _ensure_master_password(self) -> Optional[str]:
        if self._master_password is not None:
            return self._master_password
        password, ok = QInputDialog.getText(
            self,
            "Master lozinka",
            "Unesite master lozinku za pristup kredencijalima uređaja:",
            QLineEdit.EchoMode.Password,
        )
        if not ok or not password:
            return None
        self._master_password = password
        return password

    # -- device add/edit/delete (FE02) ----------------------------------

    def _on_add_device(self) -> None:
        master_password = self._ensure_master_password()
        if master_password is None:
            return
        with self._session_factory() as session:
            dialog = DeviceDialog(session, master_password, parent=self)
            if dialog.exec() == DeviceDialog.DialogCode.Accepted:
                self.refresh_device_list()

    def _on_edit_device(self) -> None:
        device_id = self._selected_device_id()
        if device_id is None:
            QMessageBox.information(self, "Izmijeni uređaj", "Odaberite uređaj iz liste.")
            return
        master_password = self._ensure_master_password()
        if master_password is None:
            return
        with self._session_factory() as session:
            device = session.get(Device, device_id)
            dialog = DeviceDialog(session, master_password, device=device, parent=self)
            if dialog.exec() == DeviceDialog.DialogCode.Accepted:
                self.refresh_device_list()

    def _on_delete_device(self) -> None:
        device_id = self._selected_device_id()
        if device_id is None:
            QMessageBox.information(self, "Obriši uređaj", "Odaberite uređaj iz liste.")
            return
        confirm = QMessageBox.question(
            self,
            "Obriši uređaj",
            "Da li ste sigurni da želite obrisati odabrani uređaj?",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        with self._session_factory() as session:
            delete_device(session, device_id)
        self.refresh_device_list()

    # -- device detail + polling (FE04) ----------------------------------

    def _on_device_selected(self) -> None:
        device_id = self._selected_device_id()
        self._selected_device_id_for_detail = device_id
        if device_id is None:
            self.detail_panel.clear()
            return

        if self._ensure_master_password() is not None:
            self._ensure_polling_running()

        status = self._device_status.get(device_id, UNKNOWN_STATUS)
        with self._session_factory() as session:
            self.detail_panel.load_device(session, device_id, status=status)

    def _ensure_polling_running(self) -> None:
        if self._polling_service is None:
            self._start_polling()

    def _start_polling(self) -> None:
        with self._session_factory() as session:
            device_ids = [device.id for device in list_devices(session)]

        if self._polling_service is not None:
            self._polling_service.stop()
            self._polling_service = None

        if not device_ids:
            self.set_polling_status(False)
            return

        self._polling_service = PollingService(
            self._session_factory, device_ids, self._master_password, parent=self
        )
        self._polling_service.interface_state_changed.connect(self._on_polling_activity)
        self._polling_service.traffic_sample.connect(self._on_polling_activity)
        self._polling_service.device_reachable.connect(self._on_device_reachable)
        self._polling_service.device_unreachable.connect(self._on_device_unreachable)
        self._polling_service.start()
        self.set_polling_status(True)

    def _on_polling_activity(self, device_id: int, *_rest) -> None:
        self._mark_device_status(device_id, REACHABLE_STATUS)

    def _on_device_reachable(self, device_id: int) -> None:
        self._mark_device_status(device_id, REACHABLE_STATUS)

    def _on_device_unreachable(self, device_id: int, message: str) -> None:
        self._mark_device_status(device_id, UNREACHABLE_STATUS)
        self.log_panel.appendPlainText(f"Uređaj {device_id} nedostupan: {message}")

    def _mark_device_status(self, device_id: int, status: str) -> None:
        self._device_status[device_id] = status
        with self._session_factory() as session:
            device = session.get(Device, device_id)
            if device is not None:
                item = self._item_for_device(device_id)
                if item is not None:
                    item.setText(self._device_item_text(device, status))
            self.graph_area.update_live_state(session)
            if device_id == self._selected_device_id_for_detail:
                self.detail_panel.load_device(session, device_id, status=status)

    # -- failover pairs (FE07) ------------------------------------------

    def _on_open_failover_pairs(self) -> None:
        dialog = FailoverPairsScreen(self._session_factory, parent=self)
        dialog.exec()

    # -- topology graph (FE05) ----------------------------------------

    def _on_graph_device_selected(self, device_id: int) -> None:
        item = self._item_for_device(device_id)
        if item is not None:
            self.device_list.setCurrentItem(item)

    def _on_rediscover_topology(self) -> None:
        start_device_id = self._selected_device_id()
        with self._session_factory() as session:
            devices = list_devices(session)
            if start_device_id is None and devices:
                start_device_id = devices[0].id
            if start_device_id is None:
                QMessageBox.information(
                    self, "Otkrivanje topologije", "Nema uređaja od kojeg bi otkrivanje počelo."
                )
                return

            master_password = self._ensure_master_password()
            if master_password is None:
                return

            start_device = session.get(Device, start_device_id)
            try:
                creds = get_device_credentials(session, start_device.id, master_password)
            except MasterPasswordError as exc:
                QMessageBox.warning(self, "Otkrivanje topologije", str(exc))
                return
            if creds is None:
                QMessageBox.information(
                    self,
                    "Otkrivanje topologije",
                    f"Uređaj {start_device.hostname or start_device.host} nema sačuvane kredencijale.",
                )
                return
            username, password = creds

            try:
                discover_topology(
                    session,
                    start_host=start_device.host,
                    start_username=username,
                    start_password=password,
                    start_hostname=start_device.hostname,
                    credential_provider=make_db_credential_provider(session, master_password),
                )
            except MasterPasswordError as exc:
                QMessageBox.warning(self, "Otkrivanje topologije", str(exc))
                return

        self.refresh_device_list()
