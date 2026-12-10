from __future__ import annotations

import time
from pathlib import Path
from unittest.mock import patch

import pytest

from db.credentials import set_device_credentials
from db.engine import make_engine, make_session_factory
from db.models import Device, TrafficSample
from drivers.base import Counters, DriverConnectionError, Interface
from monitoring.polling import PollingService

MASTER_PASSWORD = "master-lozinka"


@pytest.fixture
def engine(tmp_path: Path):
    return make_engine(tmp_path / "emonitoring.db")


def _seed_device(engine, host="10.0.0.1") -> int:
    Session = make_session_factory(engine)
    with Session() as session:
        device = Device(host=host)
        session.add(device)
        session.commit()
        set_device_credentials(session, device.id, "admin", "cisco", MASTER_PASSWORD)
        return device.id


def _make_service(engine, device_ids, interval: float = 5.0) -> PollingService:
    return PollingService(
        session_factory=make_session_factory(engine),
        device_ids=device_ids,
        master_password=MASTER_PASSWORD,
        interval=interval,
    )


def test_poll_once_computes_bps_from_counter_delta(engine):
    device_id = _seed_device(engine)
    service = _make_service(engine, [device_id])

    traffic_events = []
    service.traffic_sample.connect(lambda *args: traffic_events.append(args))

    first_call = (
        [Interface(name="GigabitEthernet1", admin_status="up", oper_status="up")],
        [Counters(interface="GigabitEthernet1", rx_bytes=1000, tx_bytes=2000, rx_packets=1, tx_packets=1)],
    )
    with patch("monitoring.polling.enumerate_interfaces", return_value=first_call), patch(
        "monitoring.polling.time.monotonic", side_effect=[100.0]
    ):
        service.poll_once()
    assert traffic_events == []  # nema prethodnog uzorka, jos se ne moze racunati bps

    second_call = (
        [Interface(name="GigabitEthernet1", admin_status="up", oper_status="up")],
        [Counters(interface="GigabitEthernet1", rx_bytes=1625, tx_bytes=3250, rx_packets=2, tx_packets=2)],
    )
    with patch("monitoring.polling.enumerate_interfaces", return_value=second_call), patch(
        "monitoring.polling.time.monotonic", side_effect=[105.0]
    ):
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
    device_id = _seed_device(engine)
    service = _make_service(engine, [device_id])

    iface = [Interface(name="GigabitEthernet1", admin_status="up", oper_status="up")]
    with patch(
        "monitoring.polling.enumerate_interfaces",
        return_value=(iface, [Counters(interface="GigabitEthernet1", rx_bytes=5000, tx_bytes=5000, rx_packets=1, tx_packets=1)]),
    ), patch("monitoring.polling.time.monotonic", side_effect=[100.0]):
        service.poll_once()

    traffic_events = []
    service.traffic_sample.connect(lambda *args: traffic_events.append(args))

    with patch(
        "monitoring.polling.enumerate_interfaces",
        return_value=(iface, [Counters(interface="GigabitEthernet1", rx_bytes=10, tx_bytes=10, rx_packets=0, tx_packets=0)]),
    ), patch("monitoring.polling.time.monotonic", side_effect=[105.0]):
        service.poll_once()  # ne smije puknuti na negativnoj razlici brojaca (reset uredjaja)

    assert traffic_events == []


def test_interface_state_change_signal_fires_only_once(engine):
    device_id = _seed_device(engine)
    service = _make_service(engine, [device_id])

    state_events = []
    service.interface_state_changed.connect(lambda *args: state_events.append(args))

    call = (
        [Interface(name="GigabitEthernet1", admin_status="up", oper_status="up")],
        [],
    )
    with patch("monitoring.polling.enumerate_interfaces", return_value=call), patch(
        "monitoring.polling.time.monotonic", side_effect=[100.0, 105.0]
    ):
        service.poll_once()
        service.poll_once()

    assert len(state_events) == 1
    assert state_events[0] == (device_id, "GigabitEthernet1", True, True)


def test_device_reachable_signal_fires_on_successful_poll(engine):
    device_id = _seed_device(engine)
    service = _make_service(engine, [device_id])

    reachable_events = []
    service.device_reachable.connect(reachable_events.append)

    call = ([Interface(name="GigabitEthernet1", admin_status="up", oper_status="up")], [])
    with patch("monitoring.polling.enumerate_interfaces", return_value=call), patch(
        "monitoring.polling.time.monotonic", side_effect=[100.0]
    ):
        service.poll_once()

    assert reachable_events == [device_id]


