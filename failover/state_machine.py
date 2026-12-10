from __future__ import annotations

from typing import Callable

from sqlalchemy.orm import Session

from db.events import log_event
from db.models import EventLevel, EventType, FailoverPair, FailoverState, utcnow
from drivers.base import DriverError


def _provjera(n: int) -> str:
    """Broj provjera u genitivu (iza "nakon"): 1-4 -> "provjere", 5+ -> "provjera"."""
    if n % 10 in (1, 2, 3, 4) and not 11 <= n % 100 <= 14:
        return f"{n} provjere"
    return f"{n} provjera"


class FailoverStateMachine:
    """Per-failover-pair state machine: NORMAL -> PRIMARY_DOWN -> FAILED_OVER -> RECOVERING.

    A primary-down verdict requires `fail_threshold` consecutive failed health checks
    (protection against short blips/false alarms). apply_failover (BE15) is only called
    once that verdict is confirmed, and is retried on every subsequent failed check while
    stuck in PRIMARY_DOWN.

    Completing failback (RECOVERING -> NORMAL) is intentionally left to BE16, which owns
    the hold-down timer / manual-approval policy per failover_mode; this class only
    exposes complete_failback() for BE16 to call once it decides the time is right.
    """

    def __init__(
        self,
        pair_id: int,
        device_id: int,
        session_factory: Callable[[], Session],
        apply_failover: Callable[[], bool],
        fail_threshold: int = 3,
        recover_threshold: int = 3,
        initial_state: FailoverState = FailoverState.NORMAL,
    ):
        self.pair_id = pair_id
        self.device_id = device_id
        self._session_factory = session_factory
        self._apply_failover = apply_failover
        self.fail_threshold = fail_threshold
        self.recover_threshold = recover_threshold
        self.state = initial_state
        self._fail_count = 0
        self._recover_count = 0

    def record_primary_health(self, is_up: bool) -> FailoverState:
        handler = {
            FailoverState.NORMAL: self._handle_normal,
            FailoverState.PRIMARY_DOWN: self._handle_primary_down,
            FailoverState.FAILED_OVER: self._handle_failed_over,
            FailoverState.RECOVERING: self._handle_recovering,
        }[self.state]
        handler(is_up)
        return self.state

    def complete_failback(self) -> None:
        """Finalize RECOVERING -> NORMAL. Called by BE16 after its hold-down/manual policy."""
        if self.state != FailoverState.RECOVERING:
            raise ValueError(
                f"complete_failback je moguc samo iz RECOVERING stanja (trenutno: {self.state})"
            )
        self._transition(
            FailoverState.NORMAL,
            EventType.FAILBACK,
            EventLevel.INFO,
            "saobraćaj vraćen na primarni interfejs",
        )

    def _handle_normal(self, is_up: bool) -> None:
        if is_up:
            self._fail_count = 0
            return
        self._fail_count += 1
        if self._fail_count >= self.fail_threshold:
            self._transition(
                FailoverState.PRIMARY_DOWN,
                EventType.LINK_DOWN,
                EventLevel.WARNING,
                f"primarni interfejs potvrđeno dole nakon {_provjera(self._fail_count)}",
            )
            self._attempt_failover()

    def _handle_primary_down(self, is_up: bool) -> None:
        if is_up:
            self._fail_count = 0
            self._transition(
                FailoverState.NORMAL,
                EventType.LINK_UP,
                EventLevel.INFO,
                "primarni se oporavio prije nego je failover završen",
            )
            return
        self._attempt_failover()

    def _attempt_failover(self) -> None:
        try:
            success = self._apply_failover()
        except DriverError as exc:
            self._log_event(EventType.CONNECTION_ERROR, EventLevel.ERROR, f"failover nije uspio: {exc}")
            return
        if success:
            self._fail_count = 0
            self._transition(
                FailoverState.FAILED_OVER,
                EventType.FAILOVER,
                EventLevel.WARNING,
                "saobraćaj prebačen na sekundarni interfejs",
            )
        else:
            self._log_event(
                EventType.CONNECTION_ERROR, EventLevel.ERROR, "apply_failover je vratio False"
            )

    def _handle_failed_over(self, is_up: bool) -> None:
        if not is_up:
            self._recover_count = 0
            return
        self._recover_count += 1
        if self._recover_count >= self.recover_threshold:
            self._transition(
                FailoverState.RECOVERING,
                EventType.LINK_UP,
                EventLevel.INFO,
                f"primarni stabilan tokom {_provjera(self._recover_count)}, spreman za failback",
            )

    def _handle_recovering(self, is_up: bool) -> None:
        if is_up:
            return
        self._recover_count = 0
        self._transition(
            FailoverState.FAILED_OVER,
            EventType.LINK_DOWN,
            EventLevel.WARNING,
            "primarni je opet pao tokom oporavka",
        )

    def _transition(
        self, new_state: FailoverState, event_type: EventType, level: EventLevel, message: str
    ) -> None:
        self.state = new_state
        with self._session_factory() as session:
            pair = session.get(FailoverPair, self.pair_id)
            if pair is not None:
                pair.state = new_state
                pair.state_changed_at = utcnow()
            log_event(
                session,
                type=event_type,
                message=message,
                level=level,
                device_id=self.device_id,
                interface_id=pair.primary_interface_id if pair is not None else None,
            )

    def _log_event(self, event_type: EventType, level: EventLevel, message: str) -> None:
        with self._session_factory() as session:
            pair = session.get(FailoverPair, self.pair_id)
            log_event(
                session,
                type=event_type,
                message=message,
                level=level,
                device_id=self.device_id,
                interface_id=pair.primary_interface_id if pair is not None else None,
            )
