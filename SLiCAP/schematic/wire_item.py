from __future__ import annotations

import math

from PySide6.QtWidgets import (
    QGraphicsPathItem, QGraphicsItem, QGraphicsSimpleTextItem, QStyle,
)
from PySide6.QtCore import Qt, QPointF, QRectF
from PySide6.QtGui import QPen, QBrush, QPainterPath, QPainterPathStroker, QPainter, QColor

from .config import (style_of, default_style, Z_WIRE, Z_NET_LABEL, SELECTION_COLOR,
                     SELECTION_MARGIN, selection_pen)

_HIGHLIGHT_MARGIN = 4.0   # room for the double width and the pin rings
_HIT_TOL          = 6.0   # click-to-wire tolerance in scene units
_NET_LABEL_OFFSET = 3.0   # default y-offset above the first wire point


def _seg_dist(p: QPointF, a: QPointF, b: QPointF) -> float:
    """Perpendicular (clamped) distance from p to segment a→b."""
    dx, dy = b.x() - a.x(), b.y() - a.y()
    if dx == 0 and dy == 0:
        return math.hypot(p.x() - a.x(), p.y() - a.y())
    t = ((p.x() - a.x()) * dx + (p.y() - a.y()) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(p.x() - (a.x() + t * dx), p.y() - (a.y() + t * dy))


class _NetLabel(QGraphicsSimpleTextItem):
    """
    Draggable, selectable net-name label, child of WireItem.

    Position is stored on the parent as label_offset relative to points[0],
    so the label travels with the wire during rubber-banding.
    WireItem has no rotation transform, so the label is always horizontal.

    The label sits above wires in Z-order so it receives clicks first.
    When selected a bounding-box is drawn (like a component selection rect).
    """

    def __init__(self, parent: "WireItem"):
        super().__init__(parent)
        self._apply_style(style_of(self))
        self.setPen(QPen(Qt.NoPen))
        # Dragged by the scene (selection_drag); no ItemIsMovable.
        self.setFlag(QGraphicsItem.ItemIsSelectable)   # selectable independently
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setZValue(Z_NET_LABEL)

    def _apply_style(self, style) -> None:
        self.setFont(style.NET_LABEL_FONT)
        self.setBrush(QBrush(style.NET_LABEL_COLOR))

    def content_rect(self) -> QRectF:
        return super().boundingRect()

    def boundingRect(self) -> QRectF:
        m = SELECTION_MARGIN
        return self.content_rect().adjusted(-m, -m, m, m)

    def shape(self) -> QPainterPath:
        # Pad the clickable area beyond the tight glyph bounds so a short net
        # name is an easy target (the default shape is hard to hit).
        path = QPainterPath()
        path.addRect(self.content_rect().adjusted(-3, -2, 3, 2))
        return path

    def paint(self, painter: QPainter, option, widget=None):
        # Draw text without Qt's default selection indicator.
        clean_option = option.__class__(option)
        clean_option.state = option.state & ~QStyle.State_Selected
        super().paint(painter, clean_option, widget)
        if option.state & QStyle.State_Selected:
            painter.save()
            painter.setPen(selection_pen())
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(self.content_rect())
            painter.restore()

    def drag_started(self) -> None:
        """The scene pressed this label (selection_drag): the wire draws
        the leader line to it while the button is down."""
        wire = self.parentItem()
        if wire is not None:
            wire._label_active = True
            wire.update()

    def drag_ended(self) -> None:
        wire = self.parentItem()
        if wire is not None:
            wire._label_active = False
            wire.update()

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemSceneHasChanged and self.scene() is not None:
            self._apply_style(style_of(self))
        wire = self.parentItem()
        if wire is not None:
            if change == QGraphicsItem.ItemPositionChange:
                wire.prepareGeometryChange()
            elif change == QGraphicsItem.ItemPositionHasChanged:
                if wire.points:
                    ref = wire.points[0]
                    wire.label_offset = QPointF(
                        self.pos().x() - ref.x(),
                        self.pos().y() - ref.y(),
                    )
                wire.update()
        return super().itemChange(change, value)


class _DCLabel(QGraphicsSimpleTextItem):
    """Draggable "V: <value>" bias annotation, child of WireItem.

    Shows the wire's DC operating-point voltage from the scene's op store
    (NGspice back-annotation). Only the flag and the placement are
    persisted — the value comes from the most recent unstepped op run and
    is greyed when unavailable (placeholder "V: —") or stale (the
    schematic changed after the run)."""

    def __init__(self, parent: "WireItem"):
        super().__init__(parent)
        self.setPen(QPen(Qt.NoPen))
        # Dragged by the scene (selection_drag); no ItemIsMovable.
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setZValue(Z_NET_LABEL)
        self.setToolTip("DC operating-point voltage of this net (v(net) "
                        "from the most recent op run)")
        self.refresh()

    def refresh(self) -> None:
        from PySide6.QtGui import QFont
        wire  = self.parentItem()
        scene = self.scene()
        style = style_of(self)
        net = (wire._dc_net or wire.net_name) if wire is not None else None
        value = (scene.dc_voltage(net)
                 if hasattr(scene, "dc_voltage") else None)
        stale = getattr(scene, "op_stale", False)
        font = QFont(style.BIAS_FONT)
        if value is None:
            text, dimmed = "V: —", True
        else:
            from SLiCAP.SLiCAPlex import _eng_notation
            text, dimmed = f"V: {_eng_notation(value, style.BIAS_DIGITS)}", stale
        font.setItalic(dimmed)
        self.setFont(font)
        self.setBrush(QBrush(QColor("#909090") if dimmed else style.BIAS_COLOR))
        self.setText(text)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(self.boundingRect().adjusted(-3, -2, 3, 2))
        return path

    def drag_started(self) -> None:
        """See _NetLabel.drag_started."""
        wire = self.parentItem()
        if wire is not None:
            wire._dc_label_active = True
            wire.update()

    def drag_ended(self) -> None:
        wire = self.parentItem()
        if wire is not None:
            wire._dc_label_active = False
            wire.update()

    def itemChange(self, change, value):
        wire = self.parentItem()
        if wire is not None:
            if change == QGraphicsItem.ItemPositionChange:
                wire.prepareGeometryChange()
            elif change == QGraphicsItem.ItemPositionHasChanged:
                if wire.points:
                    ref = wire.points[0]
                    wire.dc_label_offset = QPointF(self.pos().x() - ref.x(),
                                                   self.pos().y() - ref.y())
                wire.update()
        return super().itemChange(change, value)


class WireItem(QGraphicsPathItem):
    GRID_CRITICAL = True      # always snaps: connectivity (config.snap_pos)
    """
    A committed wire on the schematic — an ordered polyline of grid-snapped points.
    Points are in scene coordinates (item pos is always (0,0)).

    net_name     : set by the connectivity resolver or an explicit net label.
    display_name : when True, a draggable net-name label is shown.
    label_offset : label position relative to points[0] (survives rubber-banding).

    When selected, filled square handles appear at every vertex.
    Clicking a handle starts a vertex drag; clicking the wire body inserts a
    new vertex at that point and immediately starts dragging it.
    """

    def __init__(self, points: list[QPointF]):
        super().__init__()
        self.points: list[QPointF] = list(points)
        self.net_name: str | None = None
        self.display_name: bool = False
        self.label_offset: QPointF = QPointF(0.0, -_NET_LABEL_OFFSET)
        # the net's LABEL (Specs 18.12.1): free text for plotting, which
        # the run script hands to the net object and the result puts on
        # the trace. NOT the net-name label on the canvas: that is
        # display_name, the toggle of the name shown here
        self.plot_label: str = ""
        # the highlight of the net or signal (scene.highlight_net): the
        # wire is drawn in the highlight colour, with a ring at each pin
        # position of the net that lies on it. Transient, never persisted.
        self.highlighted: bool = False
        self.highlight_pins: list = []
        self.net_locked: bool = False          # True when name is imposed by a port
        self._user_net_name: str | None = None # name saved before port override
        self._net_label: _NetLabel | None = None
        self._label_active: bool = False
        # DC operating-point back-annotation (NGspice): flag + placement
        # only; the value comes from the scene's op store.
        self.show_dc_voltage: bool = False
        self.dc_label_offset: QPointF = QPointF(0.0, 6.0)
        self._dc_label: _DCLabel | None = None
        self._dc_label_active: bool = False
        # Effective net name, computed at refresh time (netlist authority
        # when known, else the canonical resolver). Serves the bias
        # annotation AND the net-name label of unnamed nets.
        # Transient — never persisted.
        self._dc_net: str | None = None
        self._apply_style(default_style())
        self.setZValue(Z_WIRE)
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self._rebuild()

    # ── net label ─────────────────────────────────────────────────────────────

    def update_label(self) -> None:
        """Create, update, or hide the net-name label child item.

        Shows the EFFECTIVE net name: the user's label when set, otherwise
        the derived name (netlist authority / canonical resolver via
        ``_dc_net``, Anton 2026-07-12) — display-only, never persisted, so
        an unnamed net shows its auto number after netlisting/refresh."""
        name = self.net_name or self._dc_net
        # boundingRect() unites the VISIBLE label, so showing, hiding or
        # re-texting it changes this item's geometry: announce it first.
        # Without this the scene index kept the old rectangle; when the
        # wire was then removed (a merge after a net-name conflict), the
        # index was cleaned under the new rectangle only and a dangling
        # entry stayed under the old one - a segfault at the next repaint
        # (Anton, 2026-11-02; the 2026-10-10 rule: announce BEFORE the state
        # that boundingRect reads changes).
        self.prepareGeometryChange()
        if self.display_name and name:
            if self._net_label is None:
                self._net_label = _NetLabel(self)
            self._net_label.setText(name)
            self._net_label.setVisible(True)
            self._place_label()
        elif self._net_label is not None:
            self._net_label.setVisible(False)

    def _place_label(self) -> None:
        """Position the label at points[0] + label_offset."""
        if self._net_label is None or not self.points:
            return
        ref = self.points[0]
        self._net_label.setPos(ref.x() + self.label_offset.x(),
                               ref.y() + self.label_offset.y())

    # ── DC operating-point annotation ─────────────────────────────────────────

    def update_dc_label(self, net: "str | None" = None) -> None:
        """Create, refresh, or hide the "V: <value>" bias annotation.

        *net* is the effective net from the scene's refresh (the netlist
        builder's resolver, so auto-numbered nets annotate too — decided
        2026-07-12 after the live check); None keeps the last known one."""
        if net is not None:
            self._dc_net = net
        self.prepareGeometryChange()        # the label is part of boundingRect()
        if self.show_dc_voltage:
            if self._dc_label is None:
                self._dc_label = _DCLabel(self)
            self._dc_label.refresh()
            self._dc_label.setVisible(True)
            self._place_dc_label()
        elif self._dc_label is not None:
            self._dc_label.setVisible(False)

    def _place_dc_label(self) -> None:
        if self._dc_label is None or not self.points:
            return
        ref = self.points[0]
        self._dc_label.setPos(ref.x() + self.dc_label_offset.x(),
                              ref.y() + self.dc_label_offset.y())

    #: index of the vertex being dragged (set by the scene for the duration of
    #: the drag), drawn with a cross like a shape's active point
    active_vertex: int | None = None

    def _apply_style(self, style) -> None:
        self._handle_size = style.HANDLE_SIZE
        self.setPen(QPen(style.WIRE_COLOR, style.WIRE_WIDTH))

    # ── bounding rect ─────────────────────────────────────────────────────────

    def boundingRect(self) -> QRectF:
        br = super().boundingRect()
        m = self._handle_size / 2.0
        br = br.adjusted(-m, -m, m, m)
        if self.highlighted:
            br = br.adjusted(-_HIGHLIGHT_MARGIN, -_HIGHLIGHT_MARGIN,
                             _HIGHLIGHT_MARGIN, _HIGHLIGHT_MARGIN)
        for lbl in (self._net_label, self._dc_label):
            if lbl is not None and lbl.isVisible() and self.points:
                br = br.united(lbl.mapRectToParent(lbl.boundingRect()))
                anchor  = self.points[0]
                lbl_pos = lbl.pos()
                m = 3.0
                br = br.united(QRectF(
                    min(anchor.x(), lbl_pos.x()) - m,
                    min(anchor.y(), lbl_pos.y()) - m,
                    abs(anchor.x() - lbl_pos.x()) + 2 * m,
                    abs(anchor.y() - lbl_pos.y()) + 2 * m,
                ))
        return br

    def set_highlight(self, on: bool, pins=()) -> None:
        """Draw this wire as part of the highlighted net (or not), with a
        ring at each of the *pins* (scene points) that lie on it. The
        bounding rect grows with the highlight, so it is announced first."""
        self.prepareGeometryChange()
        self.highlighted = bool(on)
        self.highlight_pins = [p for p in pins] if on else []
        self.update()

    # ── hit testing ───────────────────────────────────────────────────────────

    def shape(self) -> QPainterPath:
        s = QPainterPathStroker()
        s.setWidth(_HIT_TOL * 2)
        return s.createStroke(self.path())

    def vertex_near(self, pos: QPointF) -> int | None:
        """Return the index of the vertex within _HIT_TOL of pos, else None."""
        for i, pt in enumerate(self.points):
            if math.hypot(pos.x() - pt.x(), pos.y() - pt.y()) <= _HIT_TOL:
                return i
        return None

    def segment_near(self, pos: QPointF) -> int | None:
        """Return the start-index of the nearest segment within _HIT_TOL, else None."""
        best_d, best_i = _HIT_TOL, None
        for i in range(len(self.points) - 1):
            d = _seg_dist(pos, self.points[i], self.points[i + 1])
            if d < best_d:
                best_d, best_i = d, i
        return best_i

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemSceneHasChanged and self.scene() is not None:
            self._apply_style(style_of(self))
        if change == QGraphicsItem.ItemSelectedChange:
            # prepareGeometryChange() invalidates the scene's spatial index
            # and forces a repaint to be scheduled immediately, so selection
            # handles appear on the same event-loop tick as the click.
            self.prepareGeometryChange()
        return super().itemChange(change, value)

    # ── mutation ──────────────────────────────────────────────────────────────

    def insert_vertex(self, seg_idx: int, pt: QPointF) -> int:
        """Insert pt after seg_idx; returns the new vertex index."""
        self.points.insert(seg_idx + 1, pt)
        self._rebuild()
        return seg_idx + 1

    def move_vertex(self, idx: int, pt: QPointF) -> None:
        self.points[idx] = pt
        self._rebuild()

    def move_points(self, indices: set[int], delta: QPointF) -> None:
        """Shift the points at the given indices by delta (used by rubber-banding)."""
        for i in indices:
            self.points[i] = self.points[i] + delta
        self._rebuild()

    # ── visuals ───────────────────────────────────────────────────────────────

    def paint(self, painter: QPainter, option, widget=None):
        # A selected wire shows itself in the selection colour with small dots
        # on its vertices, as a shape in the symbol editor does; Qt's dashed
        # box around the bounding rect (label and leader included) is not
        # drawn (Anton, 2026-09-27).
        selected = bool(option.state & QStyle.State_Selected)
        clean_option = option.__class__(option)
        clean_option.state = option.state & ~QStyle.State_Selected
        if selected:
            pen = QPen(self.pen()); pen.setColor(SELECTION_COLOR)
            painter.save(); painter.setPen(pen)
            painter.drawPath(self.path())
            painter.restore()
        elif self.highlighted:
            pen = QPen(self.pen())
            pen.setColor(style_of(self).HIGHLIGHT_COLOR)
            pen.setWidthF(self.pen().widthF() * 2.0)
            painter.save(); painter.setPen(pen)
            painter.drawPath(self.path())
            painter.setBrush(Qt.NoBrush)
            for pt in self.highlight_pins:
                painter.drawEllipse(pt, 3.0, 3.0)
            painter.restore()
        else:
            super().paint(painter, clean_option, widget)
        style = style_of(self)

        # Anchor dot + leader line — when wire or its label is active
        if ((option.state & QStyle.State_Selected or self._label_active)
                and self.display_name and self.net_name
                and self._net_label is not None
                and self._net_label.isVisible()
                and self.points):
            painter.save()
            painter.setPen(QPen(style.NET_LABEL_COLOR, 0.6))
            painter.setBrush(style.NET_LABEL_COLOR)
            anchor = self.points[0]
            painter.drawLine(anchor, self._net_label.pos())
            painter.drawEllipse(anchor, 2.0, 2.0)
            painter.restore()

        # Anchor dot + dashed leader for the bias annotation — while the
        # wire is selected or the label is being dragged, so the user sees
        # which wire the "V: …" belongs to (Anton, 2026-07-12).
        if ((option.state & QStyle.State_Selected or self._dc_label_active)
                and self.show_dc_voltage
                and self._dc_label is not None
                and self._dc_label.isVisible()
                and self.points):
            painter.save()
            pen = QPen(style.BIAS_COLOR, 0.6, Qt.DashLine)
            painter.setPen(pen)
            anchor = self.points[0]
            painter.drawLine(anchor, self._dc_label.pos())
            painter.setBrush(style.BIAS_COLOR)
            painter.setPen(QPen(style.BIAS_COLOR, 0.6))
            painter.drawEllipse(anchor, 2.0, 2.0)
            painter.restore()

        if selected:
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(SELECTION_COLOR))
            for pt in self.points:              # vertex dots: drag one to reshape
                painter.drawEllipse(pt, 1.0, 1.0)
            v = self.active_vertex
            if v is not None and v < len(self.points):   # the dragged vertex: a dark cross
                a = self.points[v]
                painter.setPen(QPen(QColor(30, 30, 30), 0.5))
                painter.drawLine(QPointF(a.x() - 2.5, a.y()), QPointF(a.x() + 2.5, a.y()))
                painter.drawLine(QPointF(a.x(), a.y() - 2.5), QPointF(a.x(), a.y() + 2.5))
            painter.restore()

    def _rebuild(self):
        if len(self.points) < 2:
            self.setPath(QPainterPath())
        else:
            path = QPainterPath(self.points[0])
            for pt in self.points[1:]:
                path.lineTo(pt)
            self.setPath(path)
        self._place_label()
        self._place_dc_label()
