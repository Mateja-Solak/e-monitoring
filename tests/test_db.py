from __future__ import annotations

import os
from pathlib import Path

import pytest
from sqlalchemy import inspect, text

from db.engine import get_db_path, make_engine, make_session_factory
from db.models import (
    Device,
    Event,
    EventLevel,
    EventType,
    FailoverPair,
    Interface,
)


@pytest.fixture
def engine(tmp_path: Path):
    return make_engine(tmp_path / "emonitoring.db")


def test_make_engine_creates_all_tables(engine):
    tables = set(inspect(engine).get_table_names())
    assert tables == {
        "devices",
        "interfaces",
        "links",
        "failover_pairs",
        "events",
        "traffic_samples",
        "credentials",
    }


def test_make_engine_enables_wal_mode(engine):
    with engine.connect() as conn:
        mode = conn.execute(text("PRAGMA journal_mode")).scalar()
    assert mode == "wal"


def test_get_db_path_respects_env_override(tmp_path, monkeypatch):
    override = tmp_path / "custom" / "emonitoring.db"
    monkeypatch.setenv("EMON_DB_PATH", str(override))
    assert get_db_path() == override


def test_crud_device_and_interface(engine):
    Session = make_session_factory(engine)

    with Session() as session:
        device = Device(hostname="R1", host="81.93.69.126", vendor="cisco")
        device.interfaces.append(Interface(name="GigabitEthernet1", admin_up=True, oper_up=True))
        session.add(device)
        session.commit()
        device_id = device.id

    with Session() as session:
        stored = session.get(Device, device_id)
        assert stored.host == "81.93.69.126"
        assert len(stored.interfaces) == 1
        assert stored.interfaces[0].name == "GigabitEthernet1"


def test_duplicate_device_host_is_rejected(engine):
    Session = make_session_factory(engine)

    with Session() as session:
        session.add(Device(host="10.0.0.1"))
        session.commit()

    with Session() as session:
        session.add(Device(host="10.0.0.1"))
        with pytest.raises(Exception):
            session.commit()


def test_failover_pair_requires_different_interfaces(engine):
    Session = make_session_factory(engine)

    with Session() as session:
        device = Device(host="10.0.0.2")
        iface = Interface(name="Gi1", device=device)
        session.add_all([device, iface])
        session.commit()

        pair = FailoverPair(
            device_id=device.id,
            primary_interface_id=iface.id,
            secondary_interface_id=iface.id,
        )
        session.add(pair)
        with pytest.raises(Exception):
            session.commit()


def test_event_logging(engine):
    Session = make_session_factory(engine)

    with Session() as session:
        device = Device(host="10.0.0.3")
        session.add(device)
        session.commit()

        session.add(
            Event(
                device_id=device.id,
                type=EventType.LINK_DOWN,
                level=EventLevel.WARNING,
                message="Primarni link je pao",
            )
        )
        session.commit()

        events = session.query(Event).filter_by(device_id=device.id).all()
        assert len(events) == 1
        assert events[0].type == EventType.LINK_DOWN
