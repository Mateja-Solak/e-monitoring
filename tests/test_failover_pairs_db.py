from __future__ import annotations

from pathlib import Path

import pytest

from db.engine import make_engine, make_session_factory
from db.failover_pairs import (
    create_failover_pair,
    delete_failover_pair,
    list_failover_pairs,
    update_failover_pair,
)
from db.models import Device, FailbackMode, Interface


@pytest.fixture
def session_factory(tmp_path: Path):
    engine = make_engine(tmp_path / "emonitoring.db")
    return make_session_factory(engine)


def _seed_device_with_interfaces(session_factory) -> tuple[int, int, int]:
    with session_factory() as session:
        device = Device(host="10.0.0.1", hostname="R1")
        primary = Interface(name="GigabitEthernet1")
        secondary = Interface(name="GigabitEthernet2")
        device.interfaces.extend([primary, secondary])
        session.add(device)
        session.commit()
        return device.id, primary.id, secondary.id


def test_create_failover_pair_persists_fields(session_factory):
    device_id, primary_id, secondary_id = _seed_device_with_interfaces(session_factory)

    with session_factory() as session:
        pair = create_failover_pair(
            session,
            device_id=device_id,
            primary_interface_id=primary_id,
            secondary_interface_id=secondary_id,
            failback_mode=FailbackMode.MANUAL,
            hold_down_s=45,
        )
        pair_id = pair.id

    with session_factory() as session:
        [pair] = list_failover_pairs(session)
        assert pair.id == pair_id
        assert pair.device_id == device_id
        assert pair.primary_interface_id == primary_id
        assert pair.secondary_interface_id == secondary_id
        assert pair.failback_mode == FailbackMode.MANUAL
        assert pair.hold_down_s == 45


def test_create_failover_pair_same_interface_raises(session_factory):
    device_id, primary_id, _secondary_id = _seed_device_with_interfaces(session_factory)

    with session_factory() as session:
        with pytest.raises(ValueError):
            create_failover_pair(
                session,
                device_id=device_id,
                primary_interface_id=primary_id,
                secondary_interface_id=primary_id,
            )
        assert list_failover_pairs(session) == []


def test_list_failover_pairs_can_be_scoped_to_device(session_factory):
    device_id, primary_id, secondary_id = _seed_device_with_interfaces(session_factory)

    with session_factory() as session:
        other_device = Device(host="10.0.0.2", hostname="R2")
        session.add(other_device)
        session.commit()

    with session_factory() as session:
        create_failover_pair(
            session,
            device_id=device_id,
            primary_interface_id=primary_id,
            secondary_interface_id=secondary_id,
        )

    with session_factory() as session:
        assert len(list_failover_pairs(session, device_id=device_id)) == 1
        assert list_failover_pairs(session, device_id=other_device.id) == []


def test_update_failover_pair_changes_fields(session_factory):
    device_id, primary_id, secondary_id = _seed_device_with_interfaces(session_factory)

    with session_factory() as session:
        pair = create_failover_pair(
            session,
            device_id=device_id,
            primary_interface_id=primary_id,
            secondary_interface_id=secondary_id,
        )
        pair_id = pair.id

    with session_factory() as session:
        update_failover_pair(
            session,
            pair_id,
            device_id=device_id,
            primary_interface_id=primary_id,
            secondary_interface_id=secondary_id,
            failback_mode=FailbackMode.MANUAL,
            hold_down_s=90,
        )

    with session_factory() as session:
        [pair] = list_failover_pairs(session)
        assert pair.failback_mode == FailbackMode.MANUAL
        assert pair.hold_down_s == 90


def test_update_failover_pair_same_interface_raises(session_factory):
    device_id, primary_id, secondary_id = _seed_device_with_interfaces(session_factory)

    with session_factory() as session:
        pair = create_failover_pair(
            session,
            device_id=device_id,
            primary_interface_id=primary_id,
            secondary_interface_id=secondary_id,
        )
        pair_id = pair.id

    with session_factory() as session:
        with pytest.raises(ValueError):
            update_failover_pair(
                session,
                pair_id,
                device_id=device_id,
                primary_interface_id=primary_id,
                secondary_interface_id=primary_id,
                failback_mode=FailbackMode.AUTO,
                hold_down_s=30,
            )


def test_update_failover_pair_missing_raises(session_factory):
    device_id, primary_id, secondary_id = _seed_device_with_interfaces(session_factory)

    with session_factory() as session:
        with pytest.raises(ValueError):
            update_failover_pair(
                session,
                999,
                device_id=device_id,
                primary_interface_id=primary_id,
                secondary_interface_id=secondary_id,
                failback_mode=FailbackMode.AUTO,
                hold_down_s=30,
            )


def test_delete_failover_pair_removes_row(session_factory):
    device_id, primary_id, secondary_id = _seed_device_with_interfaces(session_factory)

    with session_factory() as session:
        pair = create_failover_pair(
            session,
            device_id=device_id,
            primary_interface_id=primary_id,
            secondary_interface_id=secondary_id,
        )
        pair_id = pair.id

    with session_factory() as session:
        assert delete_failover_pair(session, pair_id) is True
        assert list_failover_pairs(session) == []


def test_delete_failover_pair_missing_returns_false(session_factory):
    with session_factory() as session:
        assert delete_failover_pair(session, 999) is False


def test_create_failover_pair_persists_route_config(session_factory):
    device_id, primary_id, secondary_id = _seed_device_with_interfaces(session_factory)

    with session_factory() as session:
        pair = create_failover_pair(
            session,
            device_id=device_id,
            primary_interface_id=primary_id,
            secondary_interface_id=secondary_id,
            destination_network="172.16.2.0/24",
            next_hop="10.0.13.2",
        )
        pair_id = pair.id

    with session_factory() as session:
        [pair] = list_failover_pairs(session)
        assert pair.id == pair_id
        assert pair.destination_network == "172.16.2.0/24"
        assert pair.next_hop == "10.0.13.2"


def test_create_failover_pair_route_fields_must_be_set_together(session_factory):
    device_id, primary_id, secondary_id = _seed_device_with_interfaces(session_factory)

    with session_factory() as session:
        with pytest.raises(ValueError):
            create_failover_pair(
                session,
                device_id=device_id,
                primary_interface_id=primary_id,
                secondary_interface_id=secondary_id,
                destination_network="172.16.2.0/24",
                next_hop=None,
            )
        assert list_failover_pairs(session) == []


def test_create_failover_pair_without_route_config_leaves_fields_none(session_factory):
    device_id, primary_id, secondary_id = _seed_device_with_interfaces(session_factory)

    with session_factory() as session:
        pair = create_failover_pair(
            session,
            device_id=device_id,
            primary_interface_id=primary_id,
            secondary_interface_id=secondary_id,
        )
        assert pair.destination_network is None
        assert pair.next_hop is None
