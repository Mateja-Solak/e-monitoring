from __future__ import annotations

import math

import networkx as nx
from PySide6.QtCore import Qt, QRectF, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPen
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
from db.links import list_all_links

NODE_RADIUS = 24
LAYOUT_SCALE = 220.0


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
        )
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setZValue(1)

    def boundingRect(self) -> QRectF:
        return QRectF(-NODE_RADIUS - 40, -NODE_RADIUS, NODE_RADIUS * 2 + 80, NODE_RADIUS * 2 + 20)

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: D401
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QBrush(QColor("#4c8bf5")))
        painter.setPen(QPen(QColor("#1b3a73"), 2))
        painter.drawEllipse(QRectF(-NODE_RADIUS, -NODE_RADIUS, NODE_RADIUS * 2, NODE_RADIUS * 2))
        painter.setPen(QPen(QColor("#202020")))
        painter.drawText(
            QRectF(-NODE_RADIUS - 40, NODE_RADIUS + 2, NODE_RADIUS * 2 + 80, 16),
            Qt.AlignmentFlag.AlignCenter,
            self._label,
        )

    def itemChange(self, change, value):
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self.moved.emit()
        return super().itemChange(change, value)

    def mousePressEvent(self, event) -> None:
        self.clicked.emit(self.device_id)
        super().mousePressEvent(event)


class _LinkEdge(QGraphicsLineItem):
    """A link (ivica) between two device nodes, labelled with both port names (FE05)."""

    def __init__(self, node_a: _DeviceNode, node_b: _DeviceNode, name_a: str, name_b: str) -> None:
        super().__init__()
        self.setZValue(0)
        self.setPen(QPen(QColor("#8a8a8a"), 2))
        self._node_a = node_a
        self._node_b = node_b
        self._text_a = QGraphicsSimpleTextItem(name_a, self)
        self._text_b = QGraphicsSimpleTextItem(name_b, self)
        node_a.moved.connect(self.update_position)
        node_b.moved.connect(self.update_position)
        self.update_position()

    def update_position(self) -> None:
        a = self._node_a.pos()
        b = self._node_b.pos()
        self.setLine(a.x(), a.y(), b.x(), b.y())
        self._text_a.setPos(a.x() + (b.x() - a.x()) * 0.2, a.y() + (b.y() - a.y()) * 0.2)
        self._text_b.setPos(a.x() + (b.x() - a.x()) * 0.8, a.y() + (b.y() - a.y()) * 0.8)


class _GraphView(QGraphicsView):
    """Zoom (kolutić miša) i pomjeranje platna (klik+drag po praznom prostoru); čvorovi se
    pomjeraju odvojeno preko ItemIsMovable, pa ne otima drag platna (FE05)."""

    def __init__(self, scene: QGraphicsScene) -> None:
        super().__init__(scene)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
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
        self._view = _GraphView(self._scene)
        self._nodes: dict[int, _DeviceNode] = {}

        self.rediscover_button = QPushButton("Ponovo otkrij topologiju")
        self.rediscover_button.clicked.connect(self.rediscoverRequested.emit)
        self.status_label = QLabel("Nema podataka o topologiji.")

        toolbar = QHBoxLayout()
        toolbar.addWidget(self.rediscover_button)
        toolbar.addWidget(self.status_label)
        toolbar.addStretch()

        layout = QVBoxLayout(self)
        layout.addLayout(toolbar)
        layout.addWidget(self._view)

    def load_topology(self, session: Session) -> None:
        """Rebuild the graph from the devices/links tables (BE11/BE12 persist them)."""
        self._scene.clear()
        self._nodes = {}

        devices = list_devices(session)
        links = list_all_links(session)

        graph: nx.Graph = nx.Graph()
        labels: dict[int, str] = {}
        for device in devices:
            labels[device.id] = device.hostname or device.host
            graph.add_node(device.id)

        edges: list[tuple[int, int, str, str]] = []
        for link in links:
            device_a = link.a_interface.device
            device_b = link.b_interface.device
            if device_a is None or device_b is None:
                continue
            graph.add_edge(device_a.id, device_b.id)
            edges.append((device_a.id, device_b.id, link.a_interface.name, link.b_interface.name))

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

        for device_a_id, device_b_id, name_a, name_b in edges:
            edge = _LinkEdge(self._nodes[device_a_id], self._nodes[device_b_id], name_a, name_b)
            self._scene.addItem(edge)

        self.status_label.setText(
            f"Uređaja: {graph.number_of_nodes()}   Linkova: {graph.number_of_edges()}"
        )
        self._fit_to_contents()
        # The viewport may still be zero-sized if this runs before the window is first
        # shown (e.g. the initial load in MainWindow.__init__); re-fit once the event loop
        # has processed the show/resize so the graph isn't left scaled to a 0x0 viewport.
        QTimer.singleShot(0, self._fit_to_contents)

    def _fit_to_contents(self) -> None:
        if not self._nodes:
            return
        bounds = self._scene.itemsBoundingRect().adjusted(-60, -60, 60, 60)
        self._view.setSceneRect(bounds)
        self._view.fitInView(bounds, Qt.AspectRatioMode.KeepAspectRatio)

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
