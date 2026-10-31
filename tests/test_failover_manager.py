from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from db.engine import make_engine, make_session_factory
from db.models import Device, FailoverPair, FailoverState, Interface
from failover.manager import FailoverManager


@pytest.fixture
def engine(tmp_path: Path):
    return make_engine(tmp_path / "emonitoring.db")


def _seed_pair(engine, enabled=True) -> tuple[int, int]:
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
        )
        session.add(pair)
        session.commit()
        return pair.id, device.id


def test_handle_interface_state_changed_drives_matching_pair(engine):
    pair_id, device_id = _seed_pair(engine)
    apply_failover = MagicMock(return_value=True)
    manager = FailoverManager(
        session_factory=make_session_factory(engine),
        apply_failover=apply_failover,
        fail_threshold=1,
    )

    manager.handle_interface_state_changed(device_id, "GigabitEthernet1", True, False)

    assert manager._machines[pair_id].state == FailoverState.FAILED_OVER
    apply_failover.assert_called_once()


def test_unrelated_interface_is_ignored(engine):
    pair_id, device_id = _seed_pair(engine)
    apply_failover = MagicMock(return_value=True)
    manager = FailoverManager(
        session_factory=make_session_factory(engine),
        apply_failover=apply_failover,
        fail_threshold=1,
    )

    manager.handle_interface_state_changed(device_id, "GigabitEthernet9", True, False)

    assert manager._machines[pair_id].state == FailoverState.NORMAL
    apply_failover.assert_not_called()


def test_disabled_pair_is_not_loaded(engine):
    _seed_pair(engine, enabled=False)
    manager = FailoverManager(
        session_factory=make_session_factory(engine),
        apply_failover=MagicMock(return_value=True),
    )

    assert manager._machines == {}


def test_state_changed_signal_emitted_on_transition(engine):
    pair_id, device_id = _seed_pair(engine)
    manager = FailoverManager(
        session_factory=make_session_factory(engine),
        apply_failover=MagicMock(return_value=True),
        fail_threshold=1,
    )

    events = []
    manager.state_changed.connect(lambda *args: events.append(args))

    manager.handle_interface_state_changed(device_id, "GigabitEthernet1", True, False)

    assert events == [(pair_id, "normal", "failed_over")]
