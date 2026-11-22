from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from db.engine import make_engine, make_session_factory
from db.events import log_event
from db.models import Device, EventLevel, EventType, FailbackMode, FailoverPair
from db.models import Interface as InterfaceRow
from failover.state_machine import FailoverStateMachine
from ui.event_log_view import EventRow
from ui.main_window import MainWindow
from ui.notifications import (
    MAX_BODY_LINES,
    NOTIFY_TITLES,
    NotificationCenter,
    NotificationSettings,
    NotificationSettingsDialog,
    build_notification,
    load_notification_settings,
    save_notification_settings,
)


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    yield instance


@pytest.fixture
def session_factory(tmp_path: Path):
    return make_session_factory(make_engine(tmp_path / "emonitoring.db"))


@pytest.fixture
def qsettings(tmp_path: Path):
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


def _seed_r1(session_factory) -> dict[str, int]:
    with session_factory() as s:
        dev = Device(host="192.168.245.11", hostname="R1", protocol="NETCONF")
        prim, sec = InterfaceRow(name="GigabitEthernet2"), InterfaceRow(name="GigabitEthernet3")
        dev.interfaces.extend([prim, sec])
        s.add(dev)
        s.commit()
        pair = FailoverPair(
            device_id=dev.id, primary_interface_id=prim.id, secondary_interface_id=sec.id,
            failback_mode=FailbackMode.AUTO,
        )
        s.add(pair)
        s.commit()
        return {"device": dev.id, "gi2": prim.id, "pair": pair.id}


def _row(event_type: EventType, level=EventLevel.WARNING, message="poruka", interface="GigabitEthernet2"):
    return EventRow(
        ts=datetime(2026, 11, 14, 17, 52, 20).astimezone(),
        device="R1",
        interface=interface,
        type=event_type,
        level=level,
        message=message,
    )


# -- settings ----------------------------------------------------------------


def test_settings_default_everything_on(qsettings):
    s = load_notification_settings(qsettings)
    assert s.enabled and s.in_app and s.system
    assert s.types == set(NOTIFY_TITLES)


def test_settings_roundtrip(qsettings, tmp_path):
    save_notification_settings(
        qsettings,
        NotificationSettings(enabled=True, in_app=False, system=True, types={EventType.LINK_DOWN}),
    )
    reread = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    s = load_notification_settings(reread)
    assert (s.enabled, s.in_app, s.system) == (True, False, True)
    assert s.types == {EventType.LINK_DOWN}


def test_settings_wants():
    s = NotificationSettings(types={EventType.FAILOVER})
    assert s.wants(EventType.FAILOVER)
    assert not s.wants(EventType.LINK_DOWN)
    assert not NotificationSettings(enabled=False).wants(EventType.FAILOVER)
    assert not NotificationSettings(in_app=False, system=False).wants(EventType.FAILOVER)


# -- content -----------------------------------------------------------------


def test_build_notification_single_event():
    n = build_notification([_row(EventType.LINK_DOWN, message="primarni dole nakon 3 provjere")])
    assert n.title == "Pad primarnog linka: R1 · GigabitEthernet2"
    assert n.body == "primarni dole nakon 3 provjere"
    assert n.level == EventLevel.WARNING


def test_build_notification_without_interface():
    n = build_notification([_row(EventType.FAILBACK, level=EventLevel.INFO, interface="—")])
    assert n.title == "Failback na primarni link: R1"


def test_build_notification_groups_events_newest_first_and_takes_worst_level():
    rows = [
        _row(EventType.LINK_DOWN, message="prvi"),
        _row(EventType.CONNECTION_ERROR, level=EventLevel.ERROR, message="drugi"),
        _row(EventType.LINK_UP, level=EventLevel.INFO, message="treći"),
    ]
    n = build_notification(rows)
    assert n.title == "3 nova događaja na linkovima"
    assert n.level == EventLevel.ERROR
    lines = n.body.splitlines()
    assert "treći" in lines[0] and "prvi" in lines[2]


def test_build_notification_truncates_body():
    rows = [_row(EventType.LINK_DOWN, message=str(i)) for i in range(MAX_BODY_LINES + 3)]
    lines = build_notification(rows).body.splitlines()
    assert len(lines) == MAX_BODY_LINES + 1
    assert lines[-1] == "... i još 3"


def test_build_notification_empty():
    assert build_notification([]) is None


# -- center ------------------------------------------------------------------


def test_center_ignores_events_from_before_start(app, session_factory):
    ids = _seed_r1(session_factory)
    with session_factory() as s:
        log_event(s, EventType.LINK_DOWN, "stari pad", EventLevel.WARNING, ids["device"], ids["gi2"])

    center = NotificationCenter(session_factory, NotificationSettings(), auto_poll=False)
    assert center.check_new_events() is None


def test_center_notifies_full_failover_cycle_from_state_machine(app, session_factory):
    """Pad -> failover -> oporavak -> failback, onako kako ih upisuje state machine."""
    ids = _seed_r1(session_factory)
    center = NotificationCenter(session_factory, NotificationSettings(), auto_poll=False)
    received = []
    center.notify.connect(received.append)

    machine = FailoverStateMachine(ids["pair"], ids["device"], session_factory, apply_failover=lambda: True)
    for _ in range(3):
        machine.record_primary_health(False)
    n = center.check_new_events()
    assert n.title == "2 nova događaja na linkovima"
    assert "pad primarnog linka" in n.body and "failover na sekundarni link" in n.body
    assert "R1 · GigabitEthernet2" in n.body

    for _ in range(3):
        machine.record_primary_health(True)
    assert center.check_new_events().title == "Primarni link oporavljen: R1 · GigabitEthernet2"

    machine.complete_failback()
    assert center.check_new_events().title == "Failback na primarni link: R1 · GigabitEthernet2"

    assert center.check_new_events() is None  # nema novih
    assert len(received) == 3


