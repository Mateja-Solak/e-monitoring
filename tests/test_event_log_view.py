from __future__ import annotations

import csv
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from db.engine import make_engine, make_session_factory
from db.events import latest_event_id, list_events, log_event
from db.models import Device, Event, EventLevel, EventType, FailbackMode, FailoverPair
from db.models import Interface as InterfaceRow
from failover.state_machine import FailoverStateMachine
from ui.event_log_view import (
    COLUMNS,
    LEVEL_COLORS,
    PERIOD_ALL,
    PERIOD_CUSTOM,
    PERIOD_LAST_HOUR,
    PERIOD_TODAY,
    EventLogWidget,
    export_events_csv,
    load_event_rows,
    period_bounds,
    to_local,
)


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    yield instance


@pytest.fixture
def session_factory(tmp_path: Path):
    return make_session_factory(make_engine(tmp_path / "emonitoring.db"))


def _seed(session_factory) -> dict[str, int]:
    """R1 i R2 kao u GNS3 labu, plus failover scenarij iz BE19 lab testa."""
    with session_factory() as s:
        r1 = Device(host="192.168.245.11", hostname="R1")
        r2 = Device(host="192.168.245.12", hostname="R2")
        gi2 = InterfaceRow(name="GigabitEthernet2")
        r1.interfaces.append(gi2)
        s.add_all([r1, r2])
        s.commit()
        log_event(s, EventType.LINK_DOWN, "primarni interfejs potvrđeno dole", EventLevel.WARNING, r1.id, gi2.id)
        log_event(s, EventType.FAILOVER, "saobraćaj prebačen na sekundarni", EventLevel.WARNING, r1.id, gi2.id)
        log_event(s, EventType.CONNECTION_ERROR, "R2 nedostupan", EventLevel.ERROR, r2.id)
        log_event(s, EventType.LINK_UP, "primarni stabilan", EventLevel.INFO, r1.id, gi2.id)
        log_event(s, EventType.FAILBACK, "saobraćaj vraćen na primarni", EventLevel.INFO, r1.id, gi2.id)
        return {"r1": r1.id, "r2": r2.id, "gi2": gi2.id}


def _column(widget: EventLogWidget, col: int) -> list[str]:
    return [widget.table.item(r, col).text() for r in range(widget.table.rowCount())]


# -- helpers -------------------------------------------------------------


def test_to_local_treats_naive_timestamps_as_utc():
    naive_utc = datetime(2026, 11, 14, 16, 52, 20)
    local = to_local(naive_utc)
    assert local.tzinfo is not None
    assert local.astimezone(timezone.utc).replace(tzinfo=None) == naive_utc


def test_period_bounds():
    now = datetime(2026, 11, 14, 17, 30, tzinfo=timezone.utc)

    assert period_bounds(PERIOD_ALL, now=now) == (None, None)

    since, until = period_bounds(PERIOD_LAST_HOUR, now=now)
    assert since == now - timedelta(hours=1) and until is None

    since, _ = period_bounds(PERIOD_TODAY, now=now)
    local_since = since.astimezone()
    assert (local_since.hour, local_since.minute) == (0, 0)
    assert since <= now

    a = datetime(2026, 11, 1, tzinfo=timezone.utc)
    b = datetime(2026, 11, 2, tzinfo=timezone.utc)
    assert period_bounds(PERIOD_CUSTOM, now=now, custom_from=a, custom_to=b) == (a, b)


def test_load_event_rows_resolves_names_newest_first(session_factory):
    _seed(session_factory)
    with session_factory() as s:
        rows = load_event_rows(s)

    assert [r.type for r in rows] == [
        EventType.FAILBACK,
        EventType.LINK_UP,
        EventType.CONNECTION_ERROR,
        EventType.FAILOVER,
        EventType.LINK_DOWN,
    ]
    assert rows[0].device == "R1"
    assert rows[0].interface == "GigabitEthernet2"
    assert rows[2].device == "R2"
    assert rows[2].interface == "—"


def test_load_event_rows_survives_deleted_device(session_factory):
    ids = _seed(session_factory)
    with session_factory() as s:
        s.delete(s.get(Device, ids["r2"]))
        s.commit()
        rows = load_event_rows(s)
    error_row = next(r for r in rows if r.type == EventType.CONNECTION_ERROR)
    assert error_row.device == "—"  # device_id je SET NULL


def test_list_events_limit_and_latest_id(session_factory):
    _seed(session_factory)
    with session_factory() as s:
        assert len(list_events(s, limit=2)) == 2
        assert latest_event_id(s) == s.query(Event).count()


def test_latest_event_id_none_when_empty(session_factory):
    with session_factory() as s:
        assert latest_event_id(s) is None


def test_export_events_csv(session_factory, tmp_path):
    _seed(session_factory)
    with session_factory() as s:
        rows = load_event_rows(s)

    path = tmp_path / "dogadjaji.csv"
    assert export_events_csv(str(path), rows) == 5

    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # BOM za Excel
    with open(path, encoding="utf-8-sig", newline="") as f:
        lines = list(csv.reader(f, delimiter=";"))
    assert lines[0] == ["vrijeme", "uredjaj", "interfejs", "tip", "nivo", "poruka"]
    assert lines[1][1:] == ["R1", "GigabitEthernet2", "failback", "info", "saobraćaj vraćen na primarni"]
    assert lines[3][3:5] == ["connection_error", "error"]


