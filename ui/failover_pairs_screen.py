from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt, QTimer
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
from ui.event_log_view import to_local
from ui.failover_pair_dialog import FailoverPairDialog

COLUMNS = [
    "Uređaj",
    "Primarni interfejs",
    "Sekundarni interfejs",
    "Failback režim",
    "Hold-down (s)",
    "Stanje",
    "Vrijeme posljednje promjene",
]

STATUS_REFRESH_INTERVAL_MS = 3000

MODE_LABELS = {FailbackMode.AUTO: "Automatski", FailbackMode.MANUAL: "Ručni"}
STATE_LABELS = {
    FailoverState.NORMAL: "Normalno",
    FailoverState.PRIMARY_DOWN: "Primarni pao",
    FailoverState.FAILED_OVER: "Prebačeno na sekundarni",
    FailoverState.RECOVERING: "Oporavak (primarni ponovo up)",
}


class FailoverPairsScreen(QDialog):
    """Screen for defining failover pairs (FE07) and showing their live status with a
    manual failback button (FE08): pregled, izmjena, brisanje parova i ručni "Vrati na
    primarni".

    "Vrati na primarni" is only enabled while a pair is RECOVERING - i.e. BE16 has
    already confirmed the primary is back up and is just waiting on the hold-down timer
    (AUTO) or a human decision (MANUAL). Clicking it calls request_manual_failback
    (provided by the caller, wired to a live FailoverManager so the switch actually
    happens on the device) rather than touching the DB directly.

    Status is polled every STATUS_REFRESH_INTERVAL_MS while the screen is open, so a
    pair that flips to RECOVERING while a user is looking at this screen enables the
    button without them having to close and reopen it.
    """

    def __init__(
        self,
        session_factory,
        request_manual_failback: Callable[[int], bool],
        on_pairs_changed: Optional[Callable[[], None]] = None,
        parent=None,
    ):
        super().__init__(parent)
        self._session_factory = session_factory
        self._request_manual_failback = request_manual_failback
        self._on_pairs_changed = on_pairs_changed
        self._row_states: list[FailoverState] = []
        self.setWindowTitle("Failover parovi")
        self.resize(1100, 420)
        self._build_ui()
        self.refresh()

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(STATUS_REFRESH_INTERVAL_MS)
        self._refresh_timer.timeout.connect(self.refresh)
        self._refresh_timer.start()

    def closeEvent(self, event) -> None:
        self._refresh_timer.stop()
        super().closeEvent(event)

    def _build_ui(self) -> None:
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COLUMNS.index("Stanje"), QHeaderView.ResizeMode.Stretch)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.itemSelectionChanged.connect(self._update_button_states)

        self.add_button = QPushButton("Dodaj")
        self.add_button.setProperty("accent", True)
        self.add_button.clicked.connect(self._on_add)
        self.edit_button = QPushButton("Izmijeni")
        self.edit_button.clicked.connect(self._on_edit)
        self.delete_button = QPushButton("Obriši")
        self.delete_button.setProperty("danger", True)
        self.delete_button.clicked.connect(self._on_delete)
        self.failback_button = QPushButton("Vrati na primarni")
        self.failback_button.clicked.connect(self._on_manual_failback)

        buttons = QHBoxLayout()
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.edit_button)
        buttons.addWidget(self.delete_button)
        buttons.addWidget(self.failback_button)

        close_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close_box.rejected.connect(self.accept)

        layout = QVBoxLayout(self)
        layout.addWidget(self.table)
        layout.addLayout(buttons)
        layout.addWidget(close_box)

        self._update_button_states()

    def refresh(self) -> None:
        with self._session_factory() as session:
            pairs = list_failover_pairs(session)
            self.table.setRowCount(len(pairs))
            self._row_states = [pair.state for pair in pairs]
            for row, pair in enumerate(pairs):
                device_name = pair.device.hostname or pair.device.host
                changed_at = (
                    to_local(pair.state_changed_at).strftime("%d.%m.%Y %H:%M:%S")
                    if pair.state_changed_at
                    else "-"
                )
                values = [
                    device_name,
                    pair.primary_interface.name,
                    pair.secondary_interface.name,
                    MODE_LABELS[pair.failback_mode],
                    str(pair.hold_down_s),
                    STATE_LABELS[pair.state],
                    changed_at,
                ]
                for col, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    if col == 0:
                        item.setData(Qt.ItemDataRole.UserRole, pair.id)
                    self.table.setItem(row, col, item)
        self._update_button_states()

    def _selected_pair_id(self) -> Optional[int]:
        row = self.table.currentRow()
        if row < 0:
            return None
        return self.table.item(row, 0).data(Qt.ItemDataRole.UserRole)

    def _selected_row_state(self) -> Optional[FailoverState]:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._row_states):
            return None
        return self._row_states[row]

    def _update_button_states(self) -> None:
        has_selection = self.table.currentRow() >= 0
        self.edit_button.setEnabled(has_selection)
        self.delete_button.setEnabled(has_selection)
        self.failback_button.setEnabled(
            has_selection and self._selected_row_state() == FailoverState.RECOVERING
        )

    def _notify_pairs_changed(self) -> None:
        if self._on_pairs_changed is not None:
            self._on_pairs_changed()

    def _on_add(self) -> None:
        with self._session_factory() as session:
            dialog = FailoverPairDialog(session, parent=self)
            if dialog.exec() == FailoverPairDialog.DialogCode.Accepted:
                self.refresh()
                self._notify_pairs_changed()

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
                self._notify_pairs_changed()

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
        self._notify_pairs_changed()

    def _on_manual_failback(self) -> None:
        pair_id = self._selected_pair_id()
        if pair_id is None or self._selected_row_state() != FailoverState.RECOVERING:
            return
        confirm = QMessageBox.question(
            self,
            "Vrati na primarni",
            "Da li ste sigurni da želite ručno vratiti saobraćaj na primarni interfejs?",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        if not self._request_manual_failback(pair_id):
            QMessageBox.warning(
                self,
                "Vrati na primarni",
                "Ručni failback nije uspio. Razlog je zabilježen u sistemskim događajima.",
            )
        self.refresh()
