from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QFrame,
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
    QStyle,
    QSystemTrayIcon,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import QSettings, Qt, QTimer

from db.credentials import MasterPasswordError, get_device_credentials, verify_master_password
from db.devices import delete_device, list_devices
from db.engine import make_engine, make_session_factory
from db.models import Credential, Device, EventLevel, FailoverPair
from discovery.topology import discover_topology, make_db_credential_provider
from drivers.base import DriverError, DriverNotSupportedError
from drivers.netconf import NetconfDriver
from failover.manager import FailoverManager
from monitoring.polling import PollingService
from ui.device_detail_panel import DeviceDetailPanel
from ui.device_dialog import DeviceDialog
from ui.event_log_view import EventLogWidget
from ui.failover_pairs_screen import FailoverPairsScreen
from ui.notifications import (
    Notification,
    NotificationBanner,
    NotificationCenter,
    NotificationSettingsDialog,
    default_qsettings,
    load_notification_settings,
    save_notification_settings,
)
from ui.theme import APP_NAME, app_icon, dot_icon, status_color
from ui.topology_graph_view import TopologyGraphWidget

FAILBACK_TIMER_INTERVAL_MS = 5000
TRAY_MESSAGE_MS = 10000

UNKNOWN_STATUS = "Nepoznato"
REACHABLE_STATUS = "Dostupan"
UNREACHABLE_STATUS = "Nedostupan"
# Uređaj otkriven preko LLDP/CDP za koji korisnik još nije unio kredencijale: ne polla se.
UNMANAGED_STATUS = "Neupravljan (nema kredencijala)"