# -- widget --------------------------------------------------------------


def test_widget_shows_all_events_with_columns(app, session_factory):
    _seed(session_factory)
    w = EventLogWidget(session_factory, auto_refresh=False)

    assert [w.table.horizontalHeaderItem(c).text() for c in range(w.table.columnCount())] == COLUMNS
    assert w.table.rowCount() == 5
    assert _column(w, 1)[0] == "R1"
    assert _column(w, 2)[0] == "GigabitEthernet2"
    assert _column(w, 3)[0] == "Failback"
    assert w.count_label.text() == "Događaja: 5"


def test_widget_colors_rows_by_level(app, session_factory):
    _seed(session_factory)
    w = EventLogWidget(session_factory, auto_refresh=False)

    types = _column(w, 3)
    error_row = types.index("Greška konekcije")
    warning_row = types.index("Failover")
    info_row = types.index("Failback")

    assert w.table.item(error_row, 0).background().color().name() == LEVEL_COLORS[EventLevel.ERROR][0]
    assert w.table.item(warning_row, 4).background().color().name() == LEVEL_COLORS[EventLevel.WARNING][0]
    assert w.table.item(info_row, 0).background().style() == Qt.BrushStyle.NoBrush  # boja teme


def test_widget_filters_by_device_and_type(app, session_factory):
    ids = _seed(session_factory)
    w = EventLogWidget(session_factory, auto_refresh=False)

    w.device_filter.setCurrentIndex(w.device_filter.findData(ids["r2"]))
    assert w.table.rowCount() == 1
    assert _column(w, 1) == ["R2"]

    w.device_filter.setCurrentIndex(0)
    w.type_filter.setCurrentIndex(w.type_filter.findData(EventType.FAILOVER))
    assert _column(w, 3) == ["Failover"]

    w.device_filter.setCurrentIndex(w.device_filter.findData(ids["r2"]))
    assert w.table.rowCount() == 0
    assert not w.export_button.isEnabled()


def test_widget_filters_by_period(app, session_factory):
    ids = _seed(session_factory)
    with session_factory() as s:
        old = log_event(s, EventType.DEVICE_DISCOVERED, "stari događaj", device_id=ids["r1"])
        old.ts = datetime.now(timezone.utc) - timedelta(days=3)
        s.commit()

    w = EventLogWidget(session_factory, auto_refresh=False)
    assert w.table.rowCount() == 6
    assert not w.from_edit.isVisibleTo(w)

    w.period_filter.setCurrentIndex(w.period_filter.findData(PERIOD_LAST_HOUR))
    assert w.table.rowCount() == 5
    assert "stari događaj" not in _column(w, 4)

    w.period_filter.setCurrentIndex(w.period_filter.findData(PERIOD_CUSTOM))
    assert w.from_edit.isVisibleTo(w)
    now = datetime.now()
    w.to_edit.setDateTime(now - timedelta(days=2))
    w.from_edit.setDateTime(now - timedelta(days=4))
    assert _column(w, 4) == ["stari događaj"]


def test_widget_picks_up_new_events_automatically(app, session_factory):
    ids = _seed(session_factory)
    w = EventLogWidget(session_factory, auto_refresh=False)
    assert w.table.rowCount() == 5

    w.refresh_if_new()  # nema novih -> bez promjene
    assert w.table.rowCount() == 5

    with session_factory() as s:
        log_event(s, EventType.LINK_DOWN, "novi pad", EventLevel.WARNING, ids["r1"], ids["gi2"])
    w.refresh_if_new()
    assert w.table.rowCount() == 6
    assert _column(w, 4)[0] == "novi pad"


def test_widget_auto_refresh_timer_runs_by_default(app, session_factory):
    w = EventLogWidget(session_factory)
    assert w._refresh_timer.isActive()


def test_reload_devices_keeps_selection_and_handles_deleted_device(app, session_factory):
    ids = _seed(session_factory)
    w = EventLogWidget(session_factory, auto_refresh=False)
    w.device_filter.setCurrentIndex(w.device_filter.findData(ids["r1"]))
    assert w.table.rowCount() == 4

    w.reload_devices()
    assert w.device_filter.currentData() == ids["r1"]

    with session_factory() as s:
        s.delete(s.get(Device, ids["r1"]))
        s.commit()
    w.reload_devices()
    assert w.device_filter.currentData() is None
    assert w.table.rowCount() == 5  # "Svi uređaji"


def test_failover_events_carry_primary_interface(session_factory):
    """Bez interface_id kolona "Interfejs" bi za failover događaje bila prazna."""
    with session_factory() as s:
        dev = Device(host="192.168.245.11", hostname="R1")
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
        pair_id, dev_id, prim_id = pair.id, dev.id, prim.id

    machine = FailoverStateMachine(pair_id, dev_id, session_factory, apply_failover=lambda: True)
    for _ in range(3):
        machine.record_primary_health(False)

    with session_factory() as s:
        events = list_events(s)
        assert [e.type for e in events] == [EventType.FAILOVER, EventType.LINK_DOWN]
        assert all(e.interface_id == prim_id for e in events)
        rows = load_event_rows(s)
    assert {r.interface for r in rows} == {"GigabitEthernet2"}
