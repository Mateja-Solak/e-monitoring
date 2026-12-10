from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QObject, Signal
from sqlalchemy.orm import Session

from db.credentials import MasterPasswordError, get_device_credentials
from db.interfaces import save_interfaces
from db.models import Device
from db.models import Interface as InterfaceRow
from db.models import TrafficSample
from drivers.base import Counters, DriverError
from drivers.interfaces import enumerate_interfaces


@dataclass
class _CounterSample:
    ts: float
    rx_bytes: int
    tx_bytes: int


class PollingService(QObject):
    """Periodically polls devices in the background and persists state/traffic to the DB.

    Reads interfaces/counters via drivers.interfaces.enumerate_interfaces (BE10, NETCONF
    with SSH fallback) using credentials resolved through db.credentials (BE09). A failure
    on one device (bad/missing credentials, connect error, timeout, ...) is caught
    per-device and reported via device_unreachable, so it never stops polling of the others.
    """

    interface_state_changed = Signal(int, str, bool, bool)  # device_id, interface, admin_up, oper_up
    # Emitted for every interface on EVERY successful poll (not only on change), so that
    # FailoverManager can count consecutive health checks (fail/recover thresholds, BE14).
    interface_polled = Signal(int, str, bool, bool)  # device_id, interface, admin_up, oper_up
    traffic_sample = Signal(int, str, float, float)  # device_id, interface, in_bps, out_bps
    device_unreachable = Signal(int, str)  # device_id, error message
    device_reachable = Signal(int)  # device_id, emitted after each successful poll (FE04 status)

    def __init__(
        self,
        session_factory: Callable[[], Session],
        device_ids: list[int],
        master_password: str,
        interval: float = 5.0,
        timeout: int = 10,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._session_factory = session_factory
        self._device_ids = list(device_ids)
        self._master_password = master_password
        self.interval = interval
        self.timeout = timeout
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
            if self._stop_event.is_set():
                return
            try:
                self._poll_device(device_id)
            except (DriverError, MasterPasswordError) as exc:
                self.device_unreachable.emit(device_id, str(exc))
            except Exception as exc:  # noqa: BLE001
                # Neočekivana greška (npr. iz ncclient/paramiko/SQLAlchemy) ne smije ugasiti
                # polling nit: jedan uređaj se prijavi kao nedostupan, ostali se pollaju dalje.
                self.device_unreachable.emit(device_id, f"neočekivana greška: {exc}")

    def _poll_device(self, device_id: int) -> None:
        with self._session_factory() as session:
            device = session.get(Device, device_id)
            if device is None:
                raise DriverError(f"uređaj {device_id} ne postoji u bazi")

            credentials = get_device_credentials(session, device_id, self._master_password)
            if credentials is None:
                raise DriverError(f"nema sačuvanih kredencijala za uređaj {device_id}")
            username, password = credentials

            interfaces, counters = enumerate_interfaces(
                host=device.host,
                username=username,
                password=password,
                timeout=self.timeout,
                netconf_port=device.netconf_port,
                ssh_port=device.ssh_port,
            )

            saved_rows = {row.name: row for row in save_interfaces(session, device_id, interfaces)}

            now = time.monotonic()
            for iface in interfaces:
                self._emit_state_if_changed(device_id, iface)
                self.interface_polled.emit(
                    device_id, iface.name, iface.admin_status == "up", iface.oper_status == "up"
                )
            for counter in counters:
                self._update_traffic(session, device_id, counter, now, saved_rows)
            session.commit()
        self.device_reachable.emit(device_id)

    def _emit_state_if_changed(self, device_id: int, iface) -> None:
        admin_up = iface.admin_status == "up"
        oper_up = iface.oper_status == "up"
        key = (device_id, iface.name)
        if self._last_states.get(key) == (admin_up, oper_up):
            return
        self._last_states[key] = (admin_up, oper_up)
        self.interface_state_changed.emit(device_id, iface.name, admin_up, oper_up)

    def _update_traffic(
        self,
        session: Session,
        device_id: int,
        counter: Counters,
        now: float,
        saved_rows: dict[str, InterfaceRow],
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

        row = saved_rows.get(counter.interface)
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
