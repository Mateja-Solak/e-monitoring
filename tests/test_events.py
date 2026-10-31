from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from db.engine import make_engine, make_session_factory
from db.events import list_events, log_event
from db.models import Device, EventLevel, EventType


@pytest.fixture
def engine(tmp_path: Path):
    return make_engine(tmp_path / "emonitoring.db")


def _seed_devices(engine) -> tuple[int, int]:
    Session = make_session_factory(engine)
    with Session() as session:
        d1 = Device(host="10.0.0.1")
        d2 = Device(host="10.0.0.2")
        session.add_all([d1, d2])
        session.commit()
        return d1.id, d2.id


def test_log_event_writes_row_with_defaults(engine):
    device_id, _ = _seed_devices(engine)
    Session = make_session_factory(engine)
    with Session() as session:
        event = log_event(session, type=EventType.DEVICE_DISCOVERED, message="novi uredjaj", device_id=device_id)

    assert event.level == EventLevel.INFO  # default nivo
    assert event.device_id == device_id
    assert event.ts is not None

    with Session() as session:
        events = list_events(session)
    assert len(events) == 1
    assert events[0].message == "novi uredjaj"


def test_list_events_orders_newest_first(engine):
    device_id, _ = _seed_devices(engine)
    Session = make_session_factory(engine)
    with Session() as session:
        log_event(session, type=EventType.LINK_DOWN, message="prvi", device_id=device_id)
        log_event(session, type=EventType.LINK_UP, message="drugi", device_id=device_id)

    with Session() as session:
        events = list_events(session)

    assert [e.message for e in events] == ["drugi", "prvi"]


def test_list_events_filters_by_device(engine):
    device_a, device_b = _seed_devices(engine)
    Session = make_session_factory(engine)
    with Session() as session:
        log_event(session, type=EventType.LINK_DOWN, message="A", device_id=device_a)
        log_event(session, type=EventType.LINK_DOWN, message="B", device_id=device_b)

    with Session() as session:
        events = list_events(session, device_id=device_a)

    assert [e.message for e in events] == ["A"]


def test_list_events_filters_by_type(engine):
    device_id, _ = _seed_devices(engine)
    Session = make_session_factory(engine)
    with Session() as session:
        log_event(session, type=EventType.FAILOVER, message="failover", level=EventLevel.WARNING, device_id=device_id)
        log_event(session, type=EventType.FAILBACK, message="failback", device_id=device_id)

    with Session() as session:
        events = list_events(session, type=EventType.FAILOVER)

    assert [e.message for e in events] == ["failover"]


def test_list_events_filters_by_period(engine):
    device_id, _ = _seed_devices(engine)
    Session = make_session_factory(engine)
    now = datetime.now(timezone.utc)
    with Session() as session:
        old_event = log_event(session, type=EventType.LINK_DOWN, message="staro", device_id=device_id)
        old_event.ts = now - timedelta(days=10)
        session.commit()
        log_event(session, type=EventType.LINK_UP, message="novo", device_id=device_id)

    with Session() as session:
        recent = list_events(session, since=now - timedelta(days=1))
        historical = list_events(session, until=now - timedelta(days=1))

    assert [e.message for e in recent] == ["novo"]
    assert [e.message for e in historical] == ["staro"]


def test_list_events_combines_filters(engine):
    device_a, device_b = _seed_devices(engine)
    Session = make_session_factory(engine)
    with Session() as session:
        log_event(session, type=EventType.LINK_DOWN, message="A-down", device_id=device_a)
        log_event(session, type=EventType.LINK_UP, message="A-up", device_id=device_a)
        log_event(session, type=EventType.LINK_DOWN, message="B-down", device_id=device_b)

    with Session() as session:
        events = list_events(session, device_id=device_a, type=EventType.LINK_DOWN)

    assert [e.message for e in events] == ["A-down"]
