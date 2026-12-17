import re
import xml.etree.ElementTree as ET

from PySide6.QtSvg import QSvgRenderer
from PySide6.QtSvgWidgets import QGraphicsSvgItem
from PySide6.QtWidgets import QGraphicsItem, QStyle
from PySide6.QtCore import QByteArray, Qt, QPointF, QRectF
from PySide6.QtGui import QPen, QColor, QPainter, QFont, QFontMetricsF, QTransform, QPainterPath

from . import config
from .config import snap, style_of, default_style, SELECTION_MARGIN, selection_pen


# Pin-name labels (subcircuit blocks): the generated box has stubs of this length
# (see subcircuit._STUB), so the outline edge at a pin is the pin minus one stub.
# Names sit this far inside that edge.
_SUBCKT_STUB     = 10.0
_PIN_LABEL_MARGIN = 6.0   # 4.0 until 2026-11-18; Anton: 0.2 grid step more room
                          # between a pin's arrowhead or mark and its name


def _pin_name_font(style) -> QFont:
    """Smaller than the property-label font so four names fit in a compact box."""
    font = QFont(style.COMP_PARAM_FONT)
    font.setPointSize(5)
    return font


def draw_subckt_pin_names(painter, nodes, pins, rotation=0.0,
                          h_flip=False, v_flip=False, style=None,
                          box=None, only=None) -> None:
    """Draw subcircuit pin names just inside the outline, one per pin.

    Each name is counter-transformed so it stays horizontal and unmirrored under
    any rotation/flip, and anchored to grow inward from its box edge so it never
    pokes out.  Shared by ComponentItem.paint and the Place Subcircuit preview.
    (A larger margin for clock pins alone was tried and REVERTED the same day,
    2026-11-18: the room is the same for every pin.)

    *box* is the symbol's outline (Symbol.pin_box), from which
    pin_sides() takes the side of each pin. *only* is the symbol's
    Symbol.pinnames_shown: the pins that get a name, or None for all.
    """
    style = style or default_style()
    ct = _counter_transform(rotation, h_flip, v_flip)
    painter.save()
    painter.setPen(style.SYMBOL_TEXT_COLOR)
    painter.setFont(_pin_name_font(style))
    for name, ax, ay in subckt_pin_name_anchors(nodes, pins, box, style, only):
        painter.save()
        painter.translate(ax, ay)
        painter.setTransform(ct, True)
        painter.drawText(QRectF(-100, -20, 200, 40), Qt.AlignCenter, name)
        painter.restore()
    painter.restore()


def subckt_pin_name_anchors(nodes, pins, box=None, style=None, only=None) -> list:
    """The centre of every pin name, ``(name, x, y)`` in symbol coordinates:
    just inside the outline, grown inward from the edge of the pin's side
    (pin_sides), so that a name never pokes out of the box. *only* names
    the pins that get a name (Symbol.pinnames_shown), None for all; the
    others keep their place in the side rule and get no entry.

    ONE placement for the canvas (draw_subckt_pin_names) and the export
    (export.py). The export wrote no pin names until 2026-11-21: the canvas
    draws them in paint(), outside the symbol artwork, and the blocks of an
    exported system sheet came out empty (Anton)."""
    style = style or default_style()
    fm = QFontMetricsF(_pin_name_font(style))
    anchors = []
    for (px, py), name, side in zip(pins, nodes, pin_sides(pins, box)):
        if only is not None and name not in only:
            continue
        out = -1.0 if side in ("left", "top") else 1.0     # away from the box
        if side in ("left", "right"):
            edge = px - out * _SUBCKT_STUB
            ax = edge - out * (fm.horizontalAdvance(name) / 2 + _PIN_LABEL_MARGIN)
            ay = py
        else:                                        # top / bottom pin
            edge = py - out * _SUBCKT_STUB
            ax = px
            ay = edge - out * (fm.height() / 2 + _PIN_LABEL_MARGIN)
        anchors.append((name, ax, ay))
    return anchors


def pin_sides(pins, box=None) -> list:
    """The side of the symbol each pin is on, "left", "right", "top" or
    "bottom" (see draw_subckt_pin_names).

    *box* is the outline of a generated box, ``(x, y, width, height)``
    (Symbol.pin_box). A pin sits one stub beyond the edge of its own side
    and inside the other two, so its side is the edge it is further
    beyond: exact for every box. Without a box the quadrant from the
    origin decides (|x| >= |y|: left or right), the rule of 6.4.7.

    The quadrant rule alone put the name of the first bottom pin of a
    filter block with three parameters, at (-40, 40), beside the stub
    (Anton, 2026-11-19). The nearest side of the span of the pins
    REPLACED it on 2026-11-19 and was REPLACED on 2026-11-20 (an audit
    of the 6.4.8 changes): a default box of one, two or three pins has
    no pin on its left, so its top pin tied, was taken for a left pin,
    and got its name on the pin, outside the box."""
    x, y, w, h = box if box is not None else (0.0, 0.0, 0.0, 0.0)
    cx, cy, hw, hh = x + w / 2, y + h / 2, w / 2, h / 2
    sides = []
    for px, py in pins:
        if abs(px - cx) - hw >= abs(py - cy) - hh:
            sides.append("left" if px < cx else "right")
        else:
            sides.append("top" if py < cy else "bottom")
    return sides


def _counter_transform(rotation: float, h_flip: bool, v_flip: bool) -> "QTransform":
    """
    Return the label counter-transform that exactly cancels the parent component's
    combined rotate × flip transform, keeping label text upright and unmirrored.

    The parent's effective linear transform is scale(sx,sy) × rotate(rot).
    Its inverse is rotate(-rot) × scale(sx,sy)  [since scale is self-inverse here].
    In Qt's QTransform, .rotate().scale() post-multiplies left-to-right, giving
    exactly rotate(-rot) × scale(sx,sy) as required.
    """
    sx = -1 if h_flip else 1
    sy = -1 if v_flip else 1
    return QTransform().rotate(-rotation).scale(sx, sy)



def readable_transform(rotation: float, h_flip: bool, v_flip: bool) -> "QTransform":
    """
    The transform of a symbol's text or LaTeX label under the component's
    rotation and flips: the technical-drawing rule that lettering is read
    from the bottom or from the right of the sheet (Anton, 2026-09-27).

    The label is never mirrored and turns only with the AXIS of the symbol:
    a symbol rotated 0 or 180 degrees keeps its labels upright; a symbol
    rotated +90 or -90 degrees turns them so that they read bottom-to-top.
    The transform is applied about the label's centre, so the label stays
    in place and only turns.
    """
    ct = _counter_transform(rotation, h_flip, v_flip)      # cancel everything
    if round(rotation) % 180 == 90:
        # Qt: positive angles are clockwise (y down); -90 reads bottom-to-top.
        return QTransform().rotate(-90) * ct
    return ct


_LATEX_CLASS = "latex"


