from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from db.engine import make_engine, make_session_factory
from db.models import Device, Event, FailoverPair, FailoverState, Interface
from drivers.base import DriverConnectionError
from failover.state_machine import FailoverStateMachine


@pytest.fixture
def engine(tmp_path: Path):
    return make_engine(tmp_path / "emonitoring.db")


def _seed_pair(engine) -> tuple[int, int]:
    Session = make_session_factory(engine)
    with Session() as session:
        device = Device(host="10.0.0.1")
        primary = Interface(name="Gi1")
        secondary = Interface(name="Gi2")
        device.interfaces.extend([primary, secondary])
        session.add(device)
        session.commit()

        pair = FailoverPair(
            device_id=device.id,
            primary_interface_id=primary.id,
            secondary_interface_id=secondary.id,
        )
        session.add(pair)
        session.commit()
        return pair.id, device.id


def _make_machine(engine, pair_id, device_id, apply_failover=None, **kwargs) -> FailoverStateMachine:
    return FailoverStateMachine(
        pair_id=pair_id,
        device_id=device_id,
        session_factory=make_session_factory(engine),
        apply_failover=apply_failover or MagicMock(return_value=True),
        fail_threshold=kwargs.pop("fail_threshold", 3),
        recover_threshold=kwargs.pop("recover_threshold", 3),
        **kwargs,
    )


def _pair_state(engine, pair_id) -> FailoverState:
    Session = make_session_factory(engine)
    with Session() as session:
        return session.get(FailoverPair, pair_id).state


def _events(engine) -> list[Event]:
    Session = make_session_factory(engine)
    with Session() as session:
        return session.query(Event).order_by(Event.id).all()


def test_brief_interruption_does_not_trigger_failover(engine):
    pair_id, device_id = _seed_pair(engine)
    apply_failover = MagicMock(return_value=True)
    machine = _make_machine(engine, pair_id, device_id, apply_failover=apply_failover)

    machine.record_primary_health(False)
    machine.record_primary_health(False)  # 2 od 3 - jos ispod praga
    machine.record_primary_health(True)  # kratkotrajni prekid, oporavio se

    assert machine.state == FailoverState.NORMAL
    apply_failover.assert_not_called()
    assert _pair_state(engine, pair_id) == FailoverState.NORMAL
    assert _events(engine) == []


def test_confirmed_failure_triggers_failover_and_logs_events(engine):
    pair_id, device_id = _seed_pair(engine)
    apply_failover = MagicMock(return_value=True)
    machine = _make_machine(engine, pair_id, device_id, apply_failover=apply_failover)

    machine.record_primary_health(False)
    machine.record_primary_health(False)
    machine.record_primary_health(False)  # 3/3 - potvrdjen pad

    assert machine.state == FailoverState.FAILED_OVER
    apply_failover.assert_called_once()
    assert _pair_state(engine, pair_id) == FailoverState.FAILED_OVER

    event_types = [e.type for e in _events(engine)]
    assert event_types == [event_types[0], event_types[1]]  # LINK_DOWN, FAILOVER
    assert event_types[0].value == "link_down"
    assert event_types[1].value == "failover"


def test_primary_recovers_before_failover_succeeds(engine):
    pair_id, device_id = _seed_pair(engine)
    apply_failover = MagicMock(return_value=False)
    machine = _make_machine(engine, pair_id, device_id, apply_failover=apply_failover, fail_threshold=2)

    machine.record_primary_health(False)
    machine.record_primary_health(False)  # potvrdjen pad, failover pokusaj ne uspijeva
    assert machine.state == FailoverState.PRIMARY_DOWN

    machine.record_primary_health(True)  # samoizljecenje prije uspjelog failovera
    assert machine.state == FailoverState.NORMAL
    assert _pair_state(engine, pair_id) == FailoverState.NORMAL


def test_retries_failover_until_apply_failover_succeeds(engine):
    pair_id, device_id = _seed_pair(engine)
    apply_failover = MagicMock(side_effect=[False, False, True])
    machine = _make_machine(engine, pair_id, device_id, apply_failover=apply_failover, fail_threshold=2)

    machine.record_primary_health(False)
    machine.record_primary_health(False)  # 1. pokusaj -> False, ostaje PRIMARY_DOWN
    assert machine.state == FailoverState.PRIMARY_DOWN

    machine.record_primary_health(False)  # 2. pokusaj -> False
    assert machine.state == FailoverState.PRIMARY_DOWN

    machine.record_primary_health(False)  # 3. pokusaj -> True
    assert machine.state == FailoverState.FAILED_OVER
    assert apply_failover.call_count == 3


def test_apply_failover_driver_error_does_not_crash_and_stays_primary_down(engine):
    pair_id, device_id = _seed_pair(engine)
    apply_failover = MagicMock(side_effect=DriverConnectionError("SSH: nedostupan"))
    machine = _make_machine(engine, pair_id, device_id, apply_failover=apply_failover, fail_threshold=1)

    machine.record_primary_health(False)

    assert machine.state == FailoverState.PRIMARY_DOWN
    events = _events(engine)
    assert events[-1].type.value == "connection_error"
    assert events[-1].level.value == "error"


def test_recovery_requires_consecutive_successes_before_recovering(engine):
    pair_id, device_id = _seed_pair(engine)
    machine = _make_machine(
        engine, pair_id, device_id, initial_state=FailoverState.FAILED_OVER, recover_threshold=3
    )

    machine.record_primary_health(True)
    machine.record_primary_health(False)  # flap - resetuje brojac
    assert machine.state == FailoverState.FAILED_OVER

    machine.record_primary_health(True)
    machine.record_primary_health(True)
    machine.record_primary_health(True)

    assert machine.state == FailoverState.RECOVERING
    assert _pair_state(engine, pair_id) == FailoverState.RECOVERING


def test_flap_during_recovering_returns_to_failed_over(engine):
    pair_id, device_id = _seed_pair(engine)
    machine = _make_machine(engine, pair_id, device_id, initial_state=FailoverState.RECOVERING)

    machine.record_primary_health(False)

    assert machine.state == FailoverState.FAILED_OVER
    assert _events(engine)[-1].type.value == "link_down"


def test_complete_failback_transitions_recovering_to_normal_and_logs(engine):
    pair_id, device_id = _seed_pair(engine)
    machine = _make_machine(engine, pair_id, device_id, initial_state=FailoverState.RECOVERING)

    machine.complete_failback()

    assert machine.state == FailoverState.NORMAL
    assert _pair_state(engine, pair_id) == FailoverState.NORMAL
    assert _events(engine)[-1].type.value == "failback"


def test_complete_failback_raises_outside_recovering(engine):
    pair_id, device_id = _seed_pair(engine)
    machine = _make_machine(engine, pair_id, device_id, initial_state=FailoverState.NORMAL)

    with pytest.raises(ValueError):
        machine.complete_failback()


def test_state_transition_updates_state_changed_at(engine):
    pair_id, device_id = _seed_pair(engine)
    Session = make_session_factory(engine)
    with Session() as session:
        before = session.get(FailoverPair, pair_id).state_changed_at

    machine = _make_machine(
        engine, pair_id, device_id, initial_state=FailoverState.FAILED_OVER, recover_threshold=1
    )
    machine.record_primary_health(True)
    assert machine.state == FailoverState.RECOVERING

    with Session() as session:
        after = session.get(FailoverPair, pair_id).state_changed_at

    assert after >= before


def test_provjera_plural():
    from failover.state_machine import _provjera

    assert _provjera(3) == "3 provjere"
    assert _provjera(5) == "5 provjera"
    assert _provjera(12) == "12 provjera"
