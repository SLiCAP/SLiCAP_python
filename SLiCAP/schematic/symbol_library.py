"""
Symbol library loader.

A symbol is one ``<g id="name">`` element in an SVG ``<defs>`` block.  Every
piece of information the editor needs is carried by the ``<g>`` itself, so a
symbol file is fully self-describing and the editor needs nothing from the
SLiCAP Python package's model tables:

    <g id="CCCS"
       data-prefix="F"                     device-type prefix / refdes letter
       data-nodes="outp outn"              ordered SLiCAP node names
       data-refs="V?"                      referenced elements (CCCS/CCVS/K)
       data-model="F"                      SLiCAP model name
       data-params="value"                 overridable parameter names
       data-names="design"                 parameters whose values are names (plain text)
       data-lines="..."                    the instruction lines of a filter block (free text)
       data-description="..."              shown in Place / Properties dialogs
       data-info="https://..."             clickable help/datasheet link
       data-show-pinnames="true">          draw node names on canvas (block symbols);
                                           a space-separated pin list draws those only
        ...artwork...
        <circle cx="0" cy="-20" r="0.5" class="node" data-node="outp"/>
        <circle cx="0" cy="20"  r="0.5" class="node" data-node="outn"/>
    </g>

Pin positions are read from the ``class="node"`` elements (matched to
``data-nodes`` by ``data-node``); they are always explicit, never guessed.

The select box (= drawn extent) is *computed* from the symbol's own geometry
plus one grid-unit of padding for the outline stroke.  This is a deterministic
calculation, not a guess: it always matches what is actually drawn, and because
the node markers are part of the geometry it is guaranteed to enclose every pin.
A symbol with a node name that has no matching marker, or with no drawable
geometry at all, is malformed and raises SymbolError — such mistakes are
reported, never silently worked around.
"""
import xml.etree.ElementTree as ET
from pathlib import Path

from . import dialects

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)

# Selection margin added on every side of the painted extent.  The painted
# extent already includes each element's stroke (SLiCAPsvgTools accounts for
# stroke width), so this is purely a small breathing space between the artwork
# and the select box / render viewBox — not a stroke compensation.
_BBOX_PAD = 0.5


class SymbolError(ValueError):
    """Raised when a symbol's definition is incomplete or malformed."""


def _first_rect(g_element) -> "tuple | None":
    """(x, y, width, height) of the first <rect> in *g_element*, or None."""
    for el in g_element.iter():
        if isinstance(el.tag, str) and _local(el.tag) == "rect":
            try:
                return tuple(float(el.get(k, "0"))
                             for k in ("x", "y", "width", "height"))
            except ValueError:
                return None
    return None


def _local(tag) -> str:
    """Namespace-stripped tag name; '' for comments (whose tag is callable)."""
    return tag.split("}")[-1] if isinstance(tag, str) else ""


def _f(el, attr: str, default: float = 0.0) -> float:
    try:
        return float(el.get(attr, default))
    except (TypeError, ValueError):
        return default


def _stroke_halfwidth(attrib) -> float:
    stroke = attrib.get("stroke", "none")
    if stroke in ("none", ""):
        return 0.0
    try:
        return float(attrib.get("stroke-width", "1")) / 2.0
    except (TypeError, ValueError):
        return 0.0


def _text_bbox(element, attrib) -> tuple | None:
    try:
        x = float(attrib.get("x", "0"))
        y = float(attrib.get("y", "0"))
        font_size = float(attrib.get("font-size", "10"))
    except (TypeError, ValueError):
        return None
    width = len(element.text or "") * 0.6 * font_size
    anchor = attrib.get("text-anchor", "start")
    if anchor == "middle":
        x0, x1 = x - width / 2.0, x + width / 2.0
    elif anchor == "end":
        x0, x1 = x - width, x
    else:
        x0, x1 = x, x + width
    # Cover both alphabetic and middle-baseline Qt rendering (see SLiCAPsvgTools).
    y0, y1 = y - 0.9 * font_size, y + 0.5 * font_size
    return (x0, y0, x1, y1)


