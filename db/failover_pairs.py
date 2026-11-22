from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from db.models import FailbackMode, FailoverPair


def list_failover_pairs(session: Session, device_id: Optional[int] = None) -> list[FailoverPair]:
    """All failover pairs, optionally scoped to one device, for the pairs screen (FE07)."""
    query = session.query(FailoverPair)
    if device_id is not None:
        query = query.filter_by(device_id=device_id)
    return query.order_by(FailoverPair.id).all()


def _validate_pair_fields(
    primary_interface_id: int,
    secondary_interface_id: int,
    destination_network: Optional[str],
    next_hop: Optional[str],
) -> None:
    if primary_interface_id == secondary_interface_id:
        raise ValueError("Primarni i sekundarni interfejs ne mogu biti isti.")
    if bool(destination_network) != bool(next_hop):
        raise ValueError(
            "Odredišna mreža i next-hop za floating rutu moraju biti popunjeni zajedno, ili oba prazna."
        )


def create_failover_pair(
    session: Session,
    *,
    device_id: int,
    primary_interface_id: int,
    secondary_interface_id: int,
    failback_mode: FailbackMode = FailbackMode.AUTO,
    hold_down_s: int = 30,
    destination_network: Optional[str] = None,
    next_hop: Optional[str] = None,
) -> FailoverPair:
    """Create a failover pair from the FE07 screen. BE14 picks it up on its next
    reload_pairs() call. destination_network/next_hop configure the floating static
    route NetconfDriver.apply_failover/apply_failback switches (BE15/FE08)."""
    _validate_pair_fields(primary_interface_id, secondary_interface_id, destination_network, next_hop)
    pair = FailoverPair(
        device_id=device_id,
        primary_interface_id=primary_interface_id,
        secondary_interface_id=secondary_interface_id,
        failback_mode=failback_mode,
        hold_down_s=hold_down_s,
        destination_network=destination_network,
        next_hop=next_hop,
    )
    session.add(pair)
    session.commit()
    return pair


def update_failover_pair(
    session: Session,
    pair_id: int,
    *,
    device_id: int,
    primary_interface_id: int,
    secondary_interface_id: int,
    failback_mode: FailbackMode,
    hold_down_s: int,
    destination_network: Optional[str] = None,
    next_hop: Optional[str] = None,
) -> FailoverPair:
    """Update an existing failover pair from the FE07 screen."""
    _validate_pair_fields(primary_interface_id, secondary_interface_id, destination_network, next_hop)
    pair = session.get(FailoverPair, pair_id)
    if pair is None:
        raise ValueError(f"Failover par sa id={pair_id} ne postoji")
    pair.device_id = device_id
    pair.primary_interface_id = primary_interface_id
    pair.secondary_interface_id = secondary_interface_id
    pair.failback_mode = failback_mode
    pair.hold_down_s = hold_down_s
    pair.destination_network = destination_network
    pair.next_hop = next_hop
    session.commit()
    return pair


def delete_failover_pair(session: Session, pair_id: int) -> bool:
    pair = session.get(FailoverPair, pair_id)
    if pair is None:
        return False
    session.delete(pair)
    session.commit()
    return True
