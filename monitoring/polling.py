from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QObject, Signal
from sqlalchemy.orm import Session

from db.models import Interface as InterfaceRow
from db.models import TrafficSample
from drivers.base import Counters, DeviceDriver, DriverError
from drivers.base import Interface as DriverInterface


@dataclass
class _CounterSample:
    ts: float
    rx_bytes: int
    tx_bytes: int


class PollingService(QObject):
    """Periodically polls devices in the background and persists state/traffic to the DB.

    A failure on one device (connect error, timeout, ...) is caught per-device and
    reported via device_unreachable, so it never stops polling of the others.
    """

    interface_state_changed = Signal(int, str, bool, bool)  # device_id, interface, admin_up, oper_up
    traffic_sample = Signal(int, str, float, float)  # device_id, interface, in_bps, out_bps
    device_unreachable = Signal(int, str)  # device_id, error message

    def __init__(
        self,
        session_factory: Callable[[], Session],
        get_driver: Callable[[int], DeviceDriver],
        device_ids: list[int],
        interval: float = 5.0,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._session_factory = session_factory
        self._get_driver = get_driver
        self._device_ids = list(device_ids)
        self.interval = interval
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_counters: dict[tuple[int, str], _CounterSample] = {}
        self._last_states: dict[tuple[int, str], tuple[bool, bool]] = {}

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=self.interval + 5)
            self._thread = None

    def _run(self) -> None:
        while not self._stop_event.is_set():
            self.poll_once()
            self._stop_event.wait(self.interval)

    def poll_once(self) -> None:
        for device_id in self._device_ids:
            try:
                self._poll_device(device_id)
            except DriverError as exc:
                self.device_unreachable.emit(device_id, str(exc))

    def _poll_device(self, device_id: int) -> None:
        driver = self._get_driver(device_id)
        with driver:
            interfaces = driver.get_interfaces()
            counters = driver.get_counters()
        now = time.monotonic()

        with self._session_factory() as session:
            for iface in interfaces:
                self._update_state(session, device_id, iface)
            for counter in counters:
                self._update_traffic(session, device_id, counter, now)
            session.commit()

    def _update_state(self, session: Session, device_id: int, iface: DriverInterface) -> None:
        admin_up = iface.admin_status == "up"
        oper_up = iface.oper_status == "up"
        key = (device_id, iface.name)
        if self._last_states.get(key) == (admin_up, oper_up):
            return
        self._last_states[key] = (admin_up, oper_up)

        row = session.query(InterfaceRow).filter_by(device_id=device_id, name=iface.name).one_or_none()
        if row is not None:
            row.admin_up = admin_up
            row.oper_up = oper_up

        self.interface_state_changed.emit(device_id, iface.name, admin_up, oper_up)

    def _update_traffic(
        self, session: Session, device_id: int, counter: Counters, now: float
    ) -> None:
        key = (device_id, counter.interface)
        previous = self._last_counters.get(key)
        self._last_counters[key] = _CounterSample(now, counter.rx_bytes, counter.tx_bytes)

        in_bps = out_bps = None
        if previous is not None:
            elapsed = now - previous.ts
            counters_advanced = (
                counter.rx_bytes >= previous.rx_bytes and counter.tx_bytes >= previous.tx_bytes
            )
            if elapsed > 0 and counters_advanced:
                in_bps = (counter.rx_bytes - previous.rx_bytes) * 8 / elapsed
                out_bps = (counter.tx_bytes - previous.tx_bytes) * 8 / elapsed

        row = (
            session.query(InterfaceRow)
            .filter_by(device_id=device_id, name=counter.interface)
            .one_or_none()
        )
        if row is not None:
            session.add(
                TrafficSample(
                    interface_id=row.id,
                    in_octets=counter.rx_bytes,
                    out_octets=counter.tx_bytes,
                    in_bps=in_bps,
                    out_bps=out_bps,
                )
            )

        if in_bps is not None:
            self.traffic_sample.emit(device_id, counter.interface, in_bps, out_bps)
