from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QObject, Signal
from sqlalchemy.orm import Session

from db.models import FailoverPair
from db.models import Interface as InterfaceRow
from failover.state_machine import FailoverStateMachine


class FailoverManager(QObject):
    """Wires PollingService.interface_state_changed to a FailoverStateMachine per pair.

    Connect PollingService's signal to handle_interface_state_changed to drive this from
    live polling data: polling_service.interface_state_changed.connect(manager.handle_interface_state_changed)
    """

    state_changed = Signal(int, str, str)  # pair_id, old_state, new_state

    def __init__(
        self,
        session_factory: Callable[[], Session],
        apply_failover: Callable[[FailoverPair], bool],
        fail_threshold: int = 3,
        recover_threshold: int = 3,
        parent: QObject | None = None,
    ):
        super().__init__(parent)
        self._session_factory = session_factory
        self._apply_failover = apply_failover
        self.fail_threshold = fail_threshold
        self.recover_threshold = recover_threshold
        self._machines: dict[int, FailoverStateMachine] = {}
        self._primary_lookup: dict[tuple[int, str], int] = {}
        self.reload_pairs()

    def reload_pairs(self) -> None:
        """(Re)build state machines from enabled failover_pairs rows in the DB."""
        self._machines.clear()
        self._primary_lookup.clear()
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
            self.state_changed.emit(pair_id, old_state.value, machine.state.value)
