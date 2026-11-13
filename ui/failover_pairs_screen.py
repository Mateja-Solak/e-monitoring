from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from db.failover_pairs import delete_failover_pair, list_failover_pairs
from db.models import FailbackMode, FailoverPair, FailoverState
from ui.failover_pair_dialog import FailoverPairDialog

COLUMNS = [
    "Uređaj",
    "Primarni interfejs",
    "Sekundarni interfejs",
    "Failback režim",
    "Hold-down (s)",
    "Stanje",
]

MODE_LABELS = {FailbackMode.AUTO: "Automatski", FailbackMode.MANUAL: "Ručni"}
STATE_LABELS = {
    FailoverState.NORMAL: "Normalno",
    FailoverState.PRIMARY_DOWN: "Primarni pao",
    FailoverState.FAILED_OVER: "Prebačeno na sekundarni",
    FailoverState.RECOVERING: "Oporavak",
}


class FailoverPairsScreen(QDialog):
    """Screen for defining failover pairs (FE07): pregled, izmjena i brisanje parova.

    Each row is read by BE14's FailoverManager.reload_pairs() - this screen only ever
    touches the DB, there is no direct wiring to the state machine here.
    """

    def __init__(self, session_factory, parent=None):
        super().__init__(parent)
        self._session_factory = session_factory
        self.setWindowTitle("Failover parovi")
        self.resize(800, 400)
        self._build_ui()
        self.refresh()

    def _build_ui(self) -> None:
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)

        self.add_button = QPushButton("Dodaj")
        self.add_button.clicked.connect(self._on_add)
        self.edit_button = QPushButton("Izmijeni")
        self.edit_button.clicked.connect(self._on_edit)
        self.delete_button = QPushButton("Obriši")
        self.delete_button.clicked.connect(self._on_delete)

        buttons = QHBoxLayout()
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.edit_button)
        buttons.addWidget(self.delete_button)

        close_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close_box.rejected.connect(self.accept)

        layout = QVBoxLayout(self)
        layout.addWidget(self.table)
        layout.addLayout(buttons)
        layout.addWidget(close_box)

    def refresh(self) -> None:
        with self._session_factory() as session:
            pairs = list_failover_pairs(session)
            self.table.setRowCount(len(pairs))
            for row, pair in enumerate(pairs):
                device_name = pair.device.hostname or pair.device.host
                values = [
                    device_name,
                    pair.primary_interface.name,
                    pair.secondary_interface.name,
                    MODE_LABELS[pair.failback_mode],
                    str(pair.hold_down_s),
                    STATE_LABELS[pair.state],
                ]
                for col, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if col == 0:
                        item.setData(Qt.ItemDataRole.UserRole, pair.id)
                    self.table.setItem(row, col, item)

    def _selected_pair_id(self) -> Optional[int]:
        row = self.table.currentRow()
        if row < 0:
            return None
        return self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)

    def _on_add(self) -> None:
        with self._session_factory() as session:
            dialog = FailoverPairDialog(session, parent=self)
            if dialog.exec() == FailoverPairDialog.DialogCode.Accepted:
                self.refresh()

    def _on_edit(self) -> None:
        pair_id = self._selected_pair_id()
        if pair_id is None:
            QMessageBox.information(self, "Izmijeni failover par", "Odaberite par iz liste.")
            return
        with self._session_factory() as session:
            pair = session.get(FailoverPair, pair_id)
            dialog = FailoverPairDialog(session, pair=pair, parent=self)
            if dialog.exec() == FailoverPairDialog.DialogCode.Accepted:
                self.refresh()

    def _on_delete(self) -> None:
        pair_id = self._selected_pair_id()
        if pair_id is None:
            QMessageBox.information(self, "Obriši failover par", "Odaberite par iz liste.")
            return
        confirm = QMessageBox.question(
            self, "Obriši failover par", "Da li ste sigurni da želite obrisati odabrani par?"
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        with self._session_factory() as session:
            delete_failover_pair(session, pair_id)
        self.refresh()
