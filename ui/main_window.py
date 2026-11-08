from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import Qt

from db.devices import delete_device, list_devices
from db.engine import make_engine, make_session_factory
from db.models import Device
from ui.device_dialog import DeviceDialog


class MainWindow(QMainWindow):
    """Skeleton of the main application window (FE01), now wired to the device
    add/edit/delete screen (FE02).

    Lays out the three panels (device list, graph area, log panel) and the menu/status
    bar that later screens/features plug into. The graph and log panels are still empty
    placeholders - populating them is the job of later tickets.
    """

    def __init__(self, session_factory=None) -> None:
        super().__init__()
        self.setWindowTitle("E-Monitoring")
        self.resize(1100, 700)

        self._session_factory = session_factory or make_session_factory(make_engine())
        self._master_password: Optional[str] = None

        self._build_menu_bar()
        self._build_central_widget()
        self._build_status_bar()
        self.refresh_device_list()

    def _build_menu_bar(self) -> None:
        menu_bar = self.menuBar()

        file_menu = menu_bar.addMenu("&Fajl")
        exit_action = file_menu.addAction("&Izlaz")
        exit_action.triggered.connect(self.close)

        menu_bar.addMenu("&Prikaz")
        menu_bar.addMenu("&Pomoć")

    def _build_central_widget(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.device_list = QListWidget()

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

        self.graph_area = QWidget()
        splitter.addWidget(self._panel("Graf", self.graph_area))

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

    def refresh_device_list(self) -> None:
        self.device_list.clear()
        with self._session_factory() as session:
            devices = list_devices(session)
            for device in devices:
                self.device_list.addItem(f"{device.hostname or device.host} ({device.host})")
            self.device_list.setProperty("device_ids", [d.id for d in devices])
        self.set_device_count(self.device_list.count())

    def _selected_device_id(self) -> Optional[int]:
        row = self.device_list.currentRow()
        if row < 0:
            return None
        device_ids = self.device_list.property("device_ids") or []
        return device_ids[row] if row < len(device_ids) else None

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
