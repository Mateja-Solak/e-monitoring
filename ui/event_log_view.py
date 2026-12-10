from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Iterable, Optional

from PySide6.QtCore import QDateTime, Qt, QTimer
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateTimeEdit,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.orm import Session

from db.devices import list_devices
from db.events import latest_event_id, list_events
from db.models import Device, EventLevel, EventType
from db.models import Interface as InterfaceRow

COLUMNS = ["Vrijeme", "Uređaj", "Interfejs", "Tip", "Poruka"]

REFRESH_INTERVAL_MS = 2000
MAX_ROWS = 1000
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

TYPE_LABELS = {
    EventType.LINK_DOWN: "Link pao",
    EventType.LINK_UP: "Link podignut",
    EventType.FAILOVER: "Failover",
    EventType.FAILBACK: "Failback",
    EventType.CONNECTION_ERROR: "Greška konekcije",
    EventType.DEVICE_DISCOVERED: "Otkriven uređaj",
}

LEVEL_LABELS = {
    EventLevel.INFO: "info",
    EventLevel.WARNING: "upozorenje",
    EventLevel.ERROR: "greška",
}

# (pozadina, tekst) po nivou; INFO ostaje u boji teme.
LEVEL_COLORS = {
    EventLevel.WARNING: ("#3a3222", "#f0c36a"),
    EventLevel.ERROR: ("#40262a", "#ff8f8a"),
}

PERIOD_ALL = "all"
PERIOD_LAST_HOUR = "last_hour"
PERIOD_TODAY = "today"
PERIOD_LAST_7_DAYS = "last_7_days"
PERIOD_CUSTOM = "custom"
PERIODS = [
    (PERIOD_ALL, "Sve"),
    (PERIOD_LAST_HOUR, "Posljednji sat"),
    (PERIOD_TODAY, "Danas"),
    (PERIOD_LAST_7_DAYS, "Posljednjih 7 dana"),
    (PERIOD_CUSTOM, "Prilagođeno..."),
]


@dataclass(frozen=True)
class EventRow:
    """One event as shown in the table / written to CSV (already resolved to names)."""

    ts: datetime  # lokalno vrijeme
    device: str
    interface: str
    type: EventType
    level: EventLevel
    message: str

    def as_csv(self) -> list[str]:
        return [
            self.ts.strftime(TIME_FORMAT),
            self.device,
            self.interface,
            self.type.value,
            self.level.value,
            self.message,
        ]


CSV_HEADER = ["vrijeme", "uredjaj", "interfejs", "tip", "nivo", "poruka"]


def to_local(ts: datetime) -> datetime:
    """events.ts je UTC; SQLite ga vraća bez tzinfo, pa se naivno vrijeme tretira kao UTC."""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone()


def period_bounds(
    period: str,
    now: Optional[datetime] = None,
    custom_from: Optional[datetime] = None,
    custom_to: Optional[datetime] = None,
) -> tuple[Optional[datetime], Optional[datetime]]:
    """(since, until) u UTC za izabrani period; None znači bez ograničenja."""
    now = (now or datetime.now(timezone.utc)).astimezone()
    if period == PERIOD_LAST_HOUR:
        return (now - timedelta(hours=1)).astimezone(timezone.utc), None
    if period == PERIOD_TODAY:
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        return midnight.astimezone(timezone.utc), None
    if period == PERIOD_LAST_7_DAYS:
        return (now - timedelta(days=7)).astimezone(timezone.utc), None
    if period == PERIOD_CUSTOM:
        since = custom_from.astimezone(timezone.utc) if custom_from else None
        until = custom_to.astimezone(timezone.utc) if custom_to else None
        return since, until
    return None, None