def _split_symbol_latex(svg_bytes: bytes) -> tuple[bytes, list[dict]]:
    """Split a symbol's SVG into (artwork_without_latex, latex_groups).

    A LaTeX label baked by the symbol editor is a ``<g class="latex">`` with
    ``data-x/-y/-w/-h`` (its box in symbol coordinates) whose children draw
    it at rotation 0.  Like the embedded texts the groups are removed from
    the artwork and redrawn by draw_symbol_latex under the readable-
    orientation rule.  Each entry is {x, y, w, h, svg} with ``svg`` a
    standalone SVG of the group (viewBox = its box, colours still literal).
    Symbols without such a group are returned byte-identical."""
    if b'class="latex"' not in svg_bytes and b"class='latex'" not in svg_bytes:
        return svg_bytes, []
    try:
        root = ET.fromstring(svg_bytes)
    except ET.ParseError:
        return svg_bytes, []
    ns = "{http://www.w3.org/2000/svg}"
    frags: list[dict] = []
    parents = {c: p for p in root.iter() for c in p}
    for g in list(root.iter(f"{ns}g")):
        if g.get("class") != _LATEX_CLASS:
            continue
        try:
            x, y = float(g.get("data-x", 0)), float(g.get("data-y", 0))
            w, h = float(g.get("data-w", 0)), float(g.get("data-h", 0))
        except ValueError:
            continue
        if w <= 0 or h <= 0:
            continue
        ET.register_namespace("", ns[1:-1])
        ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
        body = ET.tostring(g, encoding="unicode")
        svg = (f'<svg xmlns="{ns[1:-1]}" xmlns:xlink="http://www.w3.org/1999/xlink" '
               f'viewBox="{x} {y} {w} {h}">{body}</svg>').encode()
        frags.append({"x": x, "y": y, "w": w, "h": h, "svg": svg})
        parents[g].remove(g)
    ET.register_namespace("", ns[1:-1])
    return ET.tostring(root, encoding="unicode").encode(), frags


def draw_symbol_latex(painter, frags, rotation: float,
                      h_flip: bool, v_flip: bool, style=None) -> None:
    """Draw a symbol's baked LaTeX labels (see _split_symbol_latex) under the
    readable-orientation rule, each turning about its own centre.  The
    renderer of a fragment is cached on the fragment per stroke colour."""
    if not frags:
        return
    style = style or default_style()
    key = "_renderer_" + style.SYMBOL_STROKE_COLOR.name()
    rt = readable_transform(rotation, h_flip, v_flip)
    for f in frags:
        r = f.get(key)
        if r is None:
            r = QSvgRenderer(QByteArray(_apply_symbol_colors(f["svg"], style)))
            f[key] = r
        if not r.isValid():
            continue
        w, h = f["w"], f["h"]
        painter.save()
        painter.translate(f["x"] + w / 2.0, f["y"] + h / 2.0)
        painter.setTransform(rt, True)
        r.render(painter, QRectF(-w / 2.0, -h / 2.0, w, h))
        painter.restore()


_TEXT_RE = re.compile(rb'<text\b([^>]*)>(.*?)</text>', re.S)


def _split_symbol_text(svg_bytes: bytes) -> tuple[bytes, list[dict]]:
    """Split a symbol's SVG into (artwork_without_text, embedded_texts).

    Embedded <text> labels (e.g. +/- polarity markers, noise-source labels) are
    removed from the artwork so they can be redrawn upright and unmirrored on top,
    regardless of the component's rotation/flip.  Each text is
    {x, y, size, content} in symbol-local coordinates."""
    texts: list[dict] = []

    def _num(s, default):
        try:
            return float(s)
        except (TypeError, ValueError):
            return default

    def _attr(attrs: str, name: str, default: float) -> float:
        m = re.search(rf'{name}\s*=\s*"([^"]*)"', attrs)
        return _num(m.group(1), default) if m else default

    def _repl(m):
        attrs   = m.group(1).decode("utf-8", "replace")
        content = m.group(2).decode("utf-8", "replace").strip()
        if content:
            texts.append({
                "x":    _attr(attrs, "x", 0.0),
                "y":    _attr(attrs, "y", 0.0),
                "size": _attr(attrs, "font-size", 8.0),
                "content": content,
            })
        return b""

    return _TEXT_RE.sub(_repl, svg_bytes), texts


def draw_symbol_texts(painter, texts, rotation: float,
                      h_flip: bool, v_flip: bool, style=None) -> None:
    """Draw a symbol's embedded text labels unmirrored and readable (see
    readable_transform) under any rotation/flip (companion to
    draw_subckt_pin_names; used by ComponentItem and the previews)."""
    if not texts:
        return
    style = style or default_style()
    ct = readable_transform(rotation, h_flip, v_flip)
    painter.save()
    painter.setPen(style.SYMBOL_TEXT_COLOR)
    for t in texts:
        content = t["content"]
        if not content:
            continue
        f = QFont(style.SYMBOL_TEXT_FONT)      # the export writes the same family
        f.setPixelSize(max(1, round(t["size"])))
        painter.setFont(f)
        painter.save()
        painter.translate(t["x"], t["y"])
        painter.setTransform(ct, True)
        # Centred horizontally AND vertically on the anchor point, so the counter
        # transform pivots on the glyph centre — the text stays put (just upright)
        # under any rotation/mirror.  The previews render through the same path
        # (paint_symbol) so the canvas and previews match exactly.
        painter.drawText(QRectF(-100.0, -100.0, 200.0, 200.0),
                         Qt.AlignCenter, content)
        painter.restore()
    painter.restore()


def paint_symbol(painter, svg_bytes: bytes, rect: QRectF, style=None) -> None:
    """Render a symbol (artwork + centred embedded text, default orientation)
    into ``rect`` of ``painter``, preserving aspect ratio.

    Shared by the palette icons and the place-symbol preview so they render the
    embedded text identically to the canvas (ComponentItem.paint)."""
    style = style or default_style()
    stripped, frags = _split_symbol_latex(svg_bytes)
    stripped, texts = _split_symbol_text(stripped)
    renderer = QSvgRenderer(QByteArray(_apply_symbol_colors(stripped, style)))
    vb = renderer.viewBoxF()
    if vb.width() <= 0 or vb.height() <= 0:
        return
    sc = min(rect.width() / vb.width(), rect.height() / vb.height())
    w, h = vb.width() * sc, vb.height() * sc
    ox = rect.x() + (rect.width() - w) / 2.0
    oy = rect.y() + (rect.height() - h) / 2.0
    renderer.render(painter, QRectF(ox, oy, w, h))
    painter.save()
    painter.translate(ox, oy)
    painter.scale(sc, sc)
    painter.translate(-vb.left(), -vb.top())
    draw_symbol_texts(painter, texts, 0.0, False, False, style=style)
    draw_symbol_latex(painter, frags, 0.0, False, False, style=style)
    painter.restore()


# ── symbol metadata ───────────────────────────────────────────────────────────
# A placed component's metadata (pins, model, params, …) is a property of the
# symbol DEFINITION in its schematic's own library: every panel owns a
# SymbolLibrary (with the schematic's frozen .symbols overlay), and each
# ComponentItem holds the Symbol record it was placed from.  There is no
# process-global symbol namespace — two open schematics may define the same
# symbol name differently without affecting each other.

