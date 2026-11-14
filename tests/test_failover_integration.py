"""BE19: integracioni test failover scenarija (bez pravog laba).

Spaja prave komponente onako kako ih spaja MainWindow:
PollingService -> FailoverManager -> FailoverStateMachine -> events tabela,
nad pravom SQLite bazom. Simuliran je samo uređaj (enumerate_interfaces) i
izmjena konfiguracije (apply_failover / apply_failback).

Scenarij: primarni link pada -> failover -> link se vraća -> failback,
u oba failback režima (AUTO s hold-down timerom i MANUAL).
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from db.credentials import set_device_credentials
from db.engine import make_engine, make_session_factory
from db.events import list_events
from db.models import (
    Device,
    EventType,
    FailbackMode,
    FailoverPair,
    FailoverState,
    Interface as InterfaceRow,
    utcnow,
)
from drivers.base import Counters, Interface
from failover.manager import FailoverManager
from monitoring.polling import PollingService

MASTER_PASSWORD = "master-lozinka"
PRIMARY = "GigabitEthernet2"
SECONDARY = "GigabitEthernet3"
FAIL_THRESHOLD = 3
RECOVER_THRESHOLD = 3


class FakeLabRouter:
    """Simulira R1 iz GNS3 laba: primarni (Gi2) i sekundarni (Gi3) interfejs."""

    def __init__(self) -> None:
        self.primary_up = True

    def enumerate_interfaces(self, **_kwargs):
        primary_status = "up" if self.primary_up else "down"
        interfaces = [
            Interface(name=PRIMARY, admin_status=primary_status, oper_status=primary_status),
            Interface(name=SECONDARY, admin_status="up", oper_status="up"),
        ]
        counters = [
            Counters(interface=PRIMARY, rx_bytes=0, tx_bytes=0, rx_packets=0, tx_packets=0),
            Counters(interface=SECONDARY, rx_bytes=0, tx_bytes=0, rx_packets=0, tx_packets=0),
        ]
        return interfaces, counters


@pytest.fixture
def engine(tmp_path: Path):
    return make_engine(tmp_path / "emonitoring.db")


def _seed_lab(engine, failback_mode: FailbackMode, hold_down_s: int = 30) -> tuple[int, int]:
    Session = make_session_factory(engine)
    with Session() as session:
        device = Device(host="192.168.245.11", hostname="R1")
        primary = InterfaceRow(name=PRIMARY)
        secondary = InterfaceRow(name=SECONDARY)
        device.interfaces.extend([primary, secondary])
        session.add(device)
        session.commit()
        set_device_credentials(session, device.id, "admin", "cisco", MASTER_PASSWORD)

        pair = FailoverPair(
            device_id=device.id,
            primary_interface_id=primary.id,
            secondary_interface_id=secondary.id,
            failback_mode=failback_mode,
            hold_down_s=hold_down_s,
            destination_network="172.16.2.0/24",
            next_hop="10.0.13.2",
        )
        session.add(pair)
        session.commit()
        return device.id, pair.id


class Harness:
    def __init__(self, engine, device_id: int):
        self.engine = engine
        self.router = FakeLabRouter()
        self.apply_failover = MagicMock(return_value=True)
        self.apply_failback = MagicMock(return_value=True)
        session_factory = make_session_factory(engine)
        self.polling = PollingService(session_factory, [device_id], MASTER_PASSWORD)
        self.manager = FailoverManager(
            session_factory,
            apply_failover=self.apply_failover,
            apply_failback=self.apply_failback,
            fail_threshold=FAIL_THRESHOLD,
            recover_threshold=RECOVER_THRESHOLD,
        )
        # Isto kao MainWindow._start_polling
        self.polling.interface_polled.connect(self.manager.handle_interface_state_changed)
        self.transitions: list[tuple[str, str]] = []
        self.manager.state_changed.connect(lambda _pid, old, new: self.transitions.append((old, new)))

    def poll(self, times: int = 1) -> None:
        with patch("monitoring.polling.enumerate_interfaces", side_effect=self.router.enumerate_interfaces):
            for _ in range(times):
                self.polling.poll_once()

    def pair_state(self, pair_id: int) -> FailoverState:
        with make_session_factory(self.engine)() as session:
            return session.get(FailoverPair, pair_id).state

    def event_types(self) -> list[EventType]:
        with make_session_factory(self.engine)() as session:
            return [e.type for e in reversed(list_events(session))]


def _fail_primary_and_failover(h: Harness, pair_id: int) -> None:
    h.poll()  # pocetno stanje, sve up
    assert h.pair_state(pair_id) == FailoverState.NORMAL

    h.router.primary_up = False
    h.poll(FAIL_THRESHOLD - 1)
    assert h.pair_state(pair_id) == FailoverState.NORMAL, "failover prije praga provjera"
    h.apply_failover.assert_not_called()

    h.poll()
    assert h.pair_state(pair_id) == FailoverState.FAILED_OVER
    h.apply_failover.assert_called_once()


def _recover_primary(h: Harness, pair_id: int) -> None:
    h.router.primary_up = True
    h.poll(RECOVER_THRESHOLD - 1)
    assert h.pair_state(pair_id) == FailoverState.FAILED_OVER
    h.poll()
    assert h.pair_state(pair_id) == FailoverState.RECOVERING


def test_short_blip_does_not_trigger_failover(engine):
    device_id, pair_id = _seed_lab(engine, FailbackMode.AUTO)
    h = Harness(engine, device_id)

    h.poll()
    h.router.primary_up = False
    h.poll(FAIL_THRESHOLD - 1)
    h.router.primary_up = True
    h.poll(FAIL_THRESHOLD)

    assert h.pair_state(pair_id) == FailoverState.NORMAL
    h.apply_failover.assert_not_called()


def test_full_scenario_auto_failback_after_hold_down(engine):
    device_id, pair_id = _seed_lab(engine, FailbackMode.AUTO, hold_down_s=30)
    h = Harness(engine, device_id)

    _fail_primary_and_failover(h, pair_id)
    _recover_primary(h, pair_id)

    h.manager.check_failback_timers(now=utcnow() + timedelta(seconds=10))
    assert h.pair_state(pair_id) == FailoverState.RECOVERING, "failback prije isteka hold-down"
    h.apply_failback.assert_not_called()

    h.manager.check_failback_timers(now=utcnow() + timedelta(seconds=31))
    assert h.pair_state(pair_id) == FailoverState.NORMAL
    h.apply_failback.assert_called_once()

    assert h.transitions == [
        ("normal", "failed_over"),
        ("failed_over", "recovering"),
        ("recovering", "normal"),
    ]
    assert h.event_types() == [
        EventType.LINK_DOWN,
        EventType.FAILOVER,
        EventType.LINK_UP,
        EventType.FAILBACK,
    ]


def test_full_scenario_manual_failback_waits_for_user(engine):
    device_id, pair_id = _seed_lab(engine, FailbackMode.MANUAL, hold_down_s=0)
    h = Harness(engine, device_id)

    _fail_primary_and_failover(h, pair_id)
    _recover_primary(h, pair_id)

    h.poll(5)
    h.manager.check_failback_timers(now=utcnow() + timedelta(hours=1))
    assert h.pair_state(pair_id) == FailoverState.RECOVERING
    h.apply_failback.assert_not_called()

    assert h.manager.request_manual_failback(pair_id) is True
    assert h.pair_state(pair_id) == FailoverState.NORMAL
    h.apply_failback.assert_called_once()
    assert h.event_types() == [
        EventType.LINK_DOWN,
        EventType.FAILOVER,
        EventType.LINK_UP,
        EventType.FAILBACK,
    ]