def _element_bbox(el) -> tuple | None:
    """Return (x0, y0, x1, y1) for one SVG element, or None if unrecognised.

    Uses direct arithmetic for simple shapes (avoids svgelements.Line.bbox()
    which raises on degenerate lines in some versions).  Text extents are
    estimated from character count and font-size.  Stroke width is added on
    all sides.
    """
    tag = el.tag.split("}")[-1] if isinstance(el.tag, str) else ""
    a = el.attrib
    bbox = None
    try:
        if tag == "text":
            bbox = _text_bbox(el, a)
        elif tag == "g" and a.get("class") == "latex":
            # A LaTeX label baked by the symbol editor: its box is declared,
            # its children (glyph paths under a transform) are not measured.
            x, y = float(a.get("data-x", 0)), float(a.get("data-y", 0))
            w, h = float(a.get("data-w", 0)), float(a.get("data-h", 0))
            bbox = (x, y, x + w, y + h)
        elif tag == "image":
            x, y = float(a.get("x", 0)), float(a.get("y", 0))
            w, h = float(a.get("width", 0)), float(a.get("height", 0))
            bbox = (x, y, x + w, y + h)
        elif tag == "line":
            x1, y1 = float(a.get("x1", 0)), float(a.get("y1", 0))
            x2, y2 = float(a.get("x2", 0)), float(a.get("y2", 0))
            bbox = (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
        elif tag == "rect":
            x, y = float(a.get("x", 0)), float(a.get("y", 0))
            w, h = float(a.get("width", 0)), float(a.get("height", 0))
            bbox = (x, y, x + w, y + h)
        elif tag == "circle":
            cx, cy, r = float(a.get("cx", 0)), float(a.get("cy", 0)), float(a.get("r", 0))
            bbox = (cx - r, cy - r, cx + r, cy + r)
        elif tag == "ellipse":
            cx, cy = float(a.get("cx", 0)), float(a.get("cy", 0))
            rx, ry = float(a.get("rx", 0)), float(a.get("ry", 0))
            bbox = (cx - rx, cy - ry, cx + rx, cy + ry)
        elif tag in ("polyline", "polygon"):
            coords = [float(v) for v in a.get("points", "").replace(",", " ").split()]
            xs, ys = coords[0::2], coords[1::2]
            if xs and ys:
                bbox = (min(xs), min(ys), max(xs), max(ys))
        elif tag == "path":
            from svgelements import Path as _SvgPath
            bb = _SvgPath(d=a.get("d", "")).bbox()
            if bb and len(bb) == 4:
                bbox = (bb[0], bb[1], bb[2], bb[3])
    except Exception:
        pass
    if bbox is not None:
        hw = _stroke_halfwidth(a)
        if hw:
            x0, y0, x1, y1 = bbox
            bbox = (x0 - hw, y0 - hw, x1 + hw, y1 + hw)
    return bbox


def _geometry_bbox(g_element) -> tuple | None:
    """Union bounding box of all drawable children, or None if there are none."""
    boxes: list = []

    def walk(parent):
        for el in parent:
            if not isinstance(el.tag, str):
                continue
            b = _element_bbox(el)
            if b is not None:
                boxes.append(b)
            if _local(el.tag) == "g" and el.get("class") == "latex":
                continue            # declared box; children not measured
            walk(el)

    walk(g_element)
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _vb_str(rect: tuple) -> str:
    """Format an (x, y, w, h) tuple as an SVG viewBox attribute string."""
    return f"{rect[0]} {rect[1]} {rect[2]} {rect[3]}"


# ── one parsed symbol ─────────────────────────────────────────────────────────

def description_to_html(desc: str) -> str:
    """Render a symbol's data-description as safe HTML for the place/properties
    dialogs: a literal ``\\n`` (and any real newline) becomes a line break, all
    other text is HTML-escaped."""
    import html as _html
    return _html.escape(desc or "").replace("\\n", "<br>").replace("\n", "<br>")


def _parse_model_field(raw: str, source: str, sym: str) -> tuple[str, bool]:
    """Parse ``data-model`` = ``name|show`` into ``(name, show_on_canvas)``.

    An empty/absent attribute means "no model" → ``("", False)``.  The pipe form
    is required; a bare ``name`` (the old format) is rejected so libraries are
    migrated cleanly."""
    raw = (raw or "").strip()
    if not raw:
        return "", False
    if "|" not in raw:
        raise SymbolError(
            f"Symbol '{sym}' in {source}: data-model='{raw}' is not in the "
            f"'name|show' form (e.g. 'C|0' or '?|1')."
        )
    name, _, show = raw.partition("|")
    return name.strip(), show.strip() == "1"


def _parse_types_field(field: str, source: str, name: str, nodes) -> dict:
    """``data-types="x:float64 clk:clock"`` -> ``{"x": "float64", ...}``.
    Every pin named must be a node of the symbol."""
    types = {}
    for tok in (field or "").split():
        if ":" not in tok:
            raise SymbolError(f"Symbol '{name}' in {source}: data-types entry "
                              f"'{tok}' is not 'pin:type'.")
        pin, typ = tok.split(":", 1)
        if pin not in nodes:
            raise SymbolError(f"Symbol '{name}' in {source}: data-types names "
                              f"'{pin}', which is not in data-nodes.")
        types[pin] = typ
    return types


def _parse_dirs_field(field: str, source: str, name: str, nodes) -> dict:
    """``data-dirs="x:in y:out"`` -> ``{"x": "in", ...}``: the direction of
    a signal pin, "in" or "out". A pin without an entry has no direction
    (a port, a two-terminal element)."""
    dirs = _parse_types_field(field, source, name, nodes)
    for pin, direction in dirs.items():
        if direction not in ("in", "out"):
            raise SymbolError(f"Symbol '{name}' in {source}: data-dirs of pin "
                              f"'{pin}' is '{direction}', not 'in' or 'out'.")
    return dirs


def _parse_params_field(
    raw: str, source: str, sym: str
) -> tuple[dict[str, str], dict[str, tuple[bool, bool]]]:
    """Parse ``data-params`` = ``name|default|show_name|show_value; …``.

    Returns ``(defaults, display)`` where ``defaults`` maps each parameter name
    to its default value/expression and ``display`` maps it to the
    ``(show_value, show_name)`` pair used by ComponentItem.prop_display.  Insertion
    order (= on-canvas order) is preserved.  Every entry must carry all four
    pipe-separated fields; not-applicable fields are left empty (e.g. ``W||0|0``)."""
    defaults: dict[str, str] = {}
    display:  dict[str, tuple[bool, bool]] = {}
    for entry in (raw or "").split(";"):
        entry = entry.strip()
        if not entry:
            continue
        fields = entry.split("|")
        if len(fields) != 4:
            raise SymbolError(
                f"Symbol '{sym}' in {source}: parameter entry '{entry}' must have "
                f"four pipe-separated fields: name|default|show_name|show_value."
            )
        pname = fields[0].strip()
        defaults[pname] = fields[1].strip()
        display[pname]  = (fields[3].strip() == "1", fields[2].strip() == "1")
    return defaults, display


def _migrate_stimuli_params(g_element) -> None:
    """Drop the ``value``, ``ac`` and ``tran`` entries from the data-params
    of an NGspice V/I symbol frozen before 2026-11-07.

    Those entries made the Properties dialog a second editor of the source
    stimuli, next to the source-stimuli dialog that owns ``dc``, ``ac`` and
    ``tran`` (Anton, 2026-11-07: one editor). The system library no longer
    declares them. A schematic's frozen ``<name>.symbols`` cache overrides
    the library, so the cache is migrated here, at the symbol: the element
    is edited BEFORE it is parsed and copied to ``g_xml``, so the next save
    writes the clean definition. The SLiCAP V/I symbols declare ``value``
    and ``dc`` but never ``ac`` + ``tran``, which keeps them untouched."""
    if g_element.get("data-prefix") not in ("V", "I"):
        return
    entries = [e.strip() for e in (g_element.get("data-params") or "").split(";")
               if e.strip()]
    names = [e.split("|")[0].strip() for e in entries]
    if not ("ac" in names and "tran" in names):
        return
    keep = [e for e, n in zip(entries, names) if n not in ("value", "ac", "tran")]
    g_element.set("data-params", "; ".join(keep))


def parse_show_pinnames(value):
    """``data-show-pinnames`` -> ``(draw, only)``: whether the editor
    draws the pin names of this symbol, and which pins it draws, ``None``
    for all of them.

    "true", "1" or "yes" draws every pin name. That is a generated block
    box, whose shape carries no pin meaning. A space-separated list of
    pin names draws those only: a hand-drawn symbol whose artwork names
    its pins already, except for two inputs on one side that it cannot
    tell apart (the clock symbols of the system dialect, Specs 15.1).
    Empty or "false" draws none.

    DRAWING EVERY PIN NAME OF THE CLOCK SYMBOLS was tried and REVERTED
    on 2026-12-01 (Anton: "the alignment of f and te is not as with
    other symbols"). The names of a 40 x 30 box take x -14 to 14 on the
    row of f and clk, which leaves no room for the clock waveform, and
    the waveform is what says the block is a clock.
    """
    text = str(value or "").strip()
    if not text or text.lower() == "false":
        return False, None
    if text.lower() in ("true", "1", "yes"):
        return True, None
    return True, tuple(text.split())


class Symbol:
    """All metadata + render SVG for a single library symbol."""

    __slots__ = ("name", "prefix", "nodes", "pins", "pin_types", "pin_dirs", "model",
                 "model_show", "params", "param_defaults", "param_display", "name_params",
                 "is_design", "schematic", "refs", "description", "info",
                 "show_pinnames", "pinnames_shown", "pin_box",
                 "select_box", "svg", "g_xml")

    def __init__(self, g_element, source: str):
        name = g_element.get("id")
        if not name:
            raise SymbolError(f"A <g> in {source} has no id= (symbol name).")
        self.name = name
        self.prefix      = g_element.get("data-prefix", "")
        self.nodes       = (g_element.get("data-nodes") or "").split()
        # Optional data type per pin, ``data-types="pin:type pin:type"``: a
        # pin without an entry has no declared type. Read by the dialects
        # whose wires carry typed signals (2026-11-16).
        self.pin_types   = _parse_types_field(g_element.get("data-types", ""),
                                              source, name, self.nodes)
        # Optional direction per pin, ``data-dirs="pin:in pin:out"``: which
        # pin drives a wire and which reads it (the wire check of a typed
        # dialect, 2026-11-17).
        self.pin_dirs    = _parse_dirs_field(g_element.get("data-dirs", ""),
                                             source, name, self.nodes)
        self.refs        = (g_element.get("data-refs") or "").split()
        self.model, self.model_show = _parse_model_field(
            g_element.get("data-model", ""), source, name)
        _migrate_stimuli_params(g_element)
        self.param_defaults, self.param_display = _parse_params_field(
            g_element.get("data-params", ""), source, name)
        self.params      = list(self.param_defaults.keys())
        # Optional ``data-names="design"``: parameters whose values are
        # NAMES, not expressions: shown as plain text in the parameter font,
        # never rendered as mathematics (the design of a filter block,
        # Anton, 2026-11-18: "XT3 is a name, not a variable").
        self.name_params = set((g_element.get("data-names") or "").split())
        # Optional ``data-design="1"``: the symbol of a filter block of a
        # system diagram, made from a design in a library file of the
        # sheet; ``data-schematic``: the circuit schematic the design was
        # made from, for the descent (2026-11-19). The design's instruction
        # lines in the symbol (``data-lines``, 2026-11-18) were REPLACED by
        # the library file.
        self.is_design = g_element.get("data-design", "") == "1"
        self.schematic = g_element.get("data-schematic", "")
        self.description = g_element.get("data-description", "")
        self.info        = g_element.get("data-info", "")
        # Whether to draw the SLiCAP node names on the canvas, and which of
        # them (parse_show_pinnames).
        self.show_pinnames, self.pinnames_shown = parse_show_pinnames(
            g_element.get("data-show-pinnames", ""))
        # The outline of a generated box, (x, y, width, height) of its first
        # <rect> (subcircuit.box_symbol_svg): the side of each pin name
        # follows from it (component_item.pin_sides). None for a symbol
        # without pin names or without a rectangle.
        self.pin_box = _first_rect(g_element) if self.show_pinnames else None
        self.pins        = self._read_pins(g_element, source)

        box = _geometry_bbox(g_element)
        if box is None:
            raise SymbolError(
                f"Symbol '{name}' in {source} has no drawable geometry; its "
                f"extent cannot be computed."
            )
        x0, y0, x1, y1 = (float(v) for v in box)
        self.select_box = (x0 - _BBOX_PAD, y0 - _BBOX_PAD,
                           (x1 - x0) + 2 * _BBOX_PAD, (y1 - y0) + 2 * _BBOX_PAD)
        self.svg = self._render(g_element)
        # Raw <g> source, kept so the symbol can be re-exported verbatim into a
        # schematic's frozen <name>.symbols bundle.
        self.g_xml = ET.tostring(g_element, encoding="unicode")

    def _read_pins(self, g_element, source: str) -> list[tuple[float, float]]:
        """Pin coordinates in data-nodes order, from the node markers."""
        markers: dict[str, tuple[float, float]] = {}
        for el in g_element.iter():
            if _local(el.tag) == "circle" and el.get("class") == "node":
                node = el.get("data-node")
                if node is not None:
                    markers[node] = (_f(el, "cx"), _f(el, "cy"))
        pins = []
        for node in self.nodes:
            if node not in markers:
                raise SymbolError(
                    f"Symbol '{self.name}' in {source}: data-nodes lists '{node}' "
                    f"but there is no <circle class=\"node\" data-node=\"{node}\">."
                )
            pins.append(markers[node])
        return pins

    def _render(self, g_element) -> bytes:
        """Standalone SVG (viewBox = select box) for palette/canvas rendering.

        Comment nodes are dropped; canvas scale stays 1:1 because paint() always
        renders into the viewBox.
        """
        # The pin markers (<circle class="node">) are metadata: they give the
        # pin positions and the extent, and are not drawn. Rendered, a
        # circle without fill is a black dot at every pin, invisible on a
        # black wire and a gap in a white one (Anton, dark canvas 2026-09-27).
        children = "".join(
            ET.tostring(child, encoding="unicode")
            for child in g_element
            if not callable(child.tag) and child.get("class") != "node"
        )
        return (
            f'<svg xmlns="{SVG_NS}" viewBox="{_vb_str(self.select_box)}">'
            f"{children}</svg>"
        ).encode()


def symbol_from_text(text: str, source: str = "generated") -> Symbol:
    """The Symbol of a symbol file given as TEXT, without writing it to a
    library. The Place block dialog previews a function block with it
    before the symbol exists in the project's lib/."""
    root = ET.fromstring(text)
    g = next(root.iter(f"{{{SVG_NS}}}g"))
    return Symbol(g, source)


class SymbolLibrary:
    """
    Loads symbols from a bundle file (Symbols.svg, one <g id> per symbol in
    <defs>).

    Call add_user_library() afterward to load additional SVGs from any
    directory.  Each schematic panel owns its own SymbolLibrary; placed
    components hold the Symbol record they were created from (there is no
    process-global symbol namespace).
    """

    def __init__(self, svg_path: Path):
        self._symbols: dict[str, Symbol] = {}
        self._load_bundle(svg_path)

    # ── loading ───────────────────────────────────────────────────────────────

    def _add_g(self, g, source: str, override: bool) -> None:
        if not g.get("id"):
            return
        if not override and g.get("id") in self._symbols:
            return
        sym = Symbol(g, source)
        self._symbols[sym.name] = sym

    def _load_bundle(self, path: Path) -> None:
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        root = ET.parse(path, parser).getroot()
        defs = root.find(f"{{{SVG_NS}}}defs")
        if defs is None:
            return
        for g in defs.findall(f"{{{SVG_NS}}}g"):
            self._add_g(g, path.name, override=False)

    def add_bundle(self, path) -> list[str]:
        """Overlay a frozen <name>.symbols bundle: its symbols OVERRIDE the
        system ones of the same name (a schematic renders with the symbols it was
        drawn with, and user-defined symbols win).

        The bundle is a cache, so a symbol that no longer parses (e.g. an
        outdated metadata format) is skipped rather than aborting the load — the
        already-loaded system definition is used in its place.  Returns the names
        of any skipped symbols so the caller can report them."""
        skipped: list[str] = []
        if not path or not Path(path).is_file():
            return skipped
        parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
        try:
            root = ET.parse(str(path), parser).getroot()
        except ET.ParseError:
            return skipped
        for g in root.iter(f"{{{SVG_NS}}}g"):
            if g.get("id") and g.get("data-prefix"):
                try:
                    self._add_g(g, Path(path).name, override=True)
                except SymbolError:
                    skipped.append(g.get("id"))
        return skipped

    def add_user_library(self, directory, exclude_stems=(),
                         sch_type="slicap") -> None:
        """Load the symbol library files of *sch_type* from a directory, AFTER
        the system bundle, so they ADD new symbols or REDEFINE (override)
        system ones: ``*.slicap_sym`` for SLiCAP, ``*.spice_sym`` for
        NGspice, plus the legacy ``*_<type>_symbol.svg`` of that dialect.
        A plain ``*.svg`` carries no dialect and is loaded for BOTH, with a
        warning (2026-09-25). Files whose stem is in ``exclude_stems`` are
        skipped."""
        directory = Path(directory)
        if not directory.is_dir():
            return
        kind = dialects.by_name(sch_type).name
        others = [d for d in dialects.DIALECTS if d.name != kind]
        files = sorted(directory.glob("*" + SYMBOL_EXT[kind]))
        files += sorted(directory.glob("*" + LEGACY_SUFFIX[kind]))
        for svg_file in sorted(directory.glob("*.svg")):
            if svg_file.name.endswith(LEGACY_SUFFIX[kind]):
                continue                                  # counted above
            if any(svg_file.name.endswith(d.legacy_sym) for d in others):
                continue                                  # another dialect
            print("Warning: %s carries no dialect (%s) and is offered on "
                  "every schematic type."
                  % (svg_file.name,
                     ", ".join(d.sym_ext for d in dialects.DIALECTS)))
            files.append(svg_file)
        for svg_file in files:
            if svg_file.stem in exclude_stems:
                continue
            # One parser PER FILE: a TreeBuilder parser is consumed by its
            # first parse and returns an empty tree afterwards, so with one
            # parser for the loop only the first file loaded (found
            # 2026-09-25 when a project lib/ first held several files).
            parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True))
            try:
                root = ET.parse(svg_file, parser).getroot()
            except ET.ParseError:
                continue
            for g in root.iter(f"{{{SVG_NS}}}g"):
                if g.get("id") and g.get("data-prefix"):
                    try:
                        self._add_g(g, svg_file.name, override=True)
                    except SymbolError as exc:
                        # a symbol without a drawing (saved as a named start
                        # in the symbol editor) is not offered; it must not
                        # block the project's schematics (Anton, 2026-09-27)
                        print("Note: symbol not offered: {0}".format(exc))

    def write_bundle(self, names, path) -> None:
        """Write the given symbols' raw <g> definitions to a bundle SVG, so the
        schematic carries a frozen copy of every symbol it uses."""
        seen: set[str] = set()
        parts: list[str] = []
        for n in names:
            if n in seen:
                continue
            seen.add(n)
            sym = self._symbols.get(n)
            if sym is not None:
                parts.append(sym.g_xml)
        content = (f'<svg xmlns="{SVG_NS}">\n  <defs>\n'
                   + "\n".join(parts) + "\n  </defs>\n</svg>\n")
        Path(path).write_text(content, encoding="utf-8")

    def update_symbols(self, other: "SymbolLibrary", names) -> list[str]:
        """Replace this library's definitions of *names* with those from *other*.

        Used to refresh a schematic's frozen symbols with the most recent
        versions from the live symbol library.  Returns the names that were
        actually found in *other* and updated; names absent there are left
        untouched (reported back so the caller can warn the user)."""
        updated: list[str] = []
        for n in names:
            sym = other.symbol(n)
            if sym is not None:
                self._symbols[n] = sym
                updated.append(n)
        return updated

    # ── public API ────────────────────────────────────────────────────────────

    @property
    def names(self) -> list[str]:
        return list(self._symbols.keys())

    def symbol(self, name: str) -> Symbol | None:
        return self._symbols.get(name)

    def svg_bytes(self, name: str) -> bytes | None:
        sym = self._symbols.get(name)
        return sym.svg if sym else None