# Fixed params for power symbols (ground, port) — {symbol: {param: default}}.
# These carry no SLiCAP model, so their editable field is supplied here.
# Genuine constants (part of the program, not of any schematic).
_SYMBOL_FIXED_PARAMS: dict[str, dict[str, str]] = {
    "0":    {"name": "0"},
    "port": {"name": ""},
}

# The node symbols: no element, no refdes; their "name" is a NET name and
# is shown as one (net label font and colour, on screen and in the export;
# Anton, 2026-09-30: the ground's "0" ignored the net label colour).
NODE_SYMBOLS = frozenset(_SYMBOL_FIXED_PARAMS)


def fixed_params_for_symbol(symbol_name: str) -> dict[str, str]:
    """Return a default params dict for power symbols (ground, port)."""
    return dict(_SYMBOL_FIXED_PARAMS.get(symbol_name, {}))


def strip_braces(value: str) -> str:
    """Remove a single pair of surrounding {…} braces, if present.

    Parameter values/expressions are stored and edited *without* braces — the
    braces are a netlist-syntax detail the program adds, never something the
    user types (see wrap_braces)."""
    s = value.strip()
    if s.startswith("{") and s.endswith("}"):
        return s[1:-1].strip()
    return s


# ── derived labels ─────────────────────────────────────────────────────────
# A derived label shows a value the editor computes or a run produced, not
# one the user entered: the operating-point current of an NGspice source
# or inductor, the clock frequencies of a system diagram. ONE text form and
# ONE style for all of them (Anton, 2026-11-17): "name: value" in the bias
# font and colour. "name: —" is greyed and italic while the value is not
# available. A value is greyed and italic while it is stale or provisional
# (the master tick of a clock scheme before a block is clocked). Italic for
# a stale value is decided (Anton, 2026-11-22). The export writes the same
# face (export._font_face). A derived label never shows "?", which marks a
# value the user must enter.

def _derived_text(derived) -> str:
    name, value, _stale = derived
    return "%s: %s" % (name, "—" if value is None else value)


def _derived_style(derived, style):
    from PySide6.QtGui import QFont as _QFont
    _name, value, stale = derived
    dimmed = value is None or stale
    font = _QFont(style.BIAS_FONT)
    font.setItalic(dimmed)
    return font, (QColor("#909090") if dimmed else style.BIAS_COLOR)


def wrap_braces(value: str) -> str:
    """Wrap a parameter value in {…} unless already wrapped; empty stays empty.

    In a SLiCAP netlist every parameter value/expression is enclosed in curly
    braces. The user enters the bare expression; the netlist writer and LaTeX
    renderer add the braces via this helper."""
    s = value.strip()
    # A bare "?" is an unset-value reminder, not an expression — never brace it
    # (and netlist generation rejects it before output anyway).
    if not s or s == "?" or (s.startswith("{") and s.endswith("}")):
        return s
    return "{" + s + "}"

def migrate_source_value(params: dict, prop_display: dict,
                         prop_offsets: dict) -> None:
    """Migrate an NGspice V/I source saved before 2026-11-07, in place.

    The symbol's generic ``value`` field was a second key for the DC value
    next to the stimuli dialog's ``dc``. A real value moves to ``dc`` when
    ``dc`` is absent, with its label flags and position; the ``?``
    reminder of an unset value is dropped. The dialog's ``ac`` and ``tran``
    keys are unchanged."""
    if "value" not in params:
        return
    value = params.pop("value", "").strip()
    flags = prop_display.pop("value", None)
    offset = prop_offsets.pop("value", None)
    if value and value != "?" and not params.get("dc", "").strip():
        params["dc"] = value
        if flags is not None:
            prop_display.setdefault("dc", flags)
        if offset is not None:
            prop_offsets.setdefault("dc", offset)


def _vi_stimuli_display(key: str, params: dict) -> "tuple[str, list[tuple[str,str]]]":
    """Return (prefix, pairs) for render_stimuli_label from canonical V/I source params.

    Called from update_labels() when displaying dc/ac/tran for a V or I source."""
    if key == "dc":
        val = params.get("dc", "").strip()
        return "dc:", [("DC", val)] if val else []
    if key == "ac":
        ac    = params.get("ac", "").strip()
        parts = ac.split()
        pairs = [("MAG", parts[0])] if parts else []
        if len(parts) > 1:
            pairs.append(("PHASE", parts[1]))
        return "ac:", pairs
    if key == "tran":
        from .source_stimuli_dialog import _WAVEFORMS
        wf_type = params.get("_tran_type", "PULSE")
        if wf_type == "PWL":
            path  = params.get("_pwl_file", "")
            pairs = [("file", path)] if path else []
            r  = params.get("_pwl_r",  "")
            td = params.get("_pwl_td", "")
            if r:  pairs.append(("r",  r))
            if td: pairs.append(("td", td))
        else:
            wf_dict = {n: f for n, f in _WAVEFORMS}
            fields  = wf_dict.get(wf_type, [])
            pairs   = []
            for f in fields:
                v = params.get(f"_{wf_type.lower()}_{f.lower()}", "").strip()
                if v:
                    pairs.append((f, v))
        return wf_type.lower() + ":", pairs
    return "", []


_DEFAULT_LABEL_Y0   = -10
_DEFAULT_LABEL_STEP = 10   # line spacing (scene units) between attribute labels
_LABEL_MARGIN       = 5    # gap between symbol right edge and first label column


def _discard_label(lbl) -> None:
    """Delete a property label for good.

    ``setParentItem(None)`` does NOT remove an item from the scene - it
    re-parents it to the TOP LEVEL, where the scene keeps owning it and it
    keeps painting.  Rebuilding the labels therefore left a GHOST behind: an
    old label lingering at its old position.  It stayed invisible while the
    re-rendered label was identical, and became visible the moment the
    rendering changed - which is why a value with a syntax error showed up
    twice (Anton, 2026-08-16).  The scene must remove it explicitly.
    """
    scene = lbl.scene()
    lbl.setParentItem(None)
    if scene is not None:
        scene.removeItem(lbl)


