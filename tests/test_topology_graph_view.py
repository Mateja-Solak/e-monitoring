from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from db.devices import create_device
from db.engine import make_engine, make_session_factory
from db.links import save_links
from db.models import FailoverPair, FailoverState
from db.models import Interface as InterfaceRow
from db.models import TrafficSample
from drivers.base import Neighbor
from ui.topology_graph_view import (
    DOWN_COLOR,
    FAILOVER_ACTIVE_COLOR,
    UP_COLOR,
    TopologyGraphWidget,
)


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    yield instance


@pytest.fixture
def session_factory(tmp_path: Path):
    engine = make_engine(tmp_path / "emonitoring.db")
    return make_session_factory(engine)


def _seed_linked_devices(session_factory):
    with session_factory() as session:
        from db.interfaces import save_interfaces
        from drivers.base import Interface

        r1 = create_device(session, host="10.0.0.1", hostname="R1")
        r2 = create_device(session, host="10.0.0.2", hostname="R2")
        save_interfaces(
            session, r1.id, [Interface(name="Gi1", admin_status="up", oper_status="up")]
        )
        save_interfaces(
            session, r2.id, [Interface(name="Gi2", admin_status="up", oper_status="up")]
        )
        save_links(
            session,
            r1.id,
            [
                Neighbor(
                    local_interface="Gi1",
                    remote_hostname="R2",
                    remote_interface="Gi2",
                    protocol="lldp",
                )
            ],
        )
        return r1.id, r2.id


def test_empty_topology_shows_placeholder_status(app, session_factory):
    widget = TopologyGraphWidget()

    with session_factory() as session:
        widget.load_topology(session)

    assert widget.node_count() == 0
    assert "Nema podataka" in widget.status_label.text()


def test_load_topology_creates_one_node_per_device(app, session_factory):
    with session_factory() as session:
        create_device(session, host="10.0.0.1", hostname="R1")
        create_device(session, host="10.0.0.2", hostname="R2")

    widget = TopologyGraphWidget()
    with session_factory() as session:
        widget.load_topology(session)

    assert widget.node_count() == 2
    assert "Uređaja: 2" in widget.status_label.text()
    assert "Linkova: 0" in widget.status_label.text()


def test_load_topology_counts_links_between_devices(app, session_factory):
    _seed_linked_devices(session_factory)

    widget = TopologyGraphWidget()
    with session_factory() as session:
        widget.load_topology(session)

    assert widget.node_count() == 2
    assert "Linkova: 1" in widget.status_label.text()


def test_clicking_a_node_emits_device_selected(app, session_factory):
    r1_id, _r2_id = _seed_linked_devices(session_factory)

    widget = TopologyGraphWidget()
    with session_factory() as session:
        widget.load_topology(session)

    received = []
    widget.deviceSelected.connect(received.append)

    node = widget._nodes[r1_id]
    node.clicked.emit(node.device_id)

    assert received == [r1_id]


def test_rediscover_button_emits_signal(app, session_factory):
    widget = TopologyGraphWidget()

    received = []
    widget.rediscoverRequested.connect(lambda: received.append(True))
    widget.rediscover_button.click()

    assert received == [True]


def test_single_device_topology_renders_without_layout_errors(app, session_factory):
    with session_factory() as session:
        create_device(session, host="10.0.0.1", hostname="R1")

    widget = TopologyGraphWidget()
    with session_factory() as session:
        widget.load_topology(session)

    assert widget.node_count() == 1


def test_link_with_both_interfaces_up_is_colored_green(app, session_factory):
    _seed_linked_devices(session_factory)

    widget = TopologyGraphWidget()
    with session_factory() as session:
        widget.load_topology(session)

    link_id = next(iter(widget._edges))
    assert widget._edges[link_id]._current_color.name() == UP_COLOR.name()


def test_live_update_turns_edge_red_without_rebuilding_scene(app, session_factory):
    r1_id, _r2_id = _seed_linked_devices(session_factory)

    widget = TopologyGraphWidget()
    with session_factory() as session:
        widget.load_topology(session)

    link_id = next(iter(widget._edges))
    node_before = widget._nodes[r1_id]
    edge_before = widget._edges[link_id]

    with session_factory() as session:
        iface = session.query(InterfaceRow).filter_by(device_id=r1_id, name="Gi1").one()
        iface.oper_up = False
        session.commit()
        widget.update_live_state(session)

    assert widget._edges[link_id]._current_color.name() == DOWN_COLOR.name()
    # update_live_state must refresh in place, not rebuild the scene.
    assert widget._nodes[r1_id] is node_before
    assert widget._edges[link_id] is edge_before


def test_live_update_shows_traffic_label_from_latest_sample(app, session_factory):
    r1_id, _r2_id = _seed_linked_devices(session_factory)

    widget = TopologyGraphWidget()
    with session_factory() as session:
        widget.load_topology(session)

    link_id = next(iter(widget._edges))

    with session_factory() as session:
        iface = session.query(InterfaceRow).filter_by(device_id=r1_id, name="Gi1").one()
        session.add(
            TrafficSample(
                interface_id=iface.id,
                in_octets=1000,
                out_octets=2000,
                in_bps=1_000_000.0,
                out_bps=2_000_000.0,
            )
        )
        session.commit()
        widget.update_live_state(session)

    text = widget._edges[link_id]._current_traffic_text
    assert "1.0" in text
    assert "2.0" in text


def test_live_update_colors_edge_orange_for_active_failover_secondary(app, session_factory):
    r1_id, r2_id = _seed_linked_devices(session_factory)

    widget = TopologyGraphWidget()
    with session_factory() as session:
        widget.load_topology(session)

    link_id = next(iter(widget._edges))

    with session_factory() as session:
        iface_a = session.query(InterfaceRow).filter_by(device_id=r1_id, name="Gi1").one()
        iface_b = session.query(InterfaceRow).filter_by(device_id=r2_id, name="Gi2").one()
        session.add(
            FailoverPair(
                device_id=r1_id,
                primary_interface_id=iface_a.id,
                secondary_interface_id=iface_b.id,
                state=FailoverState.FAILED_OVER,
            )
        )
        session.commit()
        widget.update_live_state(session)

    assert widget._edges[link_id]._current_color.name() == FAILOVER_ACTIVE_COLOR.name()