# ── the ONE way a library is built (Anton, 2026-08-03) ────────────────────────

# Symbol library files carry their dialect in the EXTENSION, like schematics
# (.slicap_sch / .spice_sch) and subcircuit libraries (.slicap_lib /
# .spice_lib): a .slicap_sym or .spice_sym file is plain SVG inside (Anton,
# 2026-09-25). Before that, project symbols were '<name>_slicap_symbol.svg'
# and '<name>_spice_symbol.svg': still READ, and renamed on project load
# (migrate_symbol_files).
# The extensions per dialect live in dialects.py (one table, 2026-11-16).
SYMBOL_EXT    = {d.name: d.sym_ext for d in dialects.DIALECTS}
LEGACY_SUFFIX = {d.name: d.legacy_sym for d in dialects.DIALECTS}
SLICAP_SVG   = dialects.SLICAP.symbols_file
NGSPICE_SVG  = dialects.NGSPICE.symbols_file


def symbol_file_name(name: str, sch_type: str) -> str:
    """``<name>.slicap_sym``, ``<name>.spice_sym``, ... per dialect."""
    return name + dialects.by_name(sch_type).sym_ext


def symbol_path_in(libdir, name: str, sch_type: str) -> Path:
    """Where a project symbol *name* of *sch_type* lives in ``libdir``: the
    current name, or the legacy one when only that exists."""
    libdir = Path(libdir)
    d = dialects.by_name(sch_type)
    current = libdir / (name + d.sym_ext)
    legacy = libdir / (name + d.legacy_sym)
    return legacy if (legacy.is_file() and not current.is_file()) else current


