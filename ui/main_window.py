from __future__ import annotations

from PySide6.QtWidgets import (
    QGroupBox,
    QLabel,
    QListWidget,
    QMainWindow,
    QPlainTextEdit,
    QSplitter,
    QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import Qt


class MainWindow(QMainWindow):
    """Skeleton of the main application window (FE01).

    Lays out the three panels (device list, graph area, log panel) and the menu/status
    bar that later screens/features plug into. Panels are intentionally empty placeholders
    here - populating them is the job of later tickets (device list, graphing, live log).
    """

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("E-Monitoring")
        self.resize(1100, 700)

        self._build_menu_bar()
        self._build_central_widget()
        self._build_status_bar()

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
        splitter.addWidget(self._panel("Uređaji", self.device_list))

        self.graph_area = QWidget()
        splitter.addWidget(self._panel("Graf", self.graph_area))

        self.log_panel = QPlainTextEdit()
        self.log_panel.setReadOnly(True)
        splitter.addWidget(self._panel("Log", self.log_panel))

        splitter.setSizes([250, 550, 300])
        self.setCentralWidget(splitter)

    @staticmethod
    def _panel(title: str, content: QWidget) -> QGroupBox:
        box = QGroupBox(title)
        layout = QVBoxLayout(box)
        layout.addWidget(content)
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