class MainWindow(QMainWindow):
    """Main application window (FE01), wired to the device add/edit/delete screen (FE02)
    and the device list / interface detail screen (FE04).

    Lays out the device list, the device-detail/graph area, and the log panel. Selecting
    a device loads its interfaces from the DB and starts PollingService (BE10/BE13) if a
    master password is already known; polling signals keep the list status and the
    interface table current without any manual refresh.
    """

    def __init__(self, session_factory=None, settings: Optional[QSettings] = None) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon())
        self.resize(1320, 860)

        self._session_factory = session_factory or make_session_factory(make_engine())
        self._master_password: Optional[str] = None
        self._polling_service: Optional[PollingService] = None
        self._failover_manager: Optional[FailoverManager] = None
        self._device_status: dict[int, str] = {}
        self._selected_device_id_for_detail: Optional[int] = None
        self._qsettings = settings if settings is not None else default_qsettings()
        self._notification_settings = load_notification_settings(self._qsettings)

        self._build_menu_bar()
        self._build_central_widget()
        self._build_status_bar()
        self._build_notifications()
        self.refresh_device_list()

        self._failback_timer = QTimer(self)
        self._failback_timer.setInterval(FAILBACK_TIMER_INTERVAL_MS)
        self._failback_timer.timeout.connect(self._on_check_failback_timers)
        self._failback_timer.start()

    def _build_menu_bar(self) -> None:
        menu_bar = self.menuBar()

        file_menu = menu_bar.addMenu("&Fajl")
        notification_settings_action = file_menu.addAction("Postavke &obavijesti...")
        notification_settings_action.triggered.connect(self._on_open_notification_settings)
        file_menu.addSeparator()
        exit_action = file_menu.addAction("&Izlaz")
        exit_action.triggered.connect(self.close)

        view_menu = menu_bar.addMenu("&Prikaz")
        failover_pairs_action = view_menu.addAction("&Failover parovi...")
        failover_pairs_action.triggered.connect(self._on_open_failover_pairs)

        help_menu = menu_bar.addMenu("&Pomoć")
        about_action = help_menu.addAction("&O aplikaciji...")
        about_action.triggered.connect(self._on_about)

    def _on_about(self) -> None:
        QMessageBox.about(
            self,
            "O aplikaciji",
            f"<h3>{APP_NAME}</h3>"
            "<p>Monitoring mrežnih uređaja (SSH/NETCONF), otkrivanje topologije preko "
            "LLDP/CDP i automatski failover/failback statičkih ruta.</p>",
        )

    def _build_central_widget(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.device_list = QListWidget()
        self.device_list.itemSelectionChanged.connect(self._on_device_selected)

        self.add_device_button = QPushButton("Dodaj")
        self.add_device_button.setProperty("accent", True)
        self.add_device_button.clicked.connect(self._on_add_device)
        self.edit_device_button = QPushButton("Izmijeni")
        self.edit_device_button.clicked.connect(self._on_edit_device)
        self.delete_device_button = QPushButton("Obriši")
        self.delete_device_button.setProperty("danger", True)
        self.delete_device_button.clicked.connect(self._on_delete_device)

        device_buttons = QHBoxLayout()
        device_buttons.addWidget(self.add_device_button)
        device_buttons.addWidget(self.edit_device_button)
        device_buttons.addWidget(self.delete_device_button)

        splitter.addWidget(self._panel("Uređaji", self.device_list, device_buttons))

        # Graf dobija svu visinu gornjeg reda; detalji uređaja su tab u donjem panelu,
        # jer tri panela jedan ispod drugog ne staju na 1080p ekran (graf bi bio zgnječen).
        self.graph_area = TopologyGraphWidget()
        self.graph_area.deviceSelected.connect(self._on_graph_device_selected)
        self.graph_area.rediscoverRequested.connect(self._on_rediscover_topology)
        splitter.addWidget(self._panel("Graf", self.graph_area))

        splitter.setSizes([300, 1000])
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)

        # Donji panel preko cijele širine: detalji odabranog uređaja (FE04), log događaja
        # iz baze (FE09, 5 kolona) i "Poruke" - kratke poruke aplikacije koje se ne pišu
        # u bazu (npr. uređaj nedostupan).
        self.detail_panel = DeviceDetailPanel()
        self.event_log = EventLogWidget(self._session_factory)
        self.log_panel = QPlainTextEdit()
        self.log_panel.setReadOnly(True)
        self.log_tabs = QTabWidget()
        self.log_tabs.addTab(self.detail_panel, "Detalji uređaja")
        self.log_tabs.addTab(self.event_log, "Događaji")
        self.log_tabs.addTab(self.log_panel, "Poruke")
        self.log_tabs.setCurrentWidget(self.event_log)

        root_splitter = QSplitter(Qt.Orientation.Vertical)
        root_splitter.addWidget(splitter)
        root_splitter.addWidget(self._panel("Detalji i log", self.log_tabs))
        root_splitter.setSizes([560, 320])
        root_splitter.setStretchFactor(0, 1)
        root_splitter.setStretchFactor(1, 0)

        # FE10: upozorenje u aplikaciji iznad svih panela.
        self.notification_banner = NotificationBanner()
        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)
        central_layout.addWidget(self._build_header())
        body = QVBoxLayout()
        body.setContentsMargins(10, 8, 10, 6)
        body.setSpacing(8)
        body.addWidget(self.notification_banner)
        body.addWidget(root_splitter, 1)
        central_layout.addLayout(body, 1)
        self.setCentralWidget(central)

    def _build_header(self) -> QFrame:
        header = QFrame()
        header.setObjectName("headerBar")
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(34, 34))
        title = QLabel(APP_NAME)
        title.setObjectName("appTitle")
        subtitle = QLabel("Monitoring mreže, topologija i failover")
        subtitle.setObjectName("appSubtitle")
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(title)
        titles.addWidget(subtitle)

        # Brojač uređaja i stanje pollinga kao "chip" oznake u zaglavlju.
        self.device_count_label = QLabel("Uređaji: 0")
        self.device_count_label.setObjectName("chip")
        self.polling_status_label = QLabel("Polling: zaustavljen")
        self.polling_status_label.setObjectName("chip")
        self.polling_status_label.setProperty("state", "off")

        layout = QHBoxLayout(header)
        layout.setContentsMargins(16, 10, 16, 10)
        layout.setSpacing(12)
        layout.addWidget(logo)
        layout.addLayout(titles)
        layout.addStretch(1)
        layout.addWidget(self.device_count_label, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.polling_status_label, 0, Qt.AlignmentFlag.AlignVCenter)
        return header

    @staticmethod
    def _panel(title: str, content: QWidget, extra_layout=None) -> QGroupBox:
        box = QGroupBox(title)
        layout = QVBoxLayout(box)
        layout.addWidget(content)
        if extra_layout is not None:
            layout.addLayout(extra_layout)
        return box

    def _build_status_bar(self) -> None:
        self.statusBar().showMessage("Spremno")

    def set_device_count(self, count: int) -> None:
        self.device_count_label.setText(f"Uređaji: {count}")

    def set_polling_status(self, running: bool) -> None:
        text = "Polling: aktivan" if running else "Polling: zaustavljen"
        self.polling_status_label.setText(text)
        self.polling_status_label.setProperty("state", "ok" if running else "off")
        # Ponovo primijeni QSS da se promjena svojstva "state" vidi.
        self.polling_status_label.style().unpolish(self.polling_status_label)
        self.polling_status_label.style().polish(self.polling_status_label)

    # -- notifications (FE10) ------------------------------------------

    def _build_notifications(self) -> None:
        self._tray_icon: Optional[QSystemTrayIcon] = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            icon = self.windowIcon()
            if icon.isNull():
                icon = self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
            self._tray_icon = QSystemTrayIcon(icon, self)
            self._tray_icon.setToolTip("E-Monitoring")
        self._apply_notification_settings()

        self.notification_center = NotificationCenter(
            self._session_factory, self._notification_settings, parent=self
        )
        self.notification_center.notify.connect(self._on_notification)

    def _apply_notification_settings(self) -> None:
        if self._tray_icon is not None:
            s = self._notification_settings
            self._tray_icon.setVisible(s.enabled and s.system)
        if not self._notification_settings.enabled or not self._notification_settings.in_app:
            self.notification_banner.hide()

    def _on_notification(self, notification: Notification) -> None:
        s = self._notification_settings
        if s.in_app:
            self.notification_banner.show_notification(notification)
        if s.system and self._tray_icon is not None and self._tray_icon.isVisible():
            icon = {
                EventLevel.ERROR: QSystemTrayIcon.MessageIcon.Critical,
                EventLevel.WARNING: QSystemTrayIcon.MessageIcon.Warning,
            }.get(notification.level, QSystemTrayIcon.MessageIcon.Information)
            self._tray_icon.showMessage(notification.title, notification.body, icon, TRAY_MESSAGE_MS)
        self.log_panel.appendPlainText(f"Obavijest: {notification.title}")

    def _on_open_notification_settings(self) -> None:
        dialog = NotificationSettingsDialog(
            self._notification_settings,
            system_available=self._tray_icon is not None,
            parent=self,
        )
        if dialog.exec() == NotificationSettingsDialog.DialogCode.Accepted:
            self.set_notification_settings(dialog.result_settings())

    def set_notification_settings(self, settings) -> None:
        self._notification_settings = settings
        self.notification_center.settings = settings
        save_notification_settings(self._qsettings, settings)
        self._apply_notification_settings()

    def closeEvent(self, event) -> None:
        self.notification_center.stop()
        if self._tray_icon is not None:
            self._tray_icon.hide()
        self._failback_timer.stop()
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
            managed_ids = self._managed_device_ids(session)
            for device in devices:
                default = UNKNOWN_STATUS if device.id in managed_ids else UNMANAGED_STATUS
                status = self._device_status.get(device.id, default)
                item = QListWidgetItem(self._device_item_text(device, status))
                item.setIcon(dot_icon(status_color(status)))
                item.setData(Qt.ItemDataRole.UserRole, device.id)
                self.device_list.addItem(item)
            self.graph_area.load_topology(session)
        self.event_log.reload_devices()
        self.set_device_count(self.device_list.count())
        if self._master_password is not None:
            self._start_polling()

    @staticmethod
    def _managed_device_ids(session) -> set[int]:
        return {device_id for (device_id,) in session.query(Credential.device_id).all()}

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
        """Ask for the master password once per session and verify it against the stored
        credentials before caching it. A wrong password is never cached: it would make
        every poll fail and encrypt newly saved credentials with a different key."""
        if self._master_password is not None:
            return self._master_password
        prompt = "Unesite master lozinku za pristup kredencijalima uređaja:"
        while True:
            password = self._ask_master_password(prompt)
            if not password:
                return None
            with self._session_factory() as session:
                valid = verify_master_password(session, password)
            if valid:
                self._master_password = password
                return password
            prompt = "Pogrešna master lozinka. Pokušajte ponovo:"

    def _ask_master_password(self, prompt: str) -> Optional[str]:
        dialog = QInputDialog(self)
        dialog.setWindowTitle("Master lozinka")
        dialog.setLabelText(prompt)
        dialog.setTextEchoMode(QLineEdit.EchoMode.Password)
        dialog.setOkButtonText("Potvrdi")
        dialog.setCancelButtonText("Odustani")
        if dialog.exec() != QInputDialog.DialogCode.Accepted:
            return None
        return dialog.textValue()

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
        # SQLite može ponovo dodijeliti isti id novom uređaju: ne smije naslijediti status.
        self._device_status.pop(device_id, None)
        self.refresh_device_list()

    # -- device detail + polling (FE04) ----------------------------------

    def _on_device_selected(self) -> None:
        device_id = self._selected_device_id()
        self._selected_device_id_for_detail = device_id
        if device_id is None:
            self.detail_panel.clear()
            return

        # Korisnik je izabrao uređaj (u listi ili na grafu): prikaži njegove detalje.
        self.log_tabs.setCurrentWidget(self.detail_panel)

        if self._ensure_master_password() is not None:
            self._ensure_polling_running()

        status = self._device_status.get(device_id, UNKNOWN_STATUS)
        with self._session_factory() as session:
            self.detail_panel.load_device(session, device_id, status=status)

    def _ensure_polling_running(self) -> None:
        if self._polling_service is None:
            self._start_polling()

    def _start_polling(self) -> None:
        # Samo uređaji s kredencijalima: otkriveni (neupravljani) uređaji bi na svakom
        # pollu završili kao "nedostupan" i zatrpali log.
        with self._session_factory() as session:
            managed_ids = self._managed_device_ids(session)
            device_ids = [device.id for device in list_devices(session) if device.id in managed_ids]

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

        if self._failover_manager is None:
            self._failover_manager = FailoverManager(
                self._session_factory,
                apply_failover=self._apply_failover,
                apply_failback=self._apply_failback,
                parent=self,
            )
            self._failover_manager.state_changed.connect(self._on_failover_state_changed)
        else:
            self._failover_manager.reload_pairs()
        # interface_polled (svaki poll), ne interface_state_changed (samo promjena):
        # state machine broji uzastopne provjere za fail/recover prag.
        self._polling_service.interface_polled.connect(
            self._failover_manager.handle_interface_state_changed
        )

        self._polling_service.start()
        self.set_polling_status(True)

    def _on_polling_activity(self, device_id: int, *_rest) -> None:
        if self._device_status.get(device_id) == UNREACHABLE_STATUS:
            # Signali interfejsa stižu prije device_reachable: prelaz u "dostupan" (i poruka
            # "ponovo dostupan") mora se obraditi ovdje, inače se poruka nikad ne ispiše.
            self._on_device_reachable(device_id)
            return
        self._mark_device_status(device_id, REACHABLE_STATUS)

    def _on_device_reachable(self, device_id: int) -> None:
        if self._device_status.get(device_id) == UNREACHABLE_STATUS:
            self.log_panel.appendPlainText(f"Uređaj {self._device_label(device_id)} ponovo dostupan")
        self._mark_device_status(device_id, REACHABLE_STATUS)

    def _on_device_unreachable(self, device_id: int, message: str) -> None:
        with self._session_factory() as session:
            if session.get(Device, device_id) is None:
                return  # upravo obrisan uređaj, poll je bio u toku
        # Poruka samo pri prelazu u "nedostupan", ne na svakom pollu (svakih 5 s).
        if self._device_status.get(device_id) != UNREACHABLE_STATUS:
            self.log_panel.appendPlainText(
                f"Uređaj {self._device_label(device_id)} nedostupan: {message}"
            )
        self._mark_device_status(device_id, UNREACHABLE_STATUS)

    def _device_label(self, device_id: int) -> str:
        with self._session_factory() as session:
            device = session.get(Device, device_id)
            if device is None:
                return str(device_id)
            return device.hostname or device.host

    def _mark_device_status(self, device_id: int, status: str) -> None:
        with self._session_factory() as session:
            device = session.get(Device, device_id)
            if device is None:
                # Signal iz pollinga za upravo obrisan uređaj (poll je bio u toku).
                return
            self._device_status[device_id] = status
            item = self._item_for_device(device_id)
            if item is not None:
                item.setText(self._device_item_text(device, status))
                item.setIcon(dot_icon(status_color(status)))
            self.graph_area.update_live_state(session)
            if device_id == self._selected_device_id_for_detail:
                self.detail_panel.load_device(session, device_id, status=status)

    # -- failover pairs (FE07) / status + manual failback (FE08) --------

    def _on_open_failover_pairs(self) -> None:
        dialog = FailoverPairsScreen(
            self._session_factory,
            self._on_request_manual_failback,
            on_pairs_changed=self._on_failover_pairs_changed,
            parent=self,
        )
        dialog.exec()

    def _on_failover_pairs_changed(self) -> None:
        if self._failover_manager is not None:
            self._failover_manager.reload_pairs()

    def _on_check_failback_timers(self) -> None:
        if self._failover_manager is not None:
            self._failover_manager.check_failback_timers()

    def _on_failover_state_changed(self, pair_id: int, old_state: str, new_state: str) -> None:
        self.log_panel.appendPlainText(f"Failover par {pair_id}: {old_state} -> {new_state}")

    def _on_request_manual_failback(self, pair_id: int) -> bool:
        if self._ensure_master_password() is None:
            return False
        self._ensure_polling_running()
        if self._failover_manager is None:
            return False
        return self._failover_manager.request_manual_failback(pair_id)

    def _apply_failover(self, pair: FailoverPair) -> bool:
        return self._switch_failover_pair(pair, to_secondary=True)

    def _apply_failback(self, pair: FailoverPair) -> bool:
        return self._switch_failover_pair(pair, to_secondary=False)

    def _switch_failover_pair(self, pair: FailoverPair, to_secondary: bool) -> bool:
        """Switch the floating static route for `pair` onto its secondary interface
        (apply_failover, BE15) or back onto its primary (apply_failback, BE16) via
        NetconfDriver. Raises DriverError/DriverNotSupportedError on failure - the
        FailoverStateMachine/FailoverManager caller already catches and logs those."""
        if self._master_password is None:
            raise DriverNotSupportedError(
                "Master lozinka nije postavljena, failover/failback nije moguć"
            )
        with self._session_factory() as session:
            device = session.get(Device, pair.device_id)
            if device is None:
                raise DriverError(f"Uređaj {pair.device_id} ne postoji")
            if device.protocol != "NETCONF":
                raise DriverNotSupportedError(
                    f"Failover/failback je podržan samo za NETCONF uređaje "
                    f"(uređaj {device.hostname or device.host} koristi {device.protocol})"
                )
            db_pair = session.get(FailoverPair, pair.id)
            if db_pair is None or not db_pair.destination_network or not db_pair.next_hop:
                raise DriverNotSupportedError(
                    "Par nema konfigurisanu odredišnu mrežu/next-hop za floating rutu."
                )
            creds = get_device_credentials(session, device.id, self._master_password)
            if creds is None:
                raise DriverError(
                    f"Uređaj {device.hostname or device.host} nema sačuvane kredencijale."
                )
            username, password = creds
            target_interface = (
                db_pair.secondary_interface.name if to_secondary else db_pair.primary_interface.name
            )
            host = device.host
            port = device.netconf_port
            destination_network = db_pair.destination_network
            next_hop = db_pair.next_hop

        with NetconfDriver(
            host=host,
            username=username,
            password=password,
            port=port,
            destination_network=destination_network,
            next_hop=next_hop,
        ) as driver:
            if to_secondary:
                return driver.apply_failover(target_interface)
            return driver.apply_failback(target_interface)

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
