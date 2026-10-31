from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from db.engine import make_engine, make_session_factory
from db.models import Device, Event, FailbackMode, FailoverPair, FailoverState, Interface
from drivers.base import DriverConnectionError
from failover.manager import FailoverManager


@pytest.fixture
def engine(tmp_path: Path):
    return make_engine(tmp_path / "emonitoring.db")


def _seed_pair(
    engine,
    enabled=True,
    failback_mode=FailbackMode.AUTO,
    hold_down_s=30,
    state=FailoverState.NORMAL,
) -> tuple[int, int]:
    Session = make_session_factory(engine)
    with Session() as session:
        device = Device(host="10.0.0.1")
        primary = Interface(name="GigabitEthernet1")
        secondary = Interface(name="GigabitEthernet2")
        device.interfaces.extend([primary, secondary])
        session.add(device)
        session.commit()

        pair = FailoverPair(
            device_id=device.id,
            primary_interface_id=primary.id,
            secondary_interface_id=secondary.id,
            enabled=enabled,
            failback_mode=failback_mode,
            hold_down_s=hold_down_s,
            state=state,
        )
        session.add(pair)
        session.commit()
        return pair.id, device.id


def _make_manager(engine, apply_failover=None, apply_failback=None, **kwargs) -> FailoverManager:
    return FailoverManager(
        session_factory=make_session_factory(engine),
        apply_failover=apply_failover or MagicMock(return_value=True),
        apply_failback=apply_failback or MagicMock(return_value=True),
        **kwargs,
    )


def _pair_state(engine, pair_id) -> FailoverState:
    Session = make_session_factory(engine)
    with Session() as session:
        return session.get(FailoverPair, pair_id).state


def test_handle_interface_state_changed_drives_matching_pair(engine):
    pair_id, device_id = _seed_pair(engine)
    apply_failover = MagicMock(return_value=True)
    manager = _make_manager(engine, apply_failover=apply_failover, fail_threshold=1)

    manager.handle_interface_state_changed(device_id, "GigabitEthernet1", True, False)

    assert manager._machines[pair_id].state == FailoverState.FAILED_OVER
    apply_failover.assert_called_once()


def test_unrelated_interface_is_ignored(engine):
    pair_id, device_id = _seed_pair(engine)
    apply_failover = MagicMock(return_value=True)
    manager = _make_manager(engine, apply_failover=apply_failover, fail_threshold=1)

    manager.handle_interface_state_changed(device_id, "GigabitEthernet9", True, False)

    assert manager._machines[pair_id].state == FailoverState.NORMAL
    apply_failover.assert_not_called()


def test_disabled_pair_is_not_loaded(engine):
    _seed_pair(engine, enabled=False)
    manager = _make_manager(engine)

    assert manager._machines == {}


def test_state_changed_signal_emitted_on_transition(engine):
    pair_id, device_id = _seed_pair(engine)
    manager = _make_manager(engine, fail_threshold=1)

    events = []
    manager.state_changed.connect(lambda *args: events.append(args))

    manager.handle_interface_state_changed(device_id, "GigabitEthernet1", True, False)

    assert events == [(pair_id, "normal", "failed_over")]


def _drive_to_recovering(manager, device_id: int, pair_id: int) -> None:
    for _ in range(3):
        manager.handle_interface_state_changed(device_id, "GigabitEthernet1", True, False)
    for _ in range(3):
        manager.handle_interface_state_changed(device_id, "GigabitEthernet1", True, True)
    assert manager._machines[pair_id].state == FailoverState.RECOVERING


def test_auto_pair_does_not_failback_before_hold_down_elapses(engine):
    pair_id, device_id = _seed_pair(engine, failback_mode=FailbackMode.AUTO, hold_down_s=30)
    apply_failback = MagicMock(return_value=True)
    manager = _make_manager(engine, apply_failback=apply_failback)
    _drive_to_recovering(manager, device_id, pair_id)

    manager.check_failback_timers(now=datetime.now(timezone.utc) + timedelta(seconds=10))

    assert manager._machines[pair_id].state == FailoverState.RECOVERING
    apply_failback.assert_not_called()


