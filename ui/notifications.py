from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.orm import Session

from db.events import latest_event_id
from db.models import EventLevel, EventType
from ui.event_log_view import EventRow, load_event_rows

POLL_INTERVAL_MS = 2000
BANNER_TIMEOUT_MS = 15000
MAX_BODY_LINES = 4

# Tipovi događaja za koje postoji obavijest (FE10) i njihovi naslovi.
NOTIFY_TITLES = {
    EventType.LINK_DOWN: "Pad primarnog linka",
    EventType.FAILOVER: "Failover na sekundarni link",
    EventType.LINK_UP: "Primarni link oporavljen",
    EventType.FAILBACK: "Failback na primarni link",
    # Upisuje ga samo failover/failback kod kada prebacivanje ne uspije (BE14/BE16).
    EventType.CONNECTION_ERROR: "Prebacivanje nije uspjelo",
}

LEVEL_RANK = {EventLevel.INFO: 0, EventLevel.WARNING: 1, EventLevel.ERROR: 2}

# (pozadina, tekst, okvir) trake u aplikaciji
BANNER_COLORS = {
    EventLevel.INFO: ("#1f3329", "#8fe0b4", "#2f6b4c"),
    EventLevel.WARNING: ("#3a3222", "#f3cd7c", "#7a6230"),
    EventLevel.ERROR: ("#40262a", "#ffa29d", "#8a3a3a"),
}

SETTINGS_ORG = "E-Monitoring"
SETTINGS_APP = "E-Monitoring"


# -- settings ---------------------------------------------------------------


@dataclass
class NotificationSettings:
    enabled: bool = True
    in_app: bool = True
    system: bool = True
    types: set[EventType] = field(default_factory=lambda: set(NOTIFY_TITLES))

    def wants(self, event_type: EventType) -> bool:
        return self.enabled and (self.in_app or self.system) and event_type in self.types


def default_qsettings() -> QSettings:
    return QSettings(SETTINGS_ORG, SETTINGS_APP)


def _as_bool(value, default: bool) -> bool:
    # QSettings na Windowsu (registry) i u INI fajlu vraća "true"/"false" kao string.
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).lower() in ("true", "1")


def load_notification_settings(qsettings: QSettings) -> NotificationSettings:
    defaults = NotificationSettings()
    qsettings.beginGroup("notifications")
    try:
        types = set()
        for event_type in NOTIFY_TITLES:
            if _as_bool(qsettings.value(f"type_{event_type.value}"), True):
                types.add(event_type)
        return NotificationSettings(
            enabled=_as_bool(qsettings.value("enabled"), defaults.enabled),
            in_app=_as_bool(qsettings.value("in_app"), defaults.in_app),
            system=_as_bool(qsettings.value("system"), defaults.system),
            types=types,
        )
    finally:
        qsettings.endGroup()


def save_notification_settings(qsettings: QSettings, settings: NotificationSettings) -> None:
    qsettings.beginGroup("notifications")
    qsettings.setValue("enabled", settings.enabled)
    qsettings.setValue("in_app", settings.in_app)
    qsettings.setValue("system", settings.system)
    for event_type in NOTIFY_TITLES:
        qsettings.setValue(f"type_{event_type.value}", event_type in settings.types)
    qsettings.endGroup()
    qsettings.sync()


# -- notification content -----------------------------------------------------


@dataclass(frozen=True)
class Notification:
    title: str
    body: str
    level: EventLevel


def _event_line(row: EventRow) -> str:
    where = row.device if row.interface == "—" else f"{row.device} · {row.interface}"
    return f"{row.ts:%H:%M:%S} {where}: {NOTIFY_TITLES[row.type].lower()} ({row.message})"


def _novih_dogadjaja(n: int) -> str:
    """2, 3, 4, 22... -> "nova događaja"; 5-20, 25... -> "novih događaja"."""
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "nova događaja"
    return "novih događaja"


def build_notification(rows: list[EventRow]) -> Optional[Notification]:
    """One notification for events picked up in a single tick (rows oldest first).

    Title is the newest event's title (or a count when there are several); body lists up
    to MAX_BODY_LINES events, newest first. Level is the most severe among the rows.
    """
    if not rows:
        return None
    newest = rows[-1]
    if len(rows) == 1:
        where = newest.device if newest.interface == "—" else f"{newest.device} · {newest.interface}"
        title = f"{NOTIFY_TITLES[newest.type]}: {where}"
        body = newest.message
    else:
        title = f"{len(rows)} {_novih_dogadjaja(len(rows))} na linkovima"
        lines = [_event_line(r) for r in reversed(rows)]
        if len(lines) > MAX_BODY_LINES:
            lines = lines[:MAX_BODY_LINES] + [f"... i još {len(rows) - MAX_BODY_LINES}"]
        body = "\n".join(lines)
    level = max((r.level for r in rows), key=lambda lvl: LEVEL_RANK.get(lvl, 0))
    return Notification(title=title, body=body, level=level)


# -- notification center ------------------------------------------------------