def load_event_rows(
    session: Session,
    device_id: Optional[int] = None,
    event_type: Optional[EventType] = None,
    since: Optional[datetime] = None,
    until: Optional[datetime] = None,
    limit: int = MAX_ROWS,
    after_id: Optional[int] = None,
    up_to_id: Optional[int] = None,
) -> list[EventRow]:
    """Events newest first, with device/interface ids resolved to readable names."""
    events = list_events(
        session,
        device_id=device_id,
        type=event_type,
        since=since,
        until=until,
        limit=limit,
        after_id=after_id,
        up_to_id=up_to_id,
    )
    device_names: dict[int, str] = {}
    interface_names: dict[int, str] = {}
    rows: list[EventRow] = []
    for event in events:
        device = "—"
        if event.device_id is not None:
            if event.device_id not in device_names:
                dev = session.get(Device, event.device_id)
                device_names[event.device_id] = (dev.hostname or dev.host) if dev else f"#{event.device_id}"
            device = device_names[event.device_id]
        interface = "—"
        if event.interface_id is not None:
            if event.interface_id not in interface_names:
                iface = session.get(InterfaceRow, event.interface_id)
                interface_names[event.interface_id] = iface.name if iface else f"#{event.interface_id}"
            interface = interface_names[event.interface_id]
        rows.append(
            EventRow(
                ts=to_local(event.ts),
                device=device,
                interface=interface,
                type=event.type,
                level=event.level,
                message=event.message,
            )
        )
    return rows


def export_events_csv(path: str, rows: Iterable[EventRow]) -> int:
    """Write rows to CSV (UTF-8 s BOM-om, da Excel ispravno prikaže č/ć/š/ž). Returns row count."""
    count = 0
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(CSV_HEADER)
        for row in rows:
            writer.writerow(row.as_csv())
            count += 1
    return count