def test_auto_pair_fails_back_once_hold_down_elapses(engine):
    pair_id, device_id = _seed_pair(engine, failback_mode=FailbackMode.AUTO, hold_down_s=30)
    apply_failback = MagicMock(return_value=True)
    manager = _make_manager(engine, apply_failback=apply_failback)
    _drive_to_recovering(manager, device_id, pair_id)

    manager.check_failback_timers(now=datetime.now(timezone.utc) + timedelta(seconds=31))

    assert manager._machines[pair_id].state == FailoverState.NORMAL
    assert _pair_state(engine, pair_id) == FailoverState.NORMAL
    apply_failback.assert_called_once()


def test_manual_pair_ignores_hold_down_timer(engine):
    pair_id, device_id = _seed_pair(engine, failback_mode=FailbackMode.MANUAL, hold_down_s=0)
    apply_failback = MagicMock(return_value=True)
    manager = _make_manager(engine, apply_failback=apply_failback)
    _drive_to_recovering(manager, device_id, pair_id)

    manager.check_failback_timers(now=datetime.now(timezone.utc) + timedelta(hours=1))

    assert manager._machines[pair_id].state == FailoverState.RECOVERING
    apply_failback.assert_not_called()


def test_manual_pair_fails_back_on_explicit_request(engine):
    pair_id, device_id = _seed_pair(engine, failback_mode=FailbackMode.MANUAL)
    apply_failback = MagicMock(return_value=True)
    manager = _make_manager(engine, apply_failback=apply_failback)
    _drive_to_recovering(manager, device_id, pair_id)

    assert manager.request_manual_failback(pair_id) is True

    assert manager._machines[pair_id].state == FailoverState.NORMAL
    assert _pair_state(engine, pair_id) == FailoverState.NORMAL
    apply_failback.assert_called_once()


def test_request_manual_failback_returns_false_outside_recovering(engine):
    pair_id, device_id = _seed_pair(engine, failback_mode=FailbackMode.MANUAL)
    manager = _make_manager(engine)

    assert manager.request_manual_failback(pair_id) is False


def test_failed_apply_failback_keeps_recovering_state_and_logs_error(engine):
    pair_id, device_id = _seed_pair(engine, failback_mode=FailbackMode.MANUAL)
    apply_failback = MagicMock(return_value=False)
    manager = _make_manager(engine, apply_failback=apply_failback)
    _drive_to_recovering(manager, device_id, pair_id)

    assert manager.request_manual_failback(pair_id) is False

    assert manager._machines[pair_id].state == FailoverState.RECOVERING
    assert _pair_state(engine, pair_id) == FailoverState.RECOVERING

    Session = make_session_factory(engine)
    with Session() as session:
        events = session.query(Event).order_by(Event.id).all()
    assert events[-1].type.value == "connection_error"


def test_apply_failback_driver_error_does_not_crash(engine):
    pair_id, device_id = _seed_pair(engine, failback_mode=FailbackMode.MANUAL)
    apply_failback = MagicMock(side_effect=DriverConnectionError("SSH: nedostupan"))
    manager = _make_manager(engine, apply_failback=apply_failback)
    _drive_to_recovering(manager, device_id, pair_id)

    assert manager.request_manual_failback(pair_id) is False
    assert manager._machines[pair_id].state == FailoverState.RECOVERING


def test_recovering_state_restored_from_db_starts_new_hold_down_window(engine):
    pair_id, device_id = _seed_pair(
        engine, failback_mode=FailbackMode.AUTO, hold_down_s=30, state=FailoverState.RECOVERING
    )
    apply_failback = MagicMock(return_value=True)
    manager = _make_manager(engine, apply_failback=apply_failback)

    manager.check_failback_timers(now=datetime.now(timezone.utc) + timedelta(seconds=10))
    apply_failback.assert_not_called()

    manager.check_failback_timers(now=datetime.now(timezone.utc) + timedelta(seconds=31))
    apply_failback.assert_called_once()
