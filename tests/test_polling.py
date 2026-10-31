from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import patch

import pytest

from db.engine import make_engine, make_session_factory
from db.models import Device, Interface as InterfaceRow, TrafficSample
from drivers.base import (
    Counters,
    DeviceDriver,
    DeviceFacts,
    DriverConnectionError,
    Interface,
    Neighbor,
)
from monitoring.polling import PollingService


class StubDriver(DeviceDriver):
    """Minimal DeviceDriver for polling tests: returns fixed interfaces/counters."""

    def __init__(self, interfaces, counters, fail_on_connect=False):
        super().__init__(host="stub", username="u", password="p")
        self._interfaces = interfaces
        self._counters = counters
        self.fail_on_connect = fail_on_connect

    def connect(self):
        if self.fail_on_connect:
            raise DriverConnectionError("StubDriver: simulated failure")

    def disconnect(self):
        pass

    def get_facts(self) -> DeviceFacts:
        raise NotImplementedError

    def get_interfaces(self):
        return self._interfaces

    def get_neighbors(self):
        return []

    def get_counters(self):
        return self._counters

    def apply_failover(self, target_interface):
        return True

    def apply_failback(self, target_interface):
        return True


@pytest.fixture
def engine(tmp_path: Path):
    return make_engine(tmp_path / "emonitoring.db")


def _seed_device_with_interface(engine, name="GigabitEthernet1") -> int:
    Session = make_session_factory(engine)
    with Session() as session:
        device = Device(host="10.0.0.1")
        device.interfaces.append(InterfaceRow(name=name))
        session.add(device)
        session.commit()
        return device.id


def _make_service(engine, drivers: dict[int, DeviceDriver], interval: float = 5.0) -> PollingService:
    return PollingService(
        session_factory=make_session_factory(engine),
        get_driver=lambda device_id: drivers[device_id],
        device_ids=list(drivers.keys()),
        interval=interval,
    )


def test_poll_once_computes_bps_from_counter_delta(engine):
    device_id = _seed_device_with_interface(engine)
    driver = StubDriver(
        interfaces=[Interface(name="GigabitEthernet1", admin_status="up", oper_status="up")],
        counters=[Counters(interface="GigabitEthernet1", rx_bytes=1000, tx_bytes=2000, rx_packets=1, tx_packets=1)],
    )
    service = _make_service(engine, {device_id: driver})

    traffic_events = []
    service.traffic_sample.connect(lambda *args: traffic_events.append(args))

    with patch("monitoring.polling.time.monotonic", side_effect=[100.0]):
        service.poll_once()
    assert traffic_events == []  # nema prethodnog uzorka, jos se ne moze racunati bps

    driver._counters = [
        Counters(interface="GigabitEthernet1", rx_bytes=1625, tx_bytes=3250, rx_packets=2, tx_packets=2)
    ]
    with patch("monitoring.polling.time.monotonic", side_effect=[105.0]):
        service.poll_once()

    assert len(traffic_events) == 1
    dev_id, iface_name, in_bps, out_bps = traffic_events[0]
    assert (dev_id, iface_name) == (device_id, "GigabitEthernet1")
    assert in_bps == pytest.approx(1000.0)  # (1625-1000)*8/5
    assert out_bps == pytest.approx(2000.0)  # (3250-2000)*8/5

    Session = make_session_factory(engine)
    with Session() as session:
        samples = session.query(TrafficSample).order_by(TrafficSample.id).all()
    assert len(samples) == 2
    assert samples[0].in_bps is None  # prvi uzorak nema prethodnu vrijednost
    assert samples[1].in_bps == pytest.approx(1000.0)


def test_counter_reset_does_not_crash_and_skips_bps(engine):
    device_id = _seed_device_with_interface(engine)
    driver = StubDriver(
        interfaces=[Interface(name="GigabitEthernet1", admin_status="up", oper_status="up")],
        counters=[Counters(interface="GigabitEthernet1", rx_bytes=5000, tx_bytes=5000, rx_packets=1, tx_packets=1)],
    )
    service = _make_service(engine, {device_id: driver})

    with patch("monitoring.polling.time.monotonic", side_effect=[100.0]):
        service.poll_once()

    driver._counters = [
        Counters(interface="GigabitEthernet1", rx_bytes=10, tx_bytes=10, rx_packets=0, tx_packets=0)
    ]
    traffic_events = []
    service.traffic_sample.connect(lambda *args: traffic_events.append(args))

    with patch("monitoring.polling.time.monotonic", side_effect=[105.0]):
        service.poll_once()  # ne smije puknuti na negativnoj razlici brojaca

    assert traffic_events == []


def test_interface_state_change_signal_fires_only_once(engine):
    device_id = _seed_device_with_interface(engine)
    driver = StubDriver(
        interfaces=[Interface(name="GigabitEthernet1", admin_status="up", oper_status="up")],
        counters=[],
    )
    service = _make_service(engine, {device_id: driver})

    state_events = []
    service.interface_state_changed.connect(lambda *args: state_events.append(args))

    with patch("monitoring.polling.time.monotonic", side_effect=[100.0, 105.0]):
        service.poll_once()
        service.poll_once()

    assert len(state_events) == 1
    assert state_events[0] == (device_id, "GigabitEthernet1", True, True)

    Session = make_session_factory(engine)
    with Session() as session:
        row = session.query(InterfaceRow).filter_by(device_id=device_id).one()
        assert row.admin_up is True
        assert row.oper_up is True


def test_unreachable_device_does_not_stop_polling_of_others(engine):
    Session = make_session_factory(engine)
    with Session() as session:
        d1 = Device(host="10.0.0.1")
        d1.interfaces.append(InterfaceRow(name="Gi1"))
        d2 = Device(host="10.0.0.2")
        d2.interfaces.append(InterfaceRow(name="Gi1"))
        session.add_all([d1, d2])
        session.commit()
        device_a, device_b = d1.id, d2.id

    broken_driver = StubDriver(interfaces=[], counters=[], fail_on_connect=True)
    healthy_driver = StubDriver(
        interfaces=[Interface(name="Gi1", admin_status="up", oper_status="up")],
        counters=[],
    )
    service = _make_service(engine, {device_a: broken_driver, device_b: healthy_driver})

    unreachable_events = []
    state_events = []
    service.device_unreachable.connect(lambda *args: unreachable_events.append(args))
    service.interface_state_changed.connect(lambda *args: state_events.append(args))

    with patch("monitoring.polling.time.monotonic", side_effect=[100.0]):
        service.poll_once()

    assert len(unreachable_events) == 1
    assert unreachable_events[0][0] == device_a
    assert len(state_events) == 1
    assert state_events[0][0] == device_b


def test_start_stop_runs_poll_once_periodically(engine):
    device_id = _seed_device_with_interface(engine)
    driver = StubDriver(interfaces=[], counters=[])
    service = _make_service(engine, {device_id: driver}, interval=0.05)

    with patch.object(service, "poll_once", wraps=service.poll_once) as poll_spy:
        service.start()
        time.sleep(0.3)
        service.stop()

    assert poll_spy.call_count >= 2
