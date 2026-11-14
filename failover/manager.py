from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal
from sqlalchemy.orm import Session

from db.events import log_event
from db.models import EventLevel, EventType, FailbackMode, FailoverPair, FailoverState
from db.models import Interface as InterfaceRow
from drivers.base import DriverError
from failover.state_machine import FailoverStateMachine


class FailoverManager(QObject):
    """Wires PollingService.interface_polled to a FailoverStateMachine per pair.

    Connect PollingService.interface_polled (emitted on every poll, not only on change) to
    handle_interface_state_changed, since the state machine counts consecutive checks:
    polling_service.interface_polled.connect(manager.handle_interface_state_changed)

    Failback (BE16): once a pair's state machine reaches RECOVERING, this class owns the
    hold-down timer / manual-approval policy per pair's failback_mode before calling
    FailoverStateMachine.complete_failback():
    - AUTO: check_failback_timers() must be called periodically (e.g. from a QTimer); a pair
      completes failback once it has stayed RECOVERING for at least hold_down_s seconds.
    - MANUAL: never completes automatically; call request_manual_failback(pair_id) to do so.
    """

    state_changed = Signal(int, str, str)  # pair_id, old_state, new_state

    def __init__(
        self,
        session_factory: Callable[[], Session],
        apply_failover: Callable[[FailoverPair], bool],
        apply_failback: Callable[[FailoverPair], bool],
        fail_threshold: int = 3,
        recover_threshold: int = 3,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._session_factory = session_factory
        self._apply_failover = apply_failover
        self._apply_failback = apply_failback
        self.fail_threshold = fail_threshold
        self.recover_threshold = recover_threshold
        self._machines: dict[int, FailoverStateMachine] = {}
        self._primary_lookup: dict[tuple[int, str], int] = {}
        self._recovering_since: dict[int, datetime] = {}
        self.reload_pairs()

    def reload_pairs(self) -> None:
        """(Re)build state machines from enabled failover_pairs rows in the DB."""
        self._machines.clear()
        self._primary_lookup.clear()
        self._recovering_since.clear()
        with self._session_factory() as session:
            pairs = session.query(FailoverPair).filter_by(enabled=True).all()
            for pair in pairs:
                primary = session.get(InterfaceRow, pair.primary_interface_id)
                if primary is None:
                    continue
                self._machines[pair.id] = FailoverStateMachine(
                    pair_id=pair.id,
                    device_id=pair.device_id,
                    session_factory=self._session_factory,
                    apply_failover=lambda p=pair: self._apply_failover(p),
                    fail_threshold=self.fail_threshold,
                    recover_threshold=self.recover_threshold,
                    initial_state=pair.state,
                )
                self._primary_lookup[(pair.device_id, primary.name)] = pair.id
                if pair.state == FailoverState.RECOVERING:
                    # Restart resets the hold-down clock -- we don't know how long it had
                    # already been stable, so we start counting again from now.
                    self._recovering_since[pair.id] = datetime.now(timezone.utc)

    def handle_interface_state_changed(
        self, device_id: int, interface_name: str, admin_up: bool, oper_up: bool
    ) -> None:
        pair_id = self._primary_lookup.get((device_id, interface_name))
        if pair_id is None:
            return
        machine = self._machines[pair_id]
        old_state = machine.state
        machine.record_primary_health(admin_up and oper_up)
        if machine.state != old_state:
            if machine.state == FailoverState.RECOVERING:
                self._recovering_since[pair_id] = datetime.now(timezone.utc)
            else:
                self._recovering_since.pop(pair_id, None)
            self.state_changed.emit(pair_id, old_state.value, machine.state.value)

    def check_failback_timers(self, now: Optional[datetime] = None) -> None:
        """Call periodically (e.g. from a QTimer) to complete failback for AUTO pairs whose
        hold-down timer has elapsed. MANUAL pairs are never touched here."""
        now = now or datetime.now(timezone.utc)
        for pair_id, machine in list(self._machines.items()):
            if machine.state != FailoverState.RECOVERING:
                continue
            since = self._recovering_since.get(pair_id)
            if since is None:
                continue
            with self._session_factory() as session:
                pair = session.get(FailoverPair, pair_id)
            if pair is None or pair.failback_mode != FailbackMode.AUTO:
                continue
            if (now - since).total_seconds() >= pair.hold_down_s:
                self._complete_failback(pair_id, pair)

    def request_manual_failback(self, pair_id: int) -> bool:
        """Explicit user-requested failback, regardless of failback_mode or hold-down timer."""
        machine = self._machines.get(pair_id)
        if machine is None or machine.state != FailoverState.RECOVERING:
            return False
        with self._session_factory() as session:
            pair = session.get(FailoverPair, pair_id)
        if pair is None:
            return False
        return self._complete_failback(pair_id, pair)

    def _complete_failback(self, pair_id: int, pair: FailoverPair) -> bool:
        machine = self._machines[pair_id]
        try:
            success = self._apply_failback(pair)
        except DriverError as exc:
            self._log_failback_error(pair, f"failback nije uspio: {exc}")
            return False
        if not success:
            self._log_failback_error(pair, "apply_failback je vratio False")
            return False

        old_state = machine.state
        machine.complete_failback()
        self._recovering_since.pop(pair_id, None)
        self.state_changed.emit(pair_id, old_state.value, machine.state.value)
        return True

    def _log_failback_error(self, pair: FailoverPair, message: str) -> None:
        with self._session_factory() as session:
            log_event(
                session,
                type=EventType.CONNECTION_ERROR,
                level=EventLevel.ERROR,
                message=message,
                device_id=pair.device_id,
                interface_id=pair.primary_interface_id,
            )