class _PropertyLabel(QGraphicsItem):
    """
    Movable label for one component property — supports plain text and SVG modes.

    In SVG mode (a rendered LaTeX expression) the SVG is drawn at the style's
    LATEX_SCALE of its natural size; an optional prefix string is drawn
    as plain text immediately to the left.

    Freely draggable (no snap) as a child of ComponentItem.
    Counter-rotated by the parent so characters always stay upright.
    """

    def __init__(self, prop_key: str, parent: "ComponentItem"):
        super().__init__(parent)
        self.prop_key = prop_key
        self._text: str = ""
        self._svg_renderer: QSvgRenderer | None = None
        self._svg_bytes: bytes = b""        # kept for SVG export
        self._svg_rect: QRectF = QRectF()   # scaled draw rect, centered at (0,0)
        self._prefix: str = ""              # plain text before the SVG
        self._prefix_w: float = 0.0         # cached width of prefix string
        self.setFlag(QGraphicsItem.ItemIsMovable)
        # Selectable like a component (Anton, 2026-09-13; designed 2026-08-04):
        # a rubber band or a Ctrl-click collects labels, and the scene's
        # drag (selection_drag) moves the selection together - a label
        # whose component is selected too rides with it, so nothing moves
        # twice. The scene keeps the rules: Delete on a label HIDES it,
        # labels never rotate, copy and cut ignore them, a label move is
        # one undo step.
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)
        self.setAcceptedMouseButtons(Qt.LeftButton)

    def itemChange(self, change, value):
        p = self.parentItem()
        if p is not None:
            if change == QGraphicsItem.ItemPositionChange:
                # The parent's boundingRect includes this label and the
                # leader line to it; Qt must learn that BEFORE the move, or
                # it erases only the old rectangle and a fast drag leaves
                # the leader's picture behind (Anton, 2026-09-25).
                p.prepareGeometryChange()
            if change in (QGraphicsItem.ItemPositionChange,
                          QGraphicsItem.ItemPositionHasChanged):
                p.update()
        return super().itemChange(change, value)

    def drag_started(self) -> None:
        """The scene pressed this label (selection_drag): its leader line
        shows while the button is down, without selecting the parent."""
        p = self.parentItem()
        if p is not None:
            p._active_label_key = self.prop_key
            p._show_leaders = True
            p.update()

    def drag_ended(self) -> None:
        p = self.parentItem()
        if p is not None:
            p._show_leaders = False
            p.update()

    # ── public setters ────────────────────────────────────────────────────────

    def _announce_geometry_change(self) -> None:
        """Before the rectangle changes: this label's and the parent's,
        whose boundingRect unites its labels'. Qt removes an item from
        its spatial index by the rectangle reported NOW, so this must
        come before any state that boundingRect() reads is changed (see
        ComponentItem.h_flip)."""
        self.prepareGeometryChange()
        p = self.parentItem()
        if p is not None:
            p.prepareGeometryChange()

    def set_text(self, text: str) -> None:
        self._announce_geometry_change()
        self._text = text
        self._svg_renderer = None
        self._svg_bytes = b""
        self._svg_rect = QRectF()
        self._prefix = ""
        self._prefix_w = 0.0

    def set_svg(self, svg_bytes: bytes, prefix: str = "") -> None:
        # ``svg_bytes`` is the render in document black (kept for the export);
        # on screen the label takes the colour of its kind from the display
        # style (refdes: label colour, parameter: parameter colour), the one
        # place where a LaTeX label is coloured (Anton, 2026-09-27).
        from .latex_label import recolor_svg
        _, color = self._font_and_color()
        renderer = QSvgRenderer(QByteArray(recolor_svg(svg_bytes, color.name())))
        self._announce_geometry_change()
        if not renderer.isValid():
            self._svg_renderer = None
            self._svg_bytes = b""
            return
        vb = renderer.viewBoxF()
        from .config import LATEX_UNITS_PER_PT
        scale = style_of(self).LATEX_SCALE / 100.0 * LATEX_UNITS_PER_PT
        svg_w = vb.width() * scale
        svg_h = vb.height() * scale
        font, _ = self._font_and_color()
        fm = QFontMetricsF(font)
        prefix_w = (fm.horizontalAdvance(prefix) + fm.horizontalAdvance(" ") * 0.25) if prefix else 0.0
        # Bottom-aligned: y=0 is the bottom edge (matches text-mode baseline).
        self._svg_renderer = renderer
        self._svg_bytes = svg_bytes
        self._svg_rect = QRectF(prefix_w, -svg_h, svg_w, svg_h)
        self._prefix = prefix
        self._prefix_w = prefix_w
        self._text = ""

    # ── QGraphicsItem interface ───────────────────────────────────────────────

    def _h_flipped(self) -> bool:
        p = self.parentItem()
        return p is not None and getattr(p, 'h_flip', False)

    def _font_and_color(self, style=None):
        """Return (font, color) appropriate for this label's property key,
        from the display style, or from *style* when given (the export
        passes the document style)."""
        style = style or style_of(self)
        if self.prop_key == "refdes":
            return style.COMP_LABEL_FONT, style.COMP_LABEL_COLOR
        parent = self.parentItem()
        if (self.prop_key == "name" and parent is not None
                and parent.symbol_name in NODE_SYMBOLS):
            return style.NET_LABEL_FONT, style.NET_LABEL_COLOR
        derived = parent._derived(self.prop_key) if parent is not None else None
        if derived is not None:
            return _derived_style(derived, style)
        return style.COMP_PARAM_FONT, style.COMP_PARAM_COLOR

    def content_rect(self) -> QRectF:
        """The text or LaTeX extent; the selection frame is drawn on it."""
        hf = self._h_flipped()
        if self._svg_renderer is not None:
            total_w = self._prefix_w + self._svg_rect.width()
            r = self._svg_rect
            x0 = -total_w if hf else 0.0
            return QRectF(x0, r.top(), total_w, r.height())
        if not self._text:
            return QRectF()
        font, _ = self._font_and_color()
        fm = QFontMetricsF(font)
        w = fm.horizontalAdvance(self._text)
        x0 = -w if hf else 0.0
        return QRectF(x0, -fm.ascent(), w, fm.ascent() + fm.descent())

    def boundingRect(self) -> QRectF:
        r = self.content_rect()
        if r.isNull():
            return r
        m = SELECTION_MARGIN
        return r.adjusted(-m, -m, m, m)

    def paint(self, painter: QPainter, option, widget=None):
        hf = self._h_flipped()
        font, color = self._font_and_color()
        if self.isSelected():
            # Same selection mark as a net label: a thin box, no Qt
            # default indicator (labels draw their own text/SVG).
            painter.save()
            painter.setPen(selection_pen())
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(self.content_rect())
            painter.restore()
        painter.setFont(font)
        painter.setPen(QPen(color))
        if self._svg_renderer is not None:
            # LaTeX SVG rendering — font settings don't apply to the SVG itself,
            # only to any plain-text prefix drawn alongside it.
            total_w = self._prefix_w + self._svg_rect.width()
            x0 = -total_w if hf else 0.0
            if self._prefix:
                fm = QFontMetricsF(font)
                svg_center_y = self._svg_rect.top() + self._svg_rect.height() / 2
                baseline_y = svg_center_y + (fm.ascent() - fm.descent()) / 2
                painter.drawText(QPointF(x0, baseline_y), self._prefix)
            svg_x = x0 + self._prefix_w
            r = self._svg_rect
            self._svg_renderer.render(
                painter,
                QRectF(svg_x, r.top(), r.width(), r.height()),
            )
        elif self._text:
            fm = QFontMetricsF(font)
            w = fm.horizontalAdvance(self._text)
            x0 = -w if hf else 0.0
            painter.drawText(QPointF(x0, 0), self._text)


def _apply_symbol_colors(svg_bytes: bytes, style=None) -> bytes:
    """
    Substitute configurable symbol colours into raw SVG bytes.

    Explicit stroke="black" and fill="black" (arrowheads, dots) are replaced
    with the style's SYMBOL_STROKE_COLOR.  <text> elements that have no
    explicit fill get one added so they render in SYMBOL_TEXT_COLOR.
    """
    style = style or default_style()
    stroke = style.SYMBOL_STROKE_COLOR.name()
    text_c = style.SYMBOL_TEXT_COLOR.name()
    svg = svg_bytes.decode("utf-8", errors="replace")
    svg = svg.replace('stroke="black"', f'stroke="{stroke}"')
    svg = svg.replace('fill="black"',   f'fill="{stroke}"')
    # Add fill to <text> elements (they carry no explicit fill in the symbols).
    svg = svg.replace("<text ", f'<text fill="{text_c}" ')
    return svg.encode("utf-8")