def test_center_respects_disabled_types_and_master_switch(app, session_factory):
    ids = _seed_r1(session_factory)
    center = NotificationCenter(
        session_factory, NotificationSettings(types={EventType.FAILOVER}), auto_poll=False
    )
    with session_factory() as s:
        log_event(s, EventType.LINK_DOWN, "pad", EventLevel.WARNING, ids["device"], ids["gi2"])
    assert center.check_new_events() is None

    with session_factory() as s:
        log_event(s, EventType.FAILOVER, "failover", EventLevel.WARNING, ids["device"], ids["gi2"])
    assert center.check_new_events().title.startswith("Failover na sekundarni link")

    center.settings = NotificationSettings(enabled=False)
    with session_factory() as s:
        log_event(s, EventType.FAILOVER, "failover", EventLevel.WARNING, ids["device"], ids["gi2"])
    assert center.check_new_events() is None


def test_center_ignores_unrelated_event_types(app, session_factory):
    ids = _seed_r1(session_factory)
    center = NotificationCenter(session_factory, NotificationSettings(), auto_poll=False)
    with session_factory() as s:
        log_event(s, EventType.DEVICE_DISCOVERED, "novi uređaj", device_id=ids["device"])
    assert center.check_new_events() is None


# -- dialog ------------------------------------------------------------------


def test_settings_dialog_returns_choices(app):
    d = NotificationSettingsDialog(NotificationSettings())
    d.type_checks[EventType.LINK_UP].setChecked(False)
    d.in_app_check.setChecked(False)
    result = d.result_settings()
    assert EventType.LINK_UP not in result.types
    assert result.in_app is False and result.system is True


def test_settings_dialog_master_switch_disables_options(app):
    d = NotificationSettingsDialog(NotificationSettings())
    d.enabled_check.setChecked(False)
    assert not d.in_app_check.isEnabled()
    assert not d.type_checks[EventType.FAILOVER].isEnabled()
    assert d.result_settings().enabled is False


def test_settings_dialog_without_system_tray_keeps_previous_choice(app):
    d = NotificationSettingsDialog(NotificationSettings(system=True), system_available=False)
    assert not d.system_check.isEnabled()
    assert d.result_settings().system is True


# -- main window ---------------------------------------------------------------


def test_main_window_shows_banner_on_link_down(app, session_factory, qsettings):
    ids = _seed_r1(session_factory)
    window = MainWindow(session_factory=session_factory, settings=qsettings)
    window.show()
    assert not window.notification_banner.isVisible()

    with session_factory() as s:
        log_event(s, EventType.LINK_DOWN, "primarni dole", EventLevel.WARNING, ids["device"], ids["gi2"])
    window.notification_center.check_new_events()

    assert window.notification_banner.isVisible()
    assert window.notification_banner.title_label.text() == "Pad primarnog linka: R1 · GigabitEthernet2"
    assert "Obavijest: Pad primarnog linka" in window.log_panel.toPlainText()
    window.close()


def test_main_window_uses_tray_for_system_notification(app, session_factory, qsettings):
    ids = _seed_r1(session_factory)
    window = MainWindow(session_factory=session_factory, settings=qsettings)
    tray = MagicMock()
    tray.isVisible.return_value = True
    window._tray_icon = tray

    with session_factory() as s:
        log_event(s, EventType.CONNECTION_ERROR, "failover nije uspio", EventLevel.ERROR, ids["device"], ids["gi2"])
    window.notification_center.check_new_events()

    tray.showMessage.assert_called_once()
    title, body, icon, _ms = tray.showMessage.call_args.args
    assert title == "Prebacivanje nije uspjelo: R1 · GigabitEthernet2"
    assert icon == QSystemTrayIcon.MessageIcon.Critical
    window._tray_icon = None
    window.close()


def test_main_window_in_app_disabled_hides_banner(app, session_factory, qsettings):
    ids = _seed_r1(session_factory)
    window = MainWindow(session_factory=session_factory, settings=qsettings)
    window.show()
    window.set_notification_settings(NotificationSettings(in_app=False, system=False))

    with session_factory() as s:
        log_event(s, EventType.LINK_DOWN, "pad", EventLevel.WARNING, ids["device"], ids["gi2"])
    assert window.notification_center.check_new_events() is None
    assert not window.notification_banner.isVisible()

    # izbor je sačuvan
    assert load_notification_settings(qsettings).in_app is False
    window.close()


def test_file_menu_has_notification_settings(app, session_factory, qsettings):
    window = MainWindow(session_factory=session_factory, settings=qsettings)
    file_menu = window.menuBar().actions()[0].menu()
    texts = [a.text() for a in file_menu.actions() if not a.isSeparator()]
    assert texts == ["Postavke &obavijesti...", "&Izlaz"]


@pytest.mark.parametrize(
    "count, expected",
    [(2, "2 nova događaja"), (4, "4 nova događaja"), (5, "5 novih događaja"),
     (12, "12 novih događaja"), (22, "22 nova događaja")],
)
def test_build_notification_plural(count, expected):
    rows = [_row(EventType.LINK_DOWN) for _ in range(count)]
    assert build_notification(rows).title == f"{expected} na linkovima"