def test_device_reachable_signal_not_emitted_when_unreachable(engine):
    device_id = _seed_device(engine)
    service = _make_service(engine, [device_id])

    reachable_events = []
    service.device_reachable.connect(reachable_events.append)

    with patch(
        "monitoring.polling.enumerate_interfaces", side_effect=DriverConnectionError("SSH: nedostupan")
    ):
        service.poll_once()

    assert reachable_events == []


def test_unreachable_device_does_not_stop_polling_of_others(engine):
    device_a = _seed_device(engine, host="10.0.0.1")
    device_b = _seed_device(engine, host="10.0.0.2")
    service = _make_service(engine, [device_a, device_b])

    unreachable_events = []
    state_events = []
    service.device_unreachable.connect(lambda *args: unreachable_events.append(args))
    service.interface_state_changed.connect(lambda *args: state_events.append(args))

    healthy_call = (
        [Interface(name="Gi1", admin_status="up", oper_status="up")],
        [],
    )

    def fake_enumerate(host, **kwargs):
        if host == "10.0.0.1":
            raise DriverConnectionError("SSH: nedostupan")
        return healthy_call

    with patch("monitoring.polling.enumerate_interfaces", side_effect=fake_enumerate), patch(
        "monitoring.polling.time.monotonic", side_effect=[100.0]
    ):
        service.poll_once()

    assert len(unreachable_events) == 1
    assert unreachable_events[0][0] == device_a
    assert len(state_events) == 1
    assert state_events[0][0] == device_b


def test_device_without_saved_credentials_reported_as_unreachable(engine):
    Session = make_session_factory(engine)
    with Session() as session:
        device = Device(host="10.0.0.9")
        session.add(device)
        session.commit()
        device_id = device.id

    service = _make_service(engine, [device_id])

    unreachable_events = []
    service.device_unreachable.connect(lambda *args: unreachable_events.append(args))

    with patch("monitoring.polling.enumerate_interfaces") as mock_enumerate:
        service.poll_once()

    mock_enumerate.assert_not_called()
    assert len(unreachable_events) == 1
    assert unreachable_events[0][0] == device_id


def test_start_stop_runs_poll_once_periodically(engine):
    device_id = _seed_device(engine)
    service = _make_service(engine, [device_id], interval=0.05)

    with patch.object(service, "poll_once", wraps=service.poll_once) as poll_spy, patch(
        "monitoring.polling.enumerate_interfaces", return_value=([], [])
    ):
        service.start()
        time.sleep(0.3)
        service.stop()

    assert poll_spy.call_count >= 2


def test_interface_polled_is_emitted_on_every_poll_even_without_change(engine):
    """FailoverManager broji uzastopne provjere, pa mu treba signal na svakom pollu (BE19)."""
    device_id = _seed_device(engine)
    service = _make_service(engine, [device_id])

    changed, polled = [], []
    service.interface_state_changed.connect(lambda *args: changed.append(args))
    service.interface_polled.connect(lambda *args: polled.append(args))

    result = (
        [Interface(name="GigabitEthernet1", admin_status="up", oper_status="down")],
        [Counters(interface="GigabitEthernet1", rx_bytes=0, tx_bytes=0, rx_packets=0, tx_packets=0)],
    )
    with patch("monitoring.polling.enumerate_interfaces", return_value=result):
        for _ in range(3):
            service.poll_once()

    assert changed == [(device_id, "GigabitEthernet1", True, False)]
    assert polled == [(device_id, "GigabitEthernet1", True, False)] * 3


def test_unexpected_exception_does_not_stop_polling_other_devices(engine):
    """Regresija (GNS3 test 3.4): neočekivana greška na jednom uređaju (ne DriverError)
    ne smije ugasiti polling nit; uređaj se prijavi nedostupnim, ostali se pollaju."""
    first = _seed_device(engine, host="10.0.0.1")
    second = _seed_device(engine, host="10.0.0.2")
    service = _make_service(engine, [first, second])
    unreachable, reachable = [], []
    service.device_unreachable.connect(lambda d, msg: unreachable.append((d, msg)))
    service.device_reachable.connect(reachable.append)

    def fake_enumerate(host, **_kwargs):
        if host == "10.0.0.1":
            raise RuntimeError("ncclient timed out while waiting for an rpc reply.")
        return [Interface(name="Gi1", admin_status="up", oper_status="up")], []

    with patch("monitoring.polling.enumerate_interfaces", side_effect=fake_enumerate):
        service.poll_once()

    assert unreachable and unreachable[0][0] == first
    assert "neočekivana greška" in unreachable[0][1]
    assert reachable == [second]