class _ViewBoxSvgItem(QGraphicsSvgItem):
    """
    QGraphicsSvgItem whose local origin matches SVG coordinate (0,0).

    boundingRect() returns viewBoxF() so the origin equals the SVG's (0,0).
    paint() calls renderer.render() directly because the C++ vtable does not
    dispatch to the Python override of boundingRect().
    """

    def __init__(self, svg_bytes: bytes, style=None):
        super().__init__()
        self._renderer = QSvgRenderer(QByteArray(_apply_symbol_colors(svg_bytes, style)))
        self.setSharedRenderer(self._renderer)

    def boundingRect(self):
        return self._renderer.viewBoxF()

    def paint(self, painter, option, widget=None):
        painter.setRenderHint(QPainter.Antialiasing)
        self._renderer.render(painter, self._renderer.viewBoxF())


def make_ghost(svg_bytes: bytes, style=None) -> _ViewBoxSvgItem:
    """Semi-transparent drag preview used during placement mode. *style*
    is the DISPLAY style (config.display_style): a ghost coloured with the
    document style was black on the dark canvas (a user's report on
    6.1.0, 2026-10-09)."""
    item = _ViewBoxSvgItem(svg_bytes, style)
    item.setOpacity(0.4)
    item.setAcceptedMouseButtons(Qt.NoButton)
    return item