def migrate_symbol_files(libdir) -> list:
    """Rename legacy '<name>_<type>_symbol.svg' files in *libdir* to the
    extension form. Returns the (old, new) pairs renamed; prints one note
    per file. Nothing references the old names except the banner comment
    of a generated subcircuit library, which is documentation."""
    libdir = Path(libdir)
    done = []
    if not libdir.is_dir():
        return done
    for kind, suffix in LEGACY_SUFFIX.items():
        for old in sorted(libdir.glob("*" + suffix)):
            new = old.with_name(old.name[:-len(suffix)] + SYMBOL_EXT[kind])
            if new.exists():
                continue
            try:
                old.rename(new)
            except OSError:
                continue
            print("Renamed symbol file %s -> %s" % (old.name, new.name))
            done.append((old, new))
    return done

# overlay=NO_BUNDLE: build WITHOUT any frozen bundle.  Distinct from
# overlay=None (which means "the schematic's own bundle"): the reload actions
# need a library that is NOT contaminated by the very bundle the user is
# trying to replace.  Passing None there re-overlaid the stale bundle and made
# "Load symbols from library" a silent no-op (Anton, 2026-08-05).
NO_BUNDLE = object()


def build_library(schematic_path=None, sch_type="slicap", config=None,
                  overlay=None, exclude_stems=()):
    """The symbol library for a schematic, built the SAME way everywhere.

    The editor and the netlister used to build it differently: the editor
    loaded the system symbols, the other SVGs beside them (``OV`` lives in
    ``Symbols-extended.svg``) and the project's ``lib/``, while the netlister
    loaded only the system symbols plus the frozen bundle. A schematic could
    therefore be drawn with a symbol the netlister could not find, and the
    op-amp's pin ORDER came from the frozen bundle rather than the library
    (Anton, 2026-08-03: "deleting the symbol cache should be sufficient").

    The frozen bundle is a CACHE: it is overlaid last, so a symbol that is no
    longer in any library still renders, but deleting it simply falls back to
    the current library - which is what a cache must mean.

    Making the bundle supply GEOMETRY ONLY - with the pin order, prefix and
    model always taken from the library - was proposed and REJECTED (Anton,
    2026-08-03). A stale bundle can therefore still carry old electrical
    metadata; the cure is "Tools -> Load selected symbols from library" on
    the affected symbols, which replaces them from the library and rewrites
    the bundle on save. That is how the op-amp pin order was repaired on
    2026-08-03. (Since 2026-08-04 subcircuit block symbols load from the
    project lib/ as well, so the bundle is a true cache for them too.)

    :param schematic_path: the schematic the library is for; its project's
                           ``lib/`` is loaded and its frozen bundle overlaid.
    :type schematic_path: pathlib.Path, str, NoneType

    :param sch_type: the dialect ('slicap', 'ngspice', ...) - which system
                     symbols to load (dialects.py).
    :type sch_type: str

    :param config: 'basic' loads the system symbols only (no extras).
    :type config: str, NoneType

    :param overlay: frozen bundle to overlay; None means the schematic's own,
                    NO_BUNDLE means no bundle at all (used by the reload
                    actions, which must see the pure library).
    :type overlay: pathlib.Path, str, NoneType, NO_BUNDLE

    :param exclude_stems: library stems to skip (generated subcircuit
                          symbols, which are placed through their own dialog).
    :type exclude_stems: set, tuple

    :return: the library.
    :rtype: SymbolLibrary
    """
    from . import project
    dialect = dialects.by_name(sch_type)
    library = SymbolLibrary(dialect.symbols_file)
    if dialect is dialects.SLICAP and config != "basic":
        # every other library file beside the system one:
        # Symbols-extended.slicap_sym
        library.add_user_library(SLICAP_SVG.parent,
                                 exclude_stems={"Symbols"},
                                 sch_type="slicap")
    if schematic_path is not None:
        libdir = project.subdir_for(schematic_path, "lib")
        stems = set(exclude_stems)
        # Subcircuit block symbols of THIS schematic type LOAD from lib/
        # (Anton, 2026-08-04): they are palette citizens of the project, the
        # frozen bundle is a cache over them - deleting it falls back here -
        # and "Load symbols from library" heals them like any symbol.
        # Excluding them was a PALETTE concern implemented at the library
        # level, and it made the bundle the only carrier. Only the OTHER
        # type's block symbols stay out.
        library.add_user_library(libdir, exclude_stems=stems,
                                 sch_type=sch_type)
    if overlay is None and schematic_path is not None:
        overlay = project.symbols_path_for(schematic_path)
    if overlay is not None and overlay is not NO_BUNDLE:
        library.add_bundle(overlay)
    return library