class EventLogWidget(QWidget):
    """Event log table (FE09): svi događaji iz events tabele (BE17).

    - Kolone: vrijeme, uređaj, interfejs, tip, poruka; boja reda po nivou.
    - Filteri po uređaju, tipu događaja i periodu (predefinisani ili prilagođeni od-do).
    - Export trenutno prikazanih (filtriranih) događaja u CSV.
    - Novi događaji se pojavljuju sami: svakih REFRESH_INTERVAL_MS provjerava se najveći
      events.id i tabela se ponovo učitava samo kada se on promijeni (ili filteri).

    Prikazuje se najviše MAX_ROWS najnovijih događaja koji odgovaraju filterima.
    """

    def __init__(
        self,
        session_factory: Callable[[], Session],
        parent: Optional[QWidget] = None,
        auto_refresh: bool = True,
    ):
        super().__init__(parent)
        self._session_factory = session_factory
        self._rows: list[EventRow] = []
        self._last_seen_id: Optional[int] = None
        self._build_ui()
        self.reload_devices()
        self.reload()

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(REFRESH_INTERVAL_MS)
        self._refresh_timer.timeout.connect(self.refresh_if_new)
        if auto_refresh:
            self._refresh_timer.start()

    # -- UI ---------------------------------------------------------------

    def _build_ui(self) -> None:
        self.device_filter = QComboBox()
        self.device_filter.currentIndexChanged.connect(self.reload)

        self.type_filter = QComboBox()
        self.type_filter.addItem("Svi tipovi", None)
        for event_type, label in TYPE_LABELS.items():
            self.type_filter.addItem(label, event_type)
        self.type_filter.currentIndexChanged.connect(self.reload)

        self.period_filter = QComboBox()
        for key, label in PERIODS:
            self.period_filter.addItem(label, key)
        self.period_filter.currentIndexChanged.connect(self._on_period_changed)

        now = QDateTime.currentDateTime()
        self.from_edit = QDateTimeEdit(now.addDays(-1))
        self.to_edit = QDateTimeEdit(now)
        for edit in (self.from_edit, self.to_edit):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("dd.MM.yyyy HH:mm")
            edit.dateTimeChanged.connect(self.reload)
        self.from_label = QLabel("od")
        self.to_label = QLabel("do")

        self.export_button = QPushButton("Export CSV...")
        self.export_button.clicked.connect(self._on_export)

        filters = QHBoxLayout()
        filters.addWidget(QLabel("Uređaj:"))
        filters.addWidget(self.device_filter)
        filters.addWidget(QLabel("Tip:"))
        filters.addWidget(self.type_filter)
        filters.addWidget(QLabel("Period:"))
        filters.addWidget(self.period_filter)
        filters.addWidget(self.from_label)
        filters.addWidget(self.from_edit)
        filters.addWidget(self.to_label)
        filters.addWidget(self.to_edit)
        filters.addStretch(1)
        filters.addWidget(self.export_button)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        for col in range(len(COLUMNS) - 1):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(len(COLUMNS) - 1, QHeaderView.ResizeMode.Stretch)

        self.count_label = QLabel()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(filters)
        layout.addWidget(self.table)
        layout.addWidget(self.count_label)

        self._set_custom_period_visible(False)

    def _set_custom_period_visible(self, visible: bool) -> None:
        for widget in (self.from_label, self.from_edit, self.to_label, self.to_edit):
            widget.setVisible(visible)

    def _on_period_changed(self) -> None:
        self._set_custom_period_visible(self.period_filter.currentData() == PERIOD_CUSTOM)
        self.reload()

    # -- data ---------------------------------------------------------------

    def reload_devices(self) -> None:
        """Refill the device filter (call after a device is added/renamed/deleted)."""
        current = self.device_filter.currentData()
        self.device_filter.blockSignals(True)
        self.device_filter.clear()
        self.device_filter.addItem("Svi uređaji", None)
        with self._session_factory() as session:
            for device in list_devices(session):
                self.device_filter.addItem(device.hostname or device.host, device.id)
        index = self.device_filter.findData(current) if current is not None else 0
        self.device_filter.setCurrentIndex(max(index, 0))
        self.device_filter.blockSignals(False)
        if current is not None and index < 0:
            self.reload()  # filtrirani uređaj je obrisan

    def current_filters(self) -> dict:
        custom_from = self.from_edit.dateTime().toPython().astimezone()
        custom_to = self.to_edit.dateTime().toPython().astimezone()
        since, until = period_bounds(
            self.period_filter.currentData(), custom_from=custom_from, custom_to=custom_to
        )
        return {
            "device_id": self.device_filter.currentData(),
            "event_type": self.type_filter.currentData(),
            "since": since,
            "until": until,
        }

    def reload(self) -> None:
        if not hasattr(self, "table"):
            return
        with self._session_factory() as session:
            self._last_seen_id = latest_event_id(session)
            self._rows = load_event_rows(session, **self.current_filters())
        self._fill_table()

    def refresh_if_new(self) -> None:
        """Reload only when a new event was written since the last load."""
        with self._session_factory() as session:
            latest = latest_event_id(session)
        if latest != self._last_seen_id:
            self.reload()

    def rows(self) -> list[EventRow]:
        return list(self._rows)

    def _fill_table(self) -> None:
        self.table.setRowCount(len(self._rows))
        for r, row in enumerate(self._rows):
            values = [
                row.ts.strftime(TIME_FORMAT),
                row.device,
                row.interface,
                TYPE_LABELS.get(row.type, row.type.value),
                row.message,
            ]
            colors = LEVEL_COLORS.get(row.level)
            for c, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(f"Nivo: {LEVEL_LABELS.get(row.level, row.level.value)}")
                if colors is not None:
                    item.setBackground(QBrush(QColor(colors[0])))
                    item.setForeground(QBrush(QColor(colors[1])))
                self.table.setItem(r, c, item)
        suffix = f" (prikazano najnovijih {MAX_ROWS})" if len(self._rows) >= MAX_ROWS else ""
        self.count_label.setText(f"Događaja: {len(self._rows)}{suffix}")
        self.export_button.setEnabled(bool(self._rows))

    # -- export -------------------------------------------------------------

    def _on_export(self) -> None:
        default_name = f"dogadjaji_{datetime.now():%Y%m%d_%H%M%S}.csv"
        path, _ = QFileDialog.getSaveFileName(self, "Export događaja", default_name, "CSV (*.csv)")
        if not path:
            return
        try:
            count = export_events_csv(path, self._rows)
        except OSError as exc:
            QMessageBox.warning(self, "Export događaja", f"Fajl nije sačuvan: {exc}")
            return
        QMessageBox.information(self, "Export događaja", f"Sačuvano {count} događaja u {path}")
