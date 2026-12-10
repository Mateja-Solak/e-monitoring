from __future__ import annotations

import math
from typing import Optional

import networkx as nx
from PySide6.QtCore import Qt, QRectF, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPainter, QPen, QTransform
from PySide6.QtWidgets import (
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsObject,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.orm import Session

from db.devices import list_devices
from db.interfaces import latest_traffic_sample
from db.links import list_all_links
from db.models import FailoverPair, FailoverState
from db.models import Interface as InterfaceRow
from ui.theme import COLORS

NODE_RADIUS = 24
LAYOUT_SCALE = 220.0
MAX_FIT_SCALE = 1.2
MIN_NODE_SPACING_PX = 110
LABEL_BELOW_PX = 30  # visina naziva ispod čvora

UP_COLOR = QColor(COLORS["success"])
DOWN_COLOR = QColor(COLORS["danger"])
FAILOVER_ACTIVE_COLOR = QColor(COLORS["orange"])
UNKNOWN_COLOR = QColor(COLORS["unknown"])

NODE_FILL = QColor(COLORS["accent"])
NODE_BORDER = QColor("#a9c4fa")
LABEL_COLOR = QColor(COLORS["text_strong"])
PORT_LABEL_COLOR = QColor(COLORS["text_muted"])
TRAFFIC_LABEL_COLOR = QColor(COLORS["warning"])


def _short_ifname(name: str) -> str:
    """"GigabitEthernet2" -> "Gi2", da oznake na ivicama ne prekrivaju graf."""
    for long, short in (("GigabitEthernet", "Gi"), ("FastEthernet", "Fa"), ("TenGigabitEthernet", "Te"),
                        ("Ethernet", "Eth")):
        if name.startswith(long):
            return short + name[len(long):]
    return name


def _center_on_pos(item: QGraphicsSimpleTextItem) -> None:
    """Centrira tekst (stalne veličine u pikselima) na njegovu poziciju u sceni."""
    rect = item.boundingRect()
    item.setTransform(QTransform.fromTranslate(-rect.width() / 2, -rect.height() / 2))


class _DeviceNode(QGraphicsObject):
    """A device (čvor), draggable/selectable, emits clicked(device_id) on press (FE05)."""

    clicked = Signal(int)
    moved = Signal()

    def __init__(self, device_id: int, label: str) -> None:
        super().__init__()
        self.device_id = device_id
        self._label = label
        self.setFlags(
            QGraphicsItem.GraphicsItemFlag.ItemIsMovable
            | QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
            | QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges
            # Čvor i naziv imaju stalnu veličinu u pikselima; zoom/uklapanje mijenja samo
            # razmak između čvorova, pa nazivi ostaju čitljivi i u niskom panelu.
            | QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations
        )
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setZValue(1)

    def boundingRect(self) -> QRectF:
        return QRectF(-NODE_RADIUS - 60, -NODE_RADIUS - 4, NODE_RADIUS * 2 + 120, NODE_RADIUS * 2 + 34)

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: D401
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = self.isSelected()
        if selected:
            painter.setPen(QPen(QColor(COLORS["accent"]), 6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QRectF(-NODE_RADIUS - 4, -NODE_RADIUS - 4, NODE_RADIUS * 2 + 8, NODE_RADIUS * 2 + 8))
        painter.setBrush(QBrush(NODE_FILL))
        painter.setPen(QPen(NODE_BORDER, 2))
        painter.drawEllipse(QRectF(-NODE_RADIUS, -NODE_RADIUS, NODE_RADIUS * 2, NODE_RADIUS * 2))
        # ikonica rutera: dvije strelice unutar kruga
        painter.setPen(QPen(QColor("#ffffff"), 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        r = NODE_RADIUS * 0.45
        painter.drawLine(int(-r), -4, int(r), -4)
        painter.drawLine(int(r) - 5, -9, int(r), -4)
        painter.drawLine(int(-r), 4, int(r), 4)
        painter.drawLine(int(-r) + 5, 9, int(-r), 4)
        font = QFont(painter.font())
        font.setPointSizeF(11)
        font.setBold(True)
        painter.setFont(font)
        # naziv na tamnoj "pilulici", da se čita i kad preko njega prolazi ivica
        text_w = QFontMetricsF(font).horizontalAdvance(self._label) + 14
        pill = QRectF(-text_w / 2, NODE_RADIUS + 5, text_w, 22)
        painter.setPen(QPen(QColor(COLORS["border_strong"]), 1))
        painter.setBrush(QBrush(QColor(COLORS["bg_panel"])))
        painter.drawRoundedRect(pill, 6, 6)
        painter.setPen(QPen(LABEL_COLOR))
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, self._label)

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self.moved.emit()
        return super().itemChange(change, value)

    def mousePressEvent(self, event) -> None:
        self.clicked.emit(self.device_id)
        super().mousePressEvent(event)


class _LinkEdge(QGraphicsLineItem):
    """A link (ivica) between two device nodes, labelled with both port names and live
    traffic, coloured by live status (FE05/live-state task).

    refresh() only touches the pen/label when the computed value actually differs from
    what's currently drawn, so a polling tick updates just the edges that changed instead
    of redrawing the whole scene.
    """

    def __init__(
        self,
        node_a: _DeviceNode,
        node_b: _DeviceNode,
        name_a: str,
        name_b: str,
        a_interface_id: int,
        b_interface_id: int,
    ) -> None:
        super().__init__()
        self.a_interface_id = a_interface_id
        self.b_interface_id = b_interface_id
        self.setZValue(0)
        self._current_color: Optional[QColor] = None
        self._current_traffic_text: Optional[str] = None
        self._apply_color(UNKNOWN_COLOR)
        self._node_a = node_a
        self._node_b = node_b
        self._text_a = QGraphicsSimpleTextItem(_short_ifname(name_a), self)
        self._text_b = QGraphicsSimpleTextItem(_short_ifname(name_b), self)
        self._traffic_label = QGraphicsSimpleTextItem("", self)
        port_font = QFont()
        port_font.setPointSizeF(9.5)
        for text_item in (self._text_a, self._text_b):
            text_item.setBrush(QBrush(PORT_LABEL_COLOR))
            text_item.setFont(port_font)
        self._traffic_label.setBrush(QBrush(TRAFFIC_LABEL_COLOR))
        self._traffic_label.setFont(port_font)
        for text_item in (self._text_a, self._text_b, self._traffic_label):
            text_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            _center_on_pos(text_item)
        node_a.moved.connect(self.update_position)
        node_b.moved.connect(self.update_position)
        self.update_position()

    def update_position(self) -> None:
        a = self._node_a.pos()
        b = self._node_b.pos()
        self.setLine(a.x(), a.y(), b.x(), b.y())
        self._text_a.setPos(a.x() + (b.x() - a.x()) * 0.3, a.y() + (b.y() - a.y()) * 0.3)
        self._text_b.setPos(a.x() + (b.x() - a.x()) * 0.7, a.y() + (b.y() - a.y()) * 0.7)
        self._traffic_label.setPos(a.x() + (b.x() - a.x()) * 0.5, a.y() + (b.y() - a.y()) * 0.5)

    def refresh(self, session: Session, secondary_active_interface_ids: set[int]) -> None:
        iface_a = session.get(InterfaceRow, self.a_interface_id)
        iface_b = session.get(InterfaceRow, self.b_interface_id)
        self._apply_color(self._compute_color(iface_a, iface_b, secondary_active_interface_ids))
        self._apply_traffic_text(self._compute_traffic_text(session, iface_a, iface_b))

    def _compute_color(
        self,
        iface_a: Optional[InterfaceRow],
        iface_b: Optional[InterfaceRow],
        secondary_active_interface_ids: set[int],
    ) -> QColor:
        oper_a = iface_a.oper_up if iface_a is not None else None
        oper_b = iface_b.oper_up if iface_b is not None else None
        if oper_a is False or oper_b is False:
            return DOWN_COLOR
        if oper_a is None or oper_b is None:
            return UNKNOWN_COLOR
        if (
            self.a_interface_id in secondary_active_interface_ids
            or self.b_interface_id in secondary_active_interface_ids
        ):
            return FAILOVER_ACTIVE_COLOR
        return UP_COLOR

    @staticmethod
    def _compute_traffic_text(
        session: Session, iface_a: Optional[InterfaceRow], iface_b: Optional[InterfaceRow]
    ) -> str:
        sample = None
        if iface_a is not None:
            sample = latest_traffic_sample(session, iface_a.id)
        if sample is None and iface_b is not None:
            sample = latest_traffic_sample(session, iface_b.id)
        if sample is None or sample.in_bps is None or sample.out_bps is None:
            return ""
        return f"↓{sample.in_bps / 1_000_000:.1f} ↑{sample.out_bps / 1_000_000:.1f} Mbps"

    def _apply_color(self, color: QColor) -> None:
        if color == self._current_color:
            return
        self._current_color = color
        pen = QPen(color, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        pen.setCosmetic(True)  # debljina u pikselima, ne zavisi od zooma
        self.setPen(pen)

    def _apply_traffic_text(self, text: str) -> None:
        if text == self._current_traffic_text:
            return
        self._current_traffic_text = text
        # Bez saobraćaja (0.0/0.0) oznaka samo zatrpava graf.
        idle = text.startswith("↓0.0 ↑0.0")
        self._traffic_label.setText("" if idle else text)
        _center_on_pos(self._traffic_label)


class _GraphView(QGraphicsView):
    """Zoom (kolutić miša) i pomjeranje platna (klik+drag po praznom prostoru); čvorovi se
    pomjeraju odvojeno preko ItemIsMovable, pa ne otima drag platna (FE05)."""

    def __init__(self, scene: QGraphicsScene, on_resize=None) -> None:
        super().__init__(scene)
        self._on_resize = on_resize
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        # Pomjeranje je prevlačenjem praznog prostora, skrol trake samo smetaju.
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._on_resize is not None:
            self._on_resize()
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self._panning = False
        self._pan_start = None

    def wheelEvent(self, event) -> None:
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.scale(factor, factor)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.itemAt(event.pos()) is None:
            self._panning = True
            self._pan_start = event.pos()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._panning:
            delta = event.pos() - self._pan_start
            self._pan_start = event.pos()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - delta.x())
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - delta.y())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._panning:
            self._panning = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class TopologyGraphWidget(QWidget):
    """Interactive topology graph (FE05): devices as nodes, links as labelled edges.

    Pure native Qt (QGraphicsView/Scene) rather than a vis.js/cytoscape.js web view --
    networkx is only used to compute an initial non-overlapping layout; zoom, panning and
    node dragging are plain QGraphicsItem mechanics. Clicking a node re-selects that device
    in the main window's list, which already drives the FE04 detail panel.
    """

    deviceSelected = Signal(int)
    rediscoverRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        self._scene = QGraphicsScene(self)
        self._view = _GraphView(self._scene, on_resize=self._fit_to_contents)
        self._view.setMinimumHeight(220)
        self._nodes: dict[int, _DeviceNode] = {}
        self._edges: dict[int, _LinkEdge] = {}

        self.rediscover_button = QPushButton("Ponovo otkrij topologiju")
        self.rediscover_button.setProperty("accent", True)
        self.rediscover_button.clicked.connect(self.rediscoverRequested.emit)
        self.status_label = QLabel("Nema podataka o topologiji.")
        legend = QLabel(
            f'<span style="color:{UP_COLOR.name()}">━</span> aktivan&nbsp;&nbsp;'
            f'<span style="color:{DOWN_COLOR.name()}">━</span> pao&nbsp;&nbsp;'
            f'<span style="color:{FAILOVER_ACTIVE_COLOR.name()}">━</span> sekundarni put&nbsp;&nbsp;'
            f'<span style="color:{UNKNOWN_COLOR.name()}">━</span> nepoznato'
        )
        legend.setObjectName("appSubtitle")

        toolbar = QHBoxLayout()
        toolbar.addWidget(self.rediscover_button)
        toolbar.addWidget(self.status_label)
        toolbar.addStretch()
        toolbar.addWidget(legend)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(toolbar)
        layout.addWidget(self._view)

    def load_topology(self, session: Session) -> None:
        """Rebuild the graph from the devices/links tables (BE11/BE12 persist them).

        A structural rebuild -- call this when devices/links themselves are added or
        removed (discovery, add/edit/delete). For live status/traffic ticks on an
        unchanged topology, use update_live_state() instead, which doesn't redraw.
        """
        self._scene.clear()
        self._nodes = {}
        self._edges = {}

        devices = list_devices(session)
        links = list_all_links(session)

        graph: nx.Graph = nx.Graph()
        labels: dict[int, str] = {}
        for device in devices:
            labels[device.id] = device.hostname or device.host
            graph.add_node(device.id)

        edges: list[tuple[int, int, int, int, int, str, str]] = []
        for link in links:
            device_a = link.a_interface.device
            device_b = link.b_interface.device
            if device_a is None or device_b is None:
                continue
            graph.add_edge(device_a.id, device_b.id)
            edges.append(
                (
                    link.id,
                    device_a.id,
                    device_b.id,
                    link.a_interface_id,
                    link.b_interface_id,
                    link.a_interface.name,
                    link.b_interface.name,
                )
            )

        if graph.number_of_nodes() == 0:
            self.status_label.setText("Nema podataka o topologiji.")
            return

        positions = _circular_layout(graph)

        for device_id in graph.nodes:
            x, y = positions[device_id]
            node = _DeviceNode(device_id, labels.get(device_id, str(device_id)))
            node.setPos(x * LAYOUT_SCALE, y * LAYOUT_SCALE)
            node.clicked.connect(self.deviceSelected.emit)
            self._scene.addItem(node)
            self._nodes[device_id] = node

        for link_id, device_a_id, device_b_id, a_iface_id, b_iface_id, name_a, name_b in edges:
            edge = _LinkEdge(
                self._nodes[device_a_id],
                self._nodes[device_b_id],
                name_a,
                name_b,
                a_iface_id,
                b_iface_id,
            )
            self._scene.addItem(edge)
            self._edges[link_id] = edge

        self.status_label.setText(
            f"Uređaja: {graph.number_of_nodes()}   Linkova: {graph.number_of_edges()}"
        )
        self._fit_to_contents()
        # The viewport may still be zero-sized if this runs before the window is first
        # shown (e.g. the initial load in MainWindow.__init__); re-fit once the event loop
        # has processed the show/resize so the graph isn't left scaled to a 0x0 viewport.
        QTimer.singleShot(0, self._fit_to_contents)
        self.update_live_state(session)

    def update_live_state(self, session: Session) -> None:
        """Refresh link colors/traffic labels in place from current DB state (BE13 polling),
        without touching the scene structure -- just the edges whose value changed."""
        if not self._edges:
            return
        secondary_active_ids = {
            pair.secondary_interface_id
            for pair in session.query(FailoverPair).filter_by(enabled=True).all()
            if pair.state in (FailoverState.FAILED_OVER, FailoverState.RECOVERING)
        }
        for edge in self._edges.values():
            edge.refresh(session, secondary_active_ids)

    def _fit_to_contents(self) -> None:
        """Skalira razmake između čvorova da graf stane u panel. Čvorovi i oznake imaju
        stalnu veličinu u pikselima, pa se margine računaju u pikselima, a ne u sceni."""
        if not self._nodes:
            return
        xs = [node.pos().x() for node in self._nodes.values()]
        ys = [node.pos().y() for node in self._nodes.values()]
        bounds = QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        viewport = self._view.viewport().size()
        margin_x, margin_y = 80, 50  # pola širine naziva / visina čvora+naziva, u pikselima
        avail_w = max(viewport.width() - 2 * margin_x, 40)
        avail_h = max(viewport.height() - 2 * margin_y, 40)
        scale_w = avail_w / bounds.width() if bounds.width() > 0 else MAX_FIT_SCALE
        scale_h = avail_h / bounds.height() if bounds.height() > 0 else MAX_FIT_SCALE
        scale = min(scale_w, scale_h, MAX_FIT_SCALE)
        # Čvorovi su stalne veličine: u premalom panelu se ne smiju preklopiti. Tada graf
        # ostaje veći od panela, a ostatak se vidi prevlačenjem ili točkićem.
        positions = [node.pos() for node in self._nodes.values()]
        min_dist = min(
            (
                math.hypot(a.x() - b.x(), a.y() - b.y())
                for i, a in enumerate(positions)
                for b in positions[i + 1:]
            ),
            default=0.0,
        )
        if min_dist > 0:
            scale = max(scale, MIN_NODE_SPACING_PX / min_dist)
        self._view.resetTransform()
        self._view.scale(scale, scale)
        pad = QRectF(bounds).adjusted(
            -viewport.width() / scale, -viewport.height() / scale,
            viewport.width() / scale, viewport.height() / scale,
        )
        self._view.setSceneRect(pad)
        # Naziv je ispod čvora: centar malo naviše, da donji naziv ne bude odsječen.
        center = bounds.center()
        self._view.centerOn(center.x(), center.y() + LABEL_BELOW_PX / 2 / scale)

    def node_count(self) -> int:
        return len(self._nodes)


def _circular_layout(graph: nx.Graph) -> dict[int, tuple[float, float]]:
    """Places nodes evenly on a circle, in pure Python -- avoids pulling in numpy, which
    networkx's own spring_layout needs but this project doesn't otherwise depend on."""
    nodes = list(graph.nodes)
    if len(nodes) == 1:
        return {nodes[0]: (0.0, 0.0)}
    count = len(nodes)
    return {
        node: (math.cos(2 * math.pi * i / count), math.sin(2 * math.pi * i / count))
        for i, node in enumerate(nodes)
    }