class NotificationCenter(QObject):
    """Watches the events table (BE17) and emits `notify` for new link/failover events.

    Starts from the newest event already in the DB, so only events written after the
    application started produce a notification. Every POLL_INTERVAL_MS it reads events
    with a higher id, keeps the types enabled in NotificationSettings and emits one
    Notification per tick. MainWindow routes it to the in-app banner and/or the system
    tray according to the same settings.
    """

    notify = Signal(object)  # Notification

    def __init__(
        self,
        session_factory: Callable[[], Session],
        settings: NotificationSettings,
        parent: Optional[QObject] = None,
        auto_poll: bool = True,
    ):
        super().__init__(parent)
        self._session_factory = session_factory
        self.settings = settings
        with self._session_factory() as session:
            self._last_seen_id = latest_event_id(session) or 0

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self.check_new_events)
        if auto_poll:
            self._timer.start()

    def check_new_events(self) -> Optional[Notification]:
        with self._session_factory() as session:
            latest = latest_event_id(session) or 0
            if latest <= self._last_seen_id:
                return None
            rows = load_event_rows(session, after_id=self._last_seen_id, up_to_id=latest, limit=None)
        self._last_seen_id = latest

        wanted = [r for r in reversed(rows) if r.type in NOTIFY_TITLES and self.settings.wants(r.type)]
        notification = build_notification(wanted)
        if notification is not None:
            self.notify.emit(notification)
        return notification

    def stop(self) -> None:
        self._timer.stop()


# -- in-app banner ------------------------------------------------------------


class NotificationBanner(QFrame):
    """Upozorenje u aplikaciji: traka na vrhu prozora, nestaje nakon BANNER_TIMEOUT_MS."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("notificationBanner")
        self.title_label = QLabel()
        font = self.title_label.font()
        font.setBold(True)
        self.title_label.setFont(font)
        self.body_label = QLabel()
        self.body_label.setWordWrap(True)
        self.body_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        self.close_button = QToolButton()
        self.close_button.setText("✕")
        self.close_button.setAutoRaise(True)
        self.close_button.setToolTip("Zatvori")
        self.close_button.clicked.connect(self.hide)

        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(self.title_label)
        text.addWidget(self.body_label)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 6, 6)
        layout.addLayout(text, 1)
        layout.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(BANNER_TIMEOUT_MS)
        self._hide_timer.timeout.connect(self.hide)
        self.hide()

    def show_notification(self, notification: Notification) -> None:
        bg, fg, border = BANNER_COLORS.get(notification.level, BANNER_COLORS[EventLevel.INFO])
        self.setStyleSheet(
            f"#notificationBanner {{ background: {bg}; border: 1px solid {border}; border-left: 4px solid {fg};"
            f" border-radius: 8px; }}"
            f"#notificationBanner QLabel {{ color: {fg}; background: transparent; }}"
            f"#notificationBanner QToolButton {{ color: {fg}; background: transparent; border: none; }}"
        )
        self.title_label.setText(notification.title)
        self.body_label.setText(notification.body)
        self.show()
        self._hide_timer.start()


# -- settings dialog ----------------------------------------------------------


class NotificationSettingsDialog(QDialog):
    """Postavke obavijesti (FE10): uključi/isključi, tipovi događaja i način prikaza."""

    def __init__(
        self,
        settings: NotificationSettings,
        system_available: bool = True,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Postavke obavijesti")

        self.enabled_check = QCheckBox("Prikazuj obavijesti o linkovima i failoveru")
        self.enabled_check.setChecked(settings.enabled)
        self.enabled_check.toggled.connect(self._update_enabled)

        self.type_checks: dict[EventType, QCheckBox] = {}
        types_box = QGroupBox("Obavijesti za")
        types_layout = QVBoxLayout(types_box)
        for event_type, title in NOTIFY_TITLES.items():
            check = QCheckBox(title)
            check.setChecked(event_type in settings.types)
            self.type_checks[event_type] = check
            types_layout.addWidget(check)

        self.in_app_check = QCheckBox("Upozorenje u aplikaciji")
        self.in_app_check.setChecked(settings.in_app)
        self.system_check = QCheckBox("Sistemska notifikacija")
        self.system_check.setChecked(settings.system and system_available)
        if not system_available:
            self.system_check.setEnabled(False)
            self.system_check.setToolTip("Sistemske notifikacije nisu dostupne na ovom sistemu")
        self._system_available = system_available
        self._initial_system = settings.system
        how_box = QGroupBox("Način prikaza")
        how_layout = QVBoxLayout(how_box)
        how_layout.addWidget(self.in_app_check)
        how_layout.addWidget(self.system_check)

        self._sub_boxes = (types_box, how_box)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(self.enabled_check)
        layout.addWidget(types_box)
        layout.addWidget(how_box)
        layout.addWidget(buttons)
        self._update_enabled()

    def _update_enabled(self) -> None:
        for box in self._sub_boxes:
            box.setEnabled(self.enabled_check.isChecked())
        if not self._system_available:
            self.system_check.setEnabled(False)

    def result_settings(self) -> NotificationSettings:
        return NotificationSettings(
            enabled=self.enabled_check.isChecked(),
            in_app=self.in_app_check.isChecked(),
            # Ako sistemske notifikacije nisu dostupne, zadrži raniji izbor korisnika.
            system=self.system_check.isChecked() if self._system_available else self._initial_system,
            types={t for t, check in self.type_checks.items() if check.isChecked()},
        )