class ComponentItem(_ViewBoxSvgItem):
    GRID_CRITICAL = True      # always snaps: connectivity (config.snap_pos)
    """
    A single placed component on the schematic canvas.

    symbol_name  : key into the symbol library (e.g. "resistor")
    instance_id  : unique label on this schematic (e.g. "R1")

    prop_display maps each property key to (show_value, show_name):
      show_value=False          → no label for this property
      show_value=True, show_name=False  → displays the value only  (e.g. "1k")
      show_value=True, show_name=True   → displays "name: value"   (e.g. "value: 1k")
    """

    def __init__(self, symbol, instance_id: str, svg_bytes: bytes | None = None):
        # ``symbol`` is the Symbol record from the SCHEMATIC'S OWN library —
        # the component keeps it, so its metadata never depends on any other
        # open schematic's symbol definitions.
        if svg_bytes is None:
            svg_bytes = symbol.svg
        stripped, frags = _split_symbol_latex(svg_bytes)
        stripped, texts = _split_symbol_text(stripped)
        super().__init__(stripped)
        self.symbol       = symbol
        self.symbol_name  = symbol.name
        self.instance_id  = instance_id
        self._svg_bytes   = stripped
        # Embedded symbol text and baked LaTeX labels, drawn in paint()/export
        # under the readable-orientation rule (not in the artwork).
        self.symbol_texts = texts
        self.symbol_latex = frags
        self.model: str   = symbol.model
        self.params: dict[str, str] = (dict(symbol.param_defaults)
                                       or fixed_params_for_symbol(symbol.name))
        _is_sub = symbol.prefix == "X"
        self.refs: list[str] = [] if _is_sub else ["?"] * len(symbol.refs)
        # Ground and port are power symbols — show net name, never refdes
        _show_refdes = symbol.name not in NODE_SYMBOLS
        self.prop_display: dict[str, tuple[bool, bool]] = {"refdes": (_show_refdes, False)}
        # Parameter default visibility comes from the symbol's data-params.
        for pname in self.params:
            if not pname.startswith("_"):
                self.prop_display[pname] = symbol.param_display.get(pname, (False, False))
        # References are shown by default.
        for i in range(len(symbol.refs)):
            self.prop_display[f"ref {i + 1}"] = (True, False)
        # The model is shown per the symbol's data-model flag (subcircuit blocks
        # and "?" reminders set it, e.g. data-model="?|1").
        if self.model:
            self.prop_display["model"] = (symbol.model_show, False)
        # Ground/port net-name visibility now comes from the symbol's
        # data-params (name|default|show_name|show_value), like every other
        # field — no hardcoded override here.
        self.prop_offsets: dict[str, tuple[float, float]] = {}
        self._labels: dict[str, _PropertyLabel] = {}
        self._h_flip: bool = False
        self._v_flip: bool = False
        # Key of the label the user last clicked, or None.  Drives the dashed
        # leader line: a clicked attribute shows only its own line; selecting the
        # component body (no active label) shows lines to all attributes.
        self._active_label_key: "str | None" = None
        self._show_leaders: bool = False   # True while a child label is being dragged
        self.setFlag(QGraphicsItem.ItemIsSelectable)
        self.setFlag(QGraphicsItem.ItemIsMovable)
        self.setFlag(QGraphicsItem.ItemSendsGeometryChanges)
        self.setZValue(config.Z_COMPONENT)   # above wires so labels stay selectable
        # Indices of pins with nothing connected to them — drawn as grey markers.
        # Starts with all pins unconnected; the scene refreshes this on every
        # topology change (via _sync_junctions → _refresh_pin_markers).
        self._unconnected_pins: set[int] = set(range(len(symbol.pins)))
        self.update_labels()

    # ── symbol metadata (from this schematic's own library) ────────────────────

    @property
    def prefix(self) -> str:
        """Refdes prefix of this component's symbol (e.g. 'R', 'X')."""
        return self.symbol.prefix

    def pin_positions(self) -> list:
        """Pin coordinates in node order, in symbol-local units."""
        return list(self.symbol.pins)

    def node_names(self) -> list:
        """SLiCAP node names in pin order."""
        return list(self.symbol.nodes)

    def tight_rect(self) -> tuple:
        """The symbol's selection box (x, y, w, h)."""
        return self.symbol.select_box

    def ref_count(self) -> int:
        """Number of element references this symbol requires."""
        return len(self.symbol.refs)

    def available_models(self) -> list:
        """The SLiCAP model(s) for this symbol — at most one (data-model)."""
        return [self.symbol.model] if self.symbol.model else []

    def default_params(self) -> dict:
        """Params dict with the symbol's default values (order preserved)."""
        return dict(self.symbol.param_defaults)

    # ── flip / rotation ───────────────────────────────────────────────────────

    def _flip_transform(self) -> QTransform:
        """Scale transform that represents the current flip state."""
        return QTransform().scale(
            -1.0 if self.h_flip else 1.0,
            -1.0 if self.v_flip else 1.0,
        )

    # The flip flags are properties because a label's boundingRect depends
    # on them (_PropertyLabel.content_rect puts the text left of the anchor
    # when the parent is mirrored). Qt's spatial index removes an item by
    # the rectangle it reports at the time of prepareGeometryChange(), so
    # the change must be announced BEFORE the flag changes, or the index
    # keeps the label at its old place and, once the label is discarded
    # and freed, dereferences a dangling pointer on the next hover. That
    # was the segmentation fault after Mirror + Properties (Anton,
    # 2026-10-10; a student's reports on 6.1.0). Announcing in
    # apply_transform() was considered and REJECTED: every caller sets the
    # flag first, so by then the label already reports its new rectangle.
    @property
    def h_flip(self) -> bool:
        return self._h_flip

    @h_flip.setter
    def h_flip(self, value: bool) -> None:
        if bool(value) != self._h_flip:
            self._announce_label_geometry_change()
            self._save_label_offsets()        # under the old pose; apply_transform() re-places
        self._h_flip = bool(value)

    @property
    def v_flip(self) -> bool:
        return self._v_flip

    @v_flip.setter
    def v_flip(self, value: bool) -> None:
        if bool(value) != self._v_flip:
            self._announce_label_geometry_change()
            self._save_label_offsets()
        self._v_flip = bool(value)

    def _announce_label_geometry_change(self) -> None:
        """Tell Qt that this item's and every label's boundingRect is about
        to change: the component's rectangle unites its labels'."""
        self.prepareGeometryChange()
        for lbl in self._labels.values():
            lbl.prepareGeometryChange()

    def apply_transform(self) -> None:
        """Apply h_flip / v_flip to the item, counter-transform all labels
        and put them back beside the symbol's footprint (see _label_frame)."""
        self.setTransform(self._flip_transform())
        ct = _counter_transform(self.rotation(), self.h_flip, self.v_flip)
        for lbl in self._labels.values():
            lbl.setTransform(ct)
        self._place_labels()

    # ── label placement ───────────────────────────────────────────────────────
    #
    # A label offset (prop_offsets) is measured in SCREEN orientation from
    # the label corner of the symbol's footprint: the top-right corner of
    # the box the turned symbol covers, or the top-left one of a mirrored
    # symbol, dx growing away from the symbol and dy growing downwards.
    # So a turned or vertically flipped component carries its labels
    # beside it as if it stood upright, reading top-down, and a mirrored
    # one has them on its other side. Offsets in the component's own frame
    # were tried and REPLACED (Anton, 2026-10-21): the column of labels
    # turned into a row of overlapping upright texts on every turned
    # component. Files from before carry "label_offsets": "local"; the
    # scene converts them with _label_offset() when they are read.

    def _label_frame(self):
        """(corner_x, corner_y, sx, sy): the label corner relative to the
        item's position, and the directions of dx and dy, in the parent's
        frame."""
        fp = self.mapRectToParent(QRectF(*self.symbol.select_box))
        fp.translate(-self.pos())
        sx = -1.0 if self.h_flip else 1.0
        return (fp.left() if self.h_flip else fp.right(), fp.top(), sx, 1.0)

    def _label_local(self, offset) -> QPointF:
        """The local position of a label with the stored *offset*."""
        cx, cy, sx, sy = self._label_frame()
        rel = QPointF(cx + sx * float(offset[0]), cy + sy * float(offset[1]))
        inv, _ok = self.sceneTransform().inverted()
        return inv.map(self.pos() + rel)

    def _label_offset(self, local: QPointF) -> tuple:
        """The stored offset of a label at the local position *local*."""
        cx, cy, sx, sy = self._label_frame()
        rel = self.sceneTransform().map(local) - self.pos()
        return (sx * (rel.x() - cx), sy * (rel.y() - cy))

    def _place_labels(self) -> None:
        """Put every label where its stored offset says, for the current
        turn and flips."""
        for key, lbl in self._labels.items():
            off = self.prop_offsets.get(key)
            if off is not None:
                lbl.setPos(self._label_local(off))

    def _default_label_offset(self, i: int) -> tuple:
        """The default offset of the i-th label: a column just right of
        the symbol, the first line level with the old fixed start, so that
        an upright component looks as it always did."""
        _x0, y0, _w, _h = self.symbol.select_box
        return (_LABEL_MARGIN, _DEFAULT_LABEL_Y0 + i * _DEFAULT_LABEL_STEP - y0)

    def _all_prop_keys(self) -> list[str]:
        """Ordered list of every key that can be displayed as a label, in the
        on-canvas stacking order: refdes, references, model, then parameters.
        Internal params (starting with '_') are excluded — they are never shown."""
        keys = ["refdes"]
        keys += [f"ref {i + 1}" for i in range(self.ref_count())]
        if self.model:
            keys.append("model")
        keys += [k for k in self.params if not k.startswith("_")]
        # DC operating-point current annotation (NGspice back-annotation):
        # i(<refdes>) exists in an op run for independent V-sources and
        # inductors (both MNA unknowns). Shown only when the Properties
        # dialog enabled it (prop_display); never offered elsewhere.
        if self.symbol.prefix in ("V", "L"):
            keys.append("dc_current")
        # Derived, read-only labels from the scene's annotator (the clock
        # frequencies of a system diagram, 2026-11-17).
        keys += [k for k in self._annotations() if k not in keys]
        return keys

    def _annotations(self) -> dict:
        """The derived labels of this component from the scene's annotator,
        ``{key: value text or None}`` (SchematicScene.refresh_annotations)."""
        scene = self.scene()
        if scene is None:
            return {}
        return getattr(scene, "annotations", {}).get(self.instance_id, {})

    def _prop_value(self, key: str) -> str:
        """Raw value string for a property key."""
        if key == "refdes":
            return self.instance_id
        if key == "model":
            return self.model
        if key.startswith("ref "):
            try:
                idx = int(key.split()[1]) - 1
                return self.refs[idx] if idx < len(self.refs) else ""
            except (ValueError, IndexError):
                return ""
        return self.params.get(key, "")

    def _prop_text(self, key: str) -> str:
        """
        Fallback plain text for a property, honouring prop_display settings.
        For {…} expressions the braces are stripped so the raw expression is
        shown when LaTeX rendering is unavailable.
        Returns "" when nothing should be shown.
        """
        show_val, show_name = self.prop_display.get(key, (False, False))
        if not show_val:
            return ""
        val = self._prop_value(key)
        if not val:
            return ""
        # strip braces for plain-text display of expressions
        display_val = val.strip()
        if display_val.startswith("{") and display_val.endswith("}"):
            display_val = display_val[1:-1].strip()
        return f"{key} = {display_val}" if show_name else display_val

    # ── label management ──────────────────────────────────────────────────────

    def _save_label_offsets(self) -> None:
        """Persist current label positions into prop_offsets (see
        _label_frame for their meaning)."""
        for key, lbl in self._labels.items():
            self.prop_offsets[key] = self._label_offset(lbl.pos())

    def set_prop_offsets(self, offsets: dict) -> None:
        """Restore stored label positions (a file, the clipboard): the
        labels the constructor made at the default positions are
        discarded first, because update_labels() begins by saving the
        current label positions into prop_offsets and would otherwise
        overwrite the restored ones. The paste path assigned prop_offsets
        directly and lost every moved label (a user's report on 6.1.0,
        2026-10-09); the file loader had the discard inline."""
        for lbl in list(self._labels.values()):
            _discard_label(lbl)           # never orphan: see _discard_label
        self._labels.clear()
        self.prop_offsets = {k: tuple(v) for k, v in offsets.items()}

    def update_labels(self) -> None:
        """Rebuild visible property labels from prop_display.

        In a schematic that renders LaTeX in the background (the editor's:
        SchematicScene.latex_in_background), a label whose picture is not
        in the render cache shows its plain text, and the scene calls this
        again when the worker has made the picture (SchematicScene.
        await_labels; Anton, 2026-11-20: "With MikTeX it can be really slow
        so users think it locks up")."""
        scene = self.scene()
        if scene is None or not getattr(scene, "latex_in_background", False):
            self._build_labels()
            return
        from .latex_label import cache_dir_of, deferred_renders
        with deferred_renders(cache_dir_of(self)) as deferred:
            self._build_labels()
        if deferred.paths:
            scene.await_labels(self, deferred.cache)

    def _build_labels(self) -> None:
        """The labels of update_labels(), rendered or as plain text."""
        from .latex_label import (
            LATEX_INSTALLED, cache_dir_of, is_expression,
            render_expression, render_name_eq_value,
        )

        style = style_of(self)
        # LaTeX labels need the system tools AND this schematic's preference;
        # renders land in this schematic's own cache sidecar. BEFORE the
        # item is in a scene the labels stay plain text: a pre-scene render
        # would go to the SESSION temp (cache misses — one pdflatex per
        # label, ~10 s per schematic load, Anton 2026-07-12); the
        # scene-entry hook re-runs this with the schematic's own cache.
        use_latex = (LATEX_INSTALLED and style.LATEX_RENDERING_ENABLED
                     and self.scene() is not None)
        cache = cache_dir_of(self)
        # An NGspice value can be an NGspice expression, I(V1) for example. It
        # does not parse as a SLiCAP expression, its label is the plain text,
        # and that is no error to report (Anton, 2026-12-17).
        report = getattr(self.scene(), "sch_type", "slicap") != "ngspice"

        self._save_label_offsets()

        # The component's boundingRect unites its labels': announce the
        # rebuild before the old labels go (see the flip properties).
        self.prepareGeometryChange()
        for lbl in list(self._labels.values()):
            _discard_label(lbl)
        self._labels.clear()

        # Ensure an offset exists for every known property. A new label
        # follows its siblings: it goes one line under the previous label,
        # in that label's column, so that a parameter added later (the
        # fields of another waveform of a signal source) lands where the
        # user keeps the labels and not in the default column they were
        # dragged away from (Anton, 2026-11-17: "a mess"). With nothing
        # moved this equals the default column.
        prev = None
        for i, key in enumerate(self._all_prop_keys()):
            if key not in self.prop_offsets:
                if prev in self.prop_offsets:
                    px, py = self.prop_offsets[prev]
                    self.prop_offsets[key] = (px, py + _DEFAULT_LABEL_STEP)
                else:
                    self.prop_offsets[key] = self._default_label_offset(i)
            prev = key

        annotations = self._annotations()
        for key in self._all_prop_keys():
            show_val, show_name = self.prop_display.get(key, (key in annotations, False))
            # (a derived label shows unless the user hid it; dc_current is
            # offered to the Properties dialog and shown only when enabled)
            if not show_val:
                continue

            derived = self._derived(key)
            if derived is not None:
                lbl = _PropertyLabel(key, self)
                lbl.set_text(_derived_text(derived))
                if key == "dc_current":
                    lbl.setToolTip(
                        "DC operating-point current i(%s) — NGspice convention: "
                        "measured INTO the + terminal (a source driving a load "
                        "reads negative)" % self.instance_id)
                lbl.setPos(self._label_local(self.prop_offsets[key]))
                lbl.setTransform(_counter_transform(self.rotation(),
                                                    self.h_flip, self.v_flip))
                self._labels[key] = lbl
                continue

            raw_val = self._prop_value(key)
            if not raw_val:
                continue

            lbl = _PropertyLabel(key, self)

            # V/I source stimuli labels: dc, ac, tran displayed as formatted labels
            # generated on-the-fly from the canonical param values. NGspice
            # schematics only: in a SLiCAP schematic 'dc' is an ordinary
            # attribute like 'value', 'dcvar' and 'noise' and takes the generic
            # name = value path below (Anton, 2026-09-13: the current source of
            # the manual's transimpedance example showed 'dc: DC = -I_D').
            ngspice = getattr(self.scene(), "sch_type", "slicap") == "ngspice"
            if ngspice and self.symbol.prefix in ("V", "I") and key in ("dc", "ac", "tran"):
                from .latex_label import render_stimuli_label
                pfx, pairs = _vi_stimuli_display(key, self.params)
                svg = (render_stimuli_label(pfx, pairs, cache_dir=cache, report=report)
                       if use_latex else None)
                if svg is not None:
                    lbl.set_svg(svg)
                else:
                    text = pfx + "|".join(f"{pn}={pv}" for pn, pv in pairs)
                    lbl.set_text(text or raw_val)
                lbl.setPos(self._label_local(self.prop_offsets[key]))
                lbl.setTransform(_counter_transform(self.rotation(), self.h_flip, self.v_flip))
                self._labels[key] = lbl
                continue

            # Parameter values are LaTeX expressions by default: the user enters
            # the bare expression and the braces that mark it as an expression
            # are added here for rendering (refdes/model/refs are left as-is).
            # Power symbols' "name" param is a net name, not an expression, and
            # a symbol declares its other name-valued parameters (data-names).
            is_param = (key in self.params and self.symbol_name not in NODE_SYMBOLS
                        and key not in self.symbol.name_params)
            render_val = wrap_braces(raw_val) if is_param else raw_val

            if is_expression(render_val):
                if not use_latex:
                    svg = None
                elif show_name:
                    svg = render_name_eq_value(key, render_val, cache_dir=cache,
                                                 report=report)
                else:
                    svg = render_expression(render_val, cache_dir=cache,
                                             report=report)
                if svg is not None:
                    lbl.set_svg(svg)
                else:
                    lbl.set_text(self._prop_text(key))
            elif ((key == "refdes" or key.startswith("ref "))
                  and style.COMP_LABEL_LATEX and use_latex):
                # IEEE-style element identifiers: refdes through the SLiCAP
                # LaTeX chokepoint, optionally upright bold; the colour is
                # applied in set_svg like for every LaTeX label.
                # The referenced elements of F, H, HZ and K ('ref n') are
                # element identifiers too and take the same path, so every
                # refdes on the canvas looks the same (Anton, 2026-09-13).
                from .latex_label import render_refdes
                show_name = self.prop_display.get(key, (False, False))[1]
                svg = render_refdes(raw_val, style.COMP_LABEL_LATEX_BOLD,
                                    cache_dir=cache,
                                    name=key if show_name else None)
                if svg is not None:
                    lbl.set_svg(svg)
                else:
                    lbl.set_text(self._prop_text(key))
            else:
                lbl.set_text(self._prop_text(key))

            lbl.setPos(self._label_local(self.prop_offsets[key]))
            lbl.setTransform(_counter_transform(self.rotation(), self.h_flip, self.v_flip))
            self._labels[key] = lbl

    def _derived(self, key):
        """The derived label *key* as ``(name, value text or None, stale)``
        for _derived_text and _derived_style, or None when *key* is not a
        derived label. ``dc_current`` comes from the scene's op store
        (placeholder until an unstepped op run made values available,
        stale after a netlist-relevant edit); every other derived label
        from the scene's annotator (SchematicScene.refresh_annotations)."""
        scene = self.scene()
        if key == "dc_current":
            value = (scene.dc_current(self.instance_id)
                     if hasattr(scene, "dc_current") else None)
            if value is not None:
                from SLiCAP.SLiCAPlex import _eng_notation
                value = _eng_notation(value, style_of(self).BIAS_DIGITS)
            return ("I", value, getattr(scene, "op_stale", False))
        annotations = self._annotations()
        if key in annotations:
            value = annotations[key]
            if isinstance(value, tuple):         # (text, True): provisional
                return (key, value[0], bool(value[1]))
            return (key, value, False)
        return None

    def refresh_svg_labels(self) -> None:
        """Re-scale all SVG-mode labels using the style's LABEL/PARAM SVG heights.

        Re-uses cached SVG bytes so no LaTeX recompilation happens.
        """
        for lbl in self._labels.values():
            if lbl._svg_bytes:
                lbl.set_svg(lbl._svg_bytes, lbl._prefix)
        self.update()

    # ── geometry ──────────────────────────────────────────────────────────────

    def boundingRect(self):
        br = super().boundingRect()
        for lbl in self._labels.values():
            br = br.united(lbl.mapRectToParent(lbl.boundingRect()))
        # Always include the pin-marker squares so they're never clipped; kept
        # independent of connection state so toggling a marker is just an update().
        size = style_of(self).HANDLE_SIZE
        h = size / 2.0
        for lx, ly in self.symbol.pins:
            br = br.united(QRectF(lx - h, ly - h, size, size))
        m = SELECTION_MARGIN               # the selection frame on select_box
        return br.adjusted(-m, -m, m, m)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        path.addRect(QRectF(*self.symbol.select_box))
        return path

    def pin_scene_pos(self) -> list[QPointF]:
        """World positions of all pins, in node order."""
        return [
            self.mapToScene(QPointF(lx, ly))
            for lx, ly in self.symbol.pins
        ]

    def reload_symbol(self, symbol) -> None:
        """Swap this instance's symbol for a freshly loaded definition
        (artwork AND metadata — the component keeps its own Symbol record).

        Connections are deliberately NOT re-derived: pins may have moved, so the
        caller (and ultimately the user) is responsible for repairing wiring."""
        self.prepareGeometryChange()
        self.symbol = symbol
        self.symbol_name = symbol.name
        stripped, self.symbol_latex = _split_symbol_latex(symbol.svg)
        stripped, self.symbol_texts = _split_symbol_text(stripped)
        self._svg_bytes = stripped
        self._renderer = QSvgRenderer(
            QByteArray(_apply_symbol_colors(stripped, style_of(self))))
        self.setSharedRenderer(self._renderer)
        # Pin count may have changed; mark every pin unconnected until the scene
        # re-runs connectivity (_sync_junctions) and corrects the markers.
        self._unconnected_pins = set(range(len(symbol.pins)))
        self.update_labels()
        self.update()

    def set_unconnected_pins(self, indices: set[int]) -> None:
        """Record which pin indices have nothing attached (scene calls this)."""
        new = set(indices)
        if new != self._unconnected_pins:
            self._unconnected_pins = new
            self.update()

    def drag_started(self) -> None:
        """The scene pressed the symbol body, not a label (selection_drag):
        the focused attribute is cleared, so all leader lines show again."""
        self._active_label_key = None

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemSceneHasChanged and self.scene() is not None:
            # Style comes from the scene: recolour the artwork and rebuild the
            # labels with the owning schematic's style.
            self._renderer = QSvgRenderer(
                QByteArray(_apply_symbol_colors(self._svg_bytes, style_of(self))))
            self.setSharedRenderer(self._renderer)
            self.update_labels()
        if change == QGraphicsItem.ItemSelectedHasChanged and not value:
            self._active_label_key = None      # deselected → forget focused label
        if change == QGraphicsItem.ItemPositionChange and self.scene():
            # The grid, always: connectivity is computed from the pins. The
            # wires do NOT follow from here: a setPos moves the component
            # and nothing else. The scene's drag (selection_drag) moves
            # the attached wires; the rubber band that lived here ran on
            # every setPos from code and had to be silenced by a scene
            # flag (REMOVED 2026-10-22, 6.4.1).
            return snap(value)
        if change == QGraphicsItem.ItemRotationChange:
            self._save_label_offsets()        # under the old turn
        if change == QGraphicsItem.ItemRotationHasChanged:
            ct = _counter_transform(self.rotation(), self.h_flip, self.v_flip)
            for lbl in self._labels.values():
                lbl.setTransform(ct)
            self._place_labels()
        return super().itemChange(change, value)

    def paint(self, painter, option, widget=None):
        super().paint(painter, option, widget)
        style = style_of(self)

        # Embedded symbol text (+/- markers, noise labels …) and LaTeX labels —
        # drawn on top of the artwork, unmirrored and readable (readable_transform).
        draw_symbol_texts(painter, self.symbol_texts,
                          self.rotation(), self.h_flip, self.v_flip, style=style)
        draw_symbol_latex(painter, self.symbol_latex,
                          self.rotation(), self.h_flip, self.v_flip, style=style)

        # Pin markers — small grey squares on UNCONNECTED pins; they disappear as
        # soon as a wire or another pin connects to the pin (the scene keeps
        # _unconnected_pins in sync). Drawn here so they sit on top of the symbol.
        if self._unconnected_pins:
            pins = self.symbol.pins
            size = style.HANDLE_SIZE
            h = size / 2.0
            painter.save()
            painter.setPen(Qt.NoPen)
            painter.setBrush(style.CONNECTION_COLOR)
            for i in self._unconnected_pins:
                if i < len(pins):
                    lx, ly = pins[i]
                    painter.drawRect(QRectF(lx - h, ly - h, size, size))
            painter.restore()

        # Pin names — only for symbols that opt in via data-show-pinnames (the
        # auto-generated subcircuit boxes, whose shape carries no pin meaning).
        # Each name is counter-transformed so it stays horizontal and unmirrored
        # under any rotation/flip of the block.
        if self.symbol.show_pinnames:
            draw_subckt_pin_names(
                painter,
                self.symbol.nodes,
                self.symbol.pins,
                self.rotation(), self.h_flip, self.v_flip,
                style=style, box=self.symbol.pin_box,
                only=self.symbol.pinnames_shown,
            )

        # Dashed leader lines from the symbol centre to its attribute labels,
        # drawn while the component is selected.  A clicked attribute shows only
        # its own leader; selecting the body (no active label) shows them all.
        if self._labels and ((option.state & QStyle.State_Selected) or self._show_leaders):
            active = self._labels.get(self._active_label_key)
            painter.save()
            painter.setPen(QPen(style.COMP_LABEL_COLOR, 0.5, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            origin = QPointF(0.0, 0.0)
            targets = [active] if active is not None else list(self._labels.values())
            for lbl in targets:
                painter.drawLine(origin, lbl.pos())
            painter.restore()

        if option.state & QStyle.State_Selected:
            painter.save()
            painter.setPen(selection_pen())
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(QRectF(*self.symbol.select_box))
            painter.restore()
