from __future__ import annotations
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from datetime import date as _date

# Rename map for files saved before the Symbols.svg IDs were shortened.
_SYMBOL_NAME_MIGRATION: dict[str, str] = {
    "resistor":         "R",
    "capacitor":        "C",
    "inductor":         "L",
    "v-source":         "V",
    "i-source":         "I",
    "i-ctrld-v-source": "CCVS",
    "i-ctrld-i-source": "CCCS",
    "v-ctrld-v-source": "VCVS",
    "v-ctrld-i-source": "VCCS",
    # the driven reference clock of the system dialect: ONE clock symbol
    # since 2026-12-01, with the frequency input f optional (Specs 15.1.1).
    # The rename is here and not in the system dialect's after_load, so
    # that every path gets it: the editor, the netlist generator in its
    # child process and the export
    "CLKF":             "CLK",
}

# Parameters a symbol no longer declares, dropped when an older file is
# loaded, by the migrated symbol name. Without this the value stays in
# the component and keeps its label on the canvas, while nothing reads
# it any more.
_SYMBOL_PARAMS_REMOVED: dict[str, tuple[str, ...]] = {
    # The reference clock of the system dialect: its frequency is the
    # signal on its input f and nothing else (Specs 15.1, Anton,
    # 2026-12-01). The editor says so once per file
    # (system_dialect._report_old_clock).
    "CLK": ("f_ref",),
}


def _portable_preamble(path: str) -> str:
    """Return "" for the SLiCAP preamble, else *path* unchanged.

    Files written before 2026-12-18 store the absolute path of
    ``preambuleSLiCAP.tex`` of the machine that wrote them.  An empty path
    means "the SLiCAP preamble of the current user", so such a path is
    migrated here, on load.  The file is rewritten on the next save.
    """
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    return "" if name == "preambuleSLiCAP.tex" else path


@dataclass
class DocumentProperties:
    title:          str   = ""
    author:         str   = ""
    project:        str   = ""    # SLiCAP project name → sl.initProject() in main.py
    created:        str   = ""    # ISO date, set once on New
    last_modified:  str   = ""    # ISO date, auto-updated on every Save
    page_size:      str   = "A4"  # standard name or "Custom"
    page_width_mm:  float = 210.0
    page_height_mm: float = 297.0
    # ── hierarchy ──────────────────────────────────────────────────────────────
    # When True, Save writes this schematic as a subcircuit (.slicap_lib or
    # .spice_lib) next to its schematic source.  subcircuit_ports is the user-chosen
    # node order; subcircuit_params are the overridable .subckt parameters.
    is_subcircuit:     bool = False
    subcircuit_ports:  list = field(default_factory=list)   # ordered port names
    subcircuit_params: list = field(default_factory=list)   # list of [name, default]
    # NGspice only: body of the .control…endc block (without the wrapper lines)
    control_section:   str  = ""
    # System dialect only (SystemExtensionSpecs.md 5.1): a wire may change
    # the data type when numpy's safe cast loses no value. Off: every
    # change needs a cast block, so a fixed-point design shows all of them.
    implicit_casts:    bool = True

    @staticmethod
    def new() -> "DocumentProperties":
        return DocumentProperties(created=_date.today().isoformat())


@dataclass
class ComponentData:
    symbol_name: str
    instance_id: str
    x: float
    y: float
    rotation: float = 0.0
    h_flip: bool = False
    v_flip: bool = False
    params: dict[str, str] = field(default_factory=dict)
    model: str = ""
    refs: list[str] = field(default_factory=list)
    # prop_display: {key: [show_value, show_name]}
    # show_value=False → no label; show_name only meaningful when show_value is True
    prop_display: dict[str, list[bool]] = field(
        default_factory=lambda: {"refdes": [True, False]}
    )
    # Label positions in component-local coordinates: {key: [x, y]}
    prop_offsets: dict[str, list[float]] = field(default_factory=dict)


@dataclass
class WireData:
    points: list[tuple[float, float]]
    net_name: str | None = None
    display_name: bool = False
    plot_label: str = ""              # the net's label for plotting (18.12.1)
    label_offset: tuple[float, float] = (0.0, -3.0)
    net_locked: bool = False
    user_net_name: str | None = None
    # DC operating-point back-annotation (NGspice): only the FLAG and the
    # label placement are persisted — never the value.
    show_dc_voltage: bool = False
    dc_label_offset: tuple = (0.0, 6.0)


@dataclass
class JunctionData:
    x: float
    y: float


# What a poster file holds: the page (border), the annotations and the
# links, and the document properties without the subcircuit fields.
POSTER_SECTIONS = ("border", "free_texts", "hyperlinks", "images",
                   "latex_fragments", "shapes", "properties")
POSTER_PROPERTIES = ("title", "author", "project", "created", "last_modified",
                     "page_size", "page_width_mm", "page_height_mm")


# The document-properties block (Anton, 2026-10-09): ONE free text per
# drawing whose text is DERIVED from the document properties through a
# template with these placeholders. A line whose placeholders are all
# empty is dropped. The text is rendered on load, after the properties
# dialog and at save, so the exported figure carries the date of the save
# that produced it. A typed copy of the properties was not considered: it
# is stale at the next save.
PROPERTIES_FIELDS   = ("project", "title", "author", "created", "modified")
PROPERTIES_TEMPLATE = ("Project: {project}\nTitle: {title}\nAuthor: {author}\n"
                       "Created: {created}\nModified: {modified}")


def render_properties(template: str, props) -> str:
    """The text of the document-properties block: *template* with the
    placeholders {project} {title} {author} {created} {modified} filled
    from *props* (DocumentProperties). A line whose placeholders are all
    empty is dropped; an unknown placeholder is left as it is."""
    values = {"project": props.project, "title": props.title,
              "author": props.author, "created": props.created,
              "modified": props.last_modified}
    out = []
    for line in template.split("\n"):
        names = [n for n in re.findall(r"\{(\w+)\}", line) if n in values]
        if names and all(not (values[n] or "").strip() for n in names):
            continue
        for n in names:
            line = line.replace("{" + n + "}", values[n] or "")
        out.append(line)
    return "\n".join(out)


@dataclass
class FreeTextData:
    x: float
    y: float
    text: str
    # Per-item font and colour; empty / 0 / False = the schematic's
    # Preferences (Anton, 2026-10-06). Files without these keys load as before.
    font_family: str = ""
    font_size: int = 0
    bold: bool = False
    italic: bool = False
    color: str = ""
    z: float = 0.0        # stacking order among annotations AND the circuit layers
    template: str = ""    # non-empty: THE document-properties block (render_properties)


@dataclass
class HyperlinkData:
    x: float
    y: float
    url: str
    label: str
    z: float = 0.0        # stacking order among annotations AND the circuit layers


def _latex_scale_in(d: dict):
    """The LaTeX scale of an item as stored: a number (its own scale in %),
    "default" (None: the schematic's default), or absent: "legacy", an item
    of a file written before items carried a scale (2026-10-11); the scene
    gives such an item the scale that keeps its size."""
    v = d.get("latex_scale")
    if v is None:
        return "legacy"
    if v == "default":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return "legacy"


def _latex_scale_out(v) -> dict:
    if isinstance(v, str):                 # "legacy"/"box": nothing known yet
        return {}
    return {"latex_scale": "default" if v is None else v}


@dataclass
class LibraryData:
    # One library BLOCK holding a list of entries; each entry is a dict
    # {"directive": "lib"|"inc", "file": <path>, "corner": <str>}. SLiCAP
    # schematics use "lib" with no corner; NGspice schematics may use "inc"/"lib"
    # and a corner on "lib". (Was one library per item; kept backward-compatible
    # in from_dict.)
    x: float
    y: float
    entries: list = field(default_factory=list)
    show: bool = True         # drawn on the schematic; ALWAYS netlisted
    latex_scale: object = "legacy"   # see _latex_scale_in


@dataclass
class ModelData:
    x: float
    y: float
    model_name:    str
    model_type:    str
    simulator:     str          # "SLiCAP" or "SPICE"
    params:        list         # list of [name, value] string pairs
    preamble_path: str  = ""
    svg_b64:       str  = ""
    display_width:  int = 200   # legacy; size is derived from the LaTeX scale
    display_height: int = 80
    show: bool = True   # drawn on the schematic; ALWAYS netlisted
    latex_scale: object = "legacy"   # see _latex_scale_in


@dataclass
class ImageData:
    x: float
    y: float
    file_path: str
    display_width: float
    display_height: float
    link: str = ""        # "" = a plain image file; else what the image shows
                          # and follows: "figure:<name>" (a figure object of the
                          # Design data), "schematic:<source path>" (sch/x.slicap_sch
                          # or lib/y.spice_sch, shown as its export img/<stem>.svg;
                          # a bare name in older files), "poster:<name>" (posters/<name>)
    z: float = 0.0        # stacking order among annotations AND the circuit layers
    scale: float | None = None   # 1.0 = 100 %: the size follows the file
                                 # (ImageItem); the box above is the fallback


@dataclass
class BorderData:
    x: float
    y: float
    width: float
    height: float
    show_in_export: bool = True
    fixed_w: bool = False
    fixed_h: bool = False
    line_color: str = "#5050b4"
    line_width: float = 0.8
    bg_color: str = "#ffffff"
    bg_alpha: int = 0            # background opacity 0…100 %, bottom layer
    line_style: str = "dashed"   # files before 2026-10-06 had a fixed dash


@dataclass
class ParameterData:
    x: float
    y: float
    params: list          # list of [name, value] string pairs
    preamble_path: str
    display_width: int    # legacy; size is derived from the LaTeX scale
    display_height: int
    svg_b64: str = ""    # kept for reading old files; no longer written
    show: bool = True    # drawn on the schematic; ALWAYS netlisted
    latex_scale: object = "legacy"   # see _latex_scale_in


@dataclass
class AnalysisData:
    x: float
    y: float
    source:   list   # 0-2 refdes strings
    detector: list   # 0-2 [type, ref] pairs; type = "V" or "I"
    lgref:    list   # 0-2 refdes strings
    show: bool = True   # drawn on the schematic; ALWAYS netlisted
    latex_scale: object = "legacy"   # see _latex_scale_in


@dataclass
class LatexFragmentData:
    x: float
    y: float
    latex_code: str
    preamble_path: str
    display_width: int
    display_height: int
    svg_b64: str = ""  # kept for reading old files; no longer written
    color: str = ""    # "" = the document black of the LaTeX render
    snippet: str = ""  # a LaTeX snippet item: the snippet OBJECT's name in
                       # the Design data, or "file:<path>" for the saved
                       # snippet file (latex_fragment_item.FILE_PREFIX)
    z: float = 0.0        # stacking order among annotations AND the circuit layers
    latex_scale: object = "legacy"   # see _latex_scale_in


@dataclass
class ShapeData:
    kind:           str                       # "line" | "rect" | "ellipse" | "polygon"
                                              # (legacy "circle" and "arrow" migrate in ShapeItem)
    x:              float                     # pos() anchor
    y:              float
    rel_points:     list[tuple[float, float]] # local coords relative to (x, y)
    stroke_color:   str   = "#000000"
    fill_color:     str   = "#ffffff"
    fill_style:     str   = "none"            # "none" | "solid"
    line_style:     str   = "solid"           # "solid"|"dashed"|"dotted"|"dash-dot"
    line_end_start: str   = "none"            # "none"|"arrow"|"dot"|"diamond"
    line_end_end:   str   = "none"
    line_width:     float = 1.5
    rotation:       float = 0.0               # degrees about the shape's centre
    head_width:     float = 4.0               # arrow / diamond head, scene units
    head_length:    float = 6.0
    # kind "arc": a part of the ellipse of the two corners (2026-10-06)
    arc_start:      float = 0.0               # degrees, parametric, y down
    arc_sweep:      float = 270.0
    # kind "curve": a spline through the points, open or closed
    closed:         bool  = False
    # kind "func": sampled data mapped into the box of the two corners;
    # the source is an expression or a trace of the Design data
    expression:     str   = ""
    var:            str   = "x"
    x_range:        list  = field(default_factory=lambda: [0.0, 1.0])
    y_range:        list  = field(default_factory=list)   # [] = from the data
    x_log:          bool  = False
    num:            int   = 200
    trace_var:      str   = ""                # a trace dictionary of the Design data
    trace_label:    str   = ""                # the trace in it
    data:           list  = field(default_factory=list)   # [[x, y], ...] as drawn
    flip_x:         bool  = False             # the graph mirrored (M)
    z: float = 0.0        # stacking order among annotations AND the circuit layers


@dataclass
class PinData:
    """Symbol editor: a pin (node marker) of the symbol being edited."""
    x:      float
    y:      float
    name:   str
    number: int


@dataclass
class SymbolTextData:
    """Symbol editor: symbol text (drawn upright, centred on x, y)."""
    x:       float
    y:       float
    content: str
    size:    float = 8.0


@dataclass
class OpaqueData:
    """Symbol editor: an SVG element kept verbatim (path, nested group)."""
    x:   float
    y:   float
    xml: str


@dataclass
class SchematicData:
    components:  list[ComponentData]  = field(default_factory=list)
    wires:       list[WireData]       = field(default_factory=list)
    junctions:   list[JunctionData]   = field(default_factory=list)
    free_texts:  list[FreeTextData]   = field(default_factory=list)
    hyperlinks:  list[HyperlinkData]  = field(default_factory=list)
    libs:             list[LibraryData]          = field(default_factory=list)
    images:           list[ImageData]            = field(default_factory=list)
    border:           BorderData | None          = None
    latex_fragments:  list[LatexFragmentData]    = field(default_factory=list)
    parameters:       list[ParameterData]        = field(default_factory=list)
    analysis_items:   list[AnalysisData]         = field(default_factory=list)
    shapes:           list[ShapeData]            = field(default_factory=list)
    model_defs:       list[ModelData]            = field(default_factory=list)
    # symbol editor only (empty in schematics)
    pins:             list[PinData]              = field(default_factory=list)
    symbol_texts:     list[SymbolTextData]       = field(default_factory=list)
    opaques:          list[OpaqueData]           = field(default_factory=list)
    origin:           list | None                = None   # symbol editor: marker position
    properties:       DocumentProperties         = field(default_factory=DocumentProperties)
    # Meaning of the components' prop_offsets: "corner" = from the label
    # corner of the symbol's footprint, in screen orientation (2026-10-21,
    # see ComponentItem._label_frame); "local" = in the component's own
    # frame, the meaning of files written before. Absent in those files.
    label_offsets:    str                        = "local"

    def to_json(self, doc_type: str = "schematic") -> str:
        """The file text; *doc_type* "poster" writes the poster's sections
        only (see POSTER_SECTIONS)."""
        data = {
            "components": [
                {
                    "symbol_name": c.symbol_name,
                    "instance_id": c.instance_id,
                    "x": c.x,
                    "y": c.y,
                    "rotation": c.rotation,
                    "h_flip": c.h_flip,
                    "v_flip": c.v_flip,
                    "params": c.params,
                    "model": c.model,
                    "refs": c.refs,
                    "prop_display": c.prop_display,
                    "prop_offsets": c.prop_offsets,
                }
                for c in self.components
            ],
            "wires": [
                {
                    "points": list(w.points),
                    "net_name": w.net_name,
                    "display_name": w.display_name,
                    "plot_label": w.plot_label,
                    "label_offset": list(w.label_offset),
                    "net_locked": w.net_locked,
                    "user_net_name": w.user_net_name,
                    "show_dc_voltage": w.show_dc_voltage,
                    "dc_label_offset": list(w.dc_label_offset),
                }
                for w in self.wires
            ],
            "junctions": [
                {"x": j.x, "y": j.y}
                for j in self.junctions
            ],
            "free_texts": [
                {"x": t.x, "y": t.y, "text": t.text,
                 **({"font_family": t.font_family} if t.font_family else {}),
                 **({"font_size": t.font_size} if t.font_size else {}),
                 **({"bold": True} if t.bold else {}),
                 **({"italic": True} if t.italic else {}),
                 **({"color": t.color} if t.color else {}),
                 **({"z": t.z} if t.z else {}),
                 **({"template": t.template} if t.template else {})}
                for t in self.free_texts
            ],
            "hyperlinks": [
                {"x": h.x, "y": h.y, "url": h.url, "label": h.label,
                 **({"z": h.z} if h.z else {})}
                for h in self.hyperlinks
            ],
            "libs": [
                {
                    "x": l.x, "y": l.y,
                    "entries": [dict(e) for e in l.entries],
                    "show": l.show,
                    **_latex_scale_out(l.latex_scale),
                }
                for l in self.libs
            ],
            "images": [
                {
                    "x": i.x, "y": i.y,
                    "file_path": i.file_path,
                    "display_width": i.display_width,
                    "display_height": i.display_height,
                    **({"scale": i.scale} if i.scale is not None else {}),
                    **({"link": i.link} if i.link else {}),
                    **({"z": i.z} if i.z else {}),
                }
                for i in self.images
            ],
            "border": {
                "x": self.border.x,
                "y": self.border.y,
                "width": self.border.width,
                "height": self.border.height,
                "show_in_export": self.border.show_in_export,
                "fixed_w": self.border.fixed_w,
                "fixed_h": self.border.fixed_h,
                "line_color": self.border.line_color,
                "line_width": self.border.line_width,
                "bg_color": self.border.bg_color,
                "bg_alpha": self.border.bg_alpha,
                "line_style": self.border.line_style,
            } if self.border is not None else None,
            "latex_fragments": [
                {
                    "x": f.x, "y": f.y,
                    "latex_code": f.latex_code,
                    "preamble_path": f.preamble_path,
                    "display_width":  f.display_width,
                    "display_height": f.display_height,
                    **({"color": f.color} if f.color else {}),
                    **({"snippet": f.snippet} if f.snippet else {}),
                    **({"z": f.z} if f.z else {}),
                    **_latex_scale_out(f.latex_scale),
                }
                for f in self.latex_fragments
            ],
            "parameters": [
                {
                    "x": p.x, "y": p.y,
                    "params": p.params,
                    "preamble_path": p.preamble_path,
                    "display_width":  p.display_width,
                    "display_height": p.display_height,
                    "show": p.show,
                    **_latex_scale_out(p.latex_scale),
                }
                for p in self.parameters
            ],
            "analysis_items": [
                {
                    "x": a.x, "y": a.y,
                    "source":   a.source,
                    "detector": a.detector,
                    "lgref":    a.lgref,
                    "show":     a.show,
                    **_latex_scale_out(a.latex_scale),
                }
                for a in self.analysis_items
            ],
            "shapes": [
                {
                    "kind":           s.kind,
                    "x":              s.x,
                    "y":              s.y,
                    "rel_points":     s.rel_points,
                    "stroke_color":   s.stroke_color,
                    "fill_color":     s.fill_color,
                    "fill_style":     s.fill_style,
                    "line_style":     s.line_style,
                    "line_end_start": s.line_end_start,
                    "line_end_end":   s.line_end_end,
                    "line_width":     s.line_width,
                    "rotation":       s.rotation,
                    "head_width":     s.head_width,
                    "head_length":    s.head_length,
                    **({"arc_start": s.arc_start, "arc_sweep": s.arc_sweep}
                       if s.kind == "arc" else {}),
                    **({"closed": s.closed} if s.kind == "curve" else {}),
                    **({"expression": s.expression, "var": s.var,
                        "x_range": s.x_range, "y_range": s.y_range,
                        "x_log": s.x_log, "num": s.num,
                        "trace_var": s.trace_var, "trace_label": s.trace_label,
                        "data": s.data, "flip_x": s.flip_x} if s.kind == "func" else {}),
                    **({"z": s.z} if s.z else {}),
                }
                for s in self.shapes
            ],
            "pins": [{"x": p.x, "y": p.y, "name": p.name, "number": p.number} for p in self.pins],
            "symbol_texts": [{"x": t.x, "y": t.y, "content": t.content, "size": t.size} for t in self.symbol_texts],
            "opaques": [{"x": o.x, "y": o.y, "xml": o.xml} for o in self.opaques],
            "origin": self.origin,
            "label_offsets": self.label_offsets,
            "model_defs": [
                {
                    "x": m.x, "y": m.y,
                    "model_name":    m.model_name,
                    "model_type":    m.model_type,
                    "simulator":     m.simulator,
                    "params":        [list(p) for p in m.params],
                    "preamble_path": m.preamble_path,
                    "display_width":  m.display_width,
                    "display_height": m.display_height,
                    "show": m.show,
                    **_latex_scale_out(m.latex_scale),
                }
                for m in self.model_defs
            ],
            "properties": {
                "title":          self.properties.title,
                "author":         self.properties.author,
                "project":        self.properties.project,
                "created":        self.properties.created,
                "last_modified":  self.properties.last_modified,
                "page_size":      self.properties.page_size,
                "page_width_mm":  self.properties.page_width_mm,
                "page_height_mm": self.properties.page_height_mm,
                "is_subcircuit":     self.properties.is_subcircuit,
                "subcircuit_ports":  list(self.properties.subcircuit_ports),
                "subcircuit_params": [list(p) for p in self.properties.subcircuit_params],
                "control_section":   self.properties.control_section,
                "implicit_casts":    self.properties.implicit_casts,
            },
        }
        if doc_type == "poster":
            # A poster holds what a poster can hold: the circuit and symbol
            # sections are not written, nor the subcircuit fields of the
            # properties (Anton, 2026-10-06: "there can be no wires,
            # junctions and all kinds of other stuff"). The reader defaults
            # every missing section, so one reader serves both.
            data = {k: v for k, v in data.items() if k in POSTER_SECTIONS}
            data["properties"] = {k: v for k, v in data["properties"].items()
                                  if k in POSTER_PROPERTIES}
        return json.dumps(data, indent=2)

    @classmethod
    def from_json(cls, text: str) -> SchematicData:
        data = json.loads(text)
        components = []
        for c in data.get("components", []):
            params      = dict(c.get("params", {}))
            prop_display = dict(c.get("prop_display", {"refdes": [True, False]}))
            prop_offsets = dict(c.get("prop_offsets", {}))
            # Migrate _stimuli_* → canonical dc/ac/tran keys.
            for old_key, canon_key in (("_stimuli_dc", "dc"), ("_stimuli_ac", "ac"), ("_stimuli_tran", "tran")):
                params.pop(old_key, None)
                if old_key in prop_display:
                    if canon_key not in prop_display:
                        prop_display[canon_key] = prop_display[old_key]
                    del prop_display[old_key]
                if old_key in prop_offsets:
                    if canon_key not in prop_offsets:
                        prop_offsets[canon_key] = prop_offsets[old_key]
                    del prop_offsets[old_key]
            symbol_name = _SYMBOL_NAME_MIGRATION.get(c["symbol_name"],
                                                     c["symbol_name"])
            for gone in _SYMBOL_PARAMS_REMOVED.get(symbol_name, ()):
                params.pop(gone, None)
                prop_display.pop(gone, None)
                prop_offsets.pop(gone, None)
            components.append(ComponentData(
                symbol_name=symbol_name,
                instance_id=c["instance_id"],
                x=c["x"], y=c["y"],
                rotation=c.get("rotation", 0.0),
                h_flip=c.get("h_flip", False),
                v_flip=c.get("v_flip", False),
                params=params,
                model=c.get("model", ""),
                refs=c.get("refs", []),
                prop_display=prop_display,
                prop_offsets=prop_offsets,
            ))
        wires = [
            WireData(
                points=[tuple(p) for p in w["points"]],
                net_name=w.get("net_name"),
                display_name=w.get("display_name", False),
                plot_label=w.get("plot_label", ""),
                label_offset=tuple(w.get("label_offset", [0.0, -3.0])),
                net_locked=w.get("net_locked", False),
                user_net_name=w.get("user_net_name"),
                show_dc_voltage=w.get("show_dc_voltage", False),
                dc_label_offset=tuple(w.get("dc_label_offset", [0.0, 6.0])),
            )
            for w in data.get("wires", [])
        ]
        junctions = [
            JunctionData(x=j["x"], y=j["y"])
            for j in data.get("junctions", [])
        ]
        free_texts = [
            FreeTextData(x=t["x"], y=t["y"], text=t.get("text", ""),
                         font_family=t.get("font_family", ""),
                         font_size=int(t.get("font_size", 0) or 0),
                         bold=bool(t.get("bold", False)),
                         italic=bool(t.get("italic", False)),
                         color=t.get("color", ""), z=float(t.get("z", 0.0)),
                         template=t.get("template", ""))
            for t in data.get("free_texts", [])
        ]
        hyperlinks = [
            HyperlinkData(x=h["x"], y=h["y"],
                          url=h.get("url", ""), label=h.get("label", ""),
                          z=float(h.get("z", 0.0)))
            for h in data.get("hyperlinks", [])
        ]
        libs = []
        for l in data.get("libs", []):
            if "entries" in l:
                entries = [dict(e) for e in l["entries"]]
            else:                                   # legacy: one file per item
                entries = [{"directive": l.get("directive", "lib"),
                            "file": l.get("file_path", ""),
                            "corner": l.get("corner", "")}]
            libs.append(LibraryData(
                x=l["x"], y=l["y"], entries=entries,
                show=bool(l.get("show", True)),
                latex_scale=_latex_scale_in(l),
            ))
        images = [
            ImageData(
                x=i["x"], y=i["y"],
                file_path=i["file_path"],
                display_width=i["display_width"],
                display_height=i["display_height"],
                link=i.get("link") or ("figure:" + i["figure"] if i.get("figure") else ""),
                z=float(i.get("z", 0.0)),
                scale=(float(i["scale"]) if i.get("scale") is not None else None),
            )
            for i in data.get("images", [])
        ]
        bd = data.get("border")
        border = BorderData(
            x=bd["x"], y=bd["y"],
            width=bd["width"], height=bd["height"],
            show_in_export=bd.get("show_in_export", True),
            fixed_w=bd.get("fixed_w", False),
            fixed_h=bd.get("fixed_h", False),
            line_color=bd.get("line_color", "#5050b4"),
            line_width=bd.get("line_width", 0.8),
            bg_color=bd.get("bg_color", "#ffffff"),
            bg_alpha=bd.get("bg_alpha", 0),
            line_style=bd.get("line_style", "dashed"),
        ) if bd else None
        latex_fragments = [
            LatexFragmentData(
                x=f["x"], y=f["y"],
                latex_code=f.get("latex_code", ""),
                preamble_path=_portable_preamble(f.get("preamble_path", "")),
                svg_b64=f.get("svg_b64", ""),
                display_width=f.get("display_width", 200),
                display_height=f.get("display_height", 100),
                color=f.get("color", ""),
                snippet=f.get("snippet", ""),
                z=float(f.get("z", 0.0)),
                latex_scale=_latex_scale_in(f),
            )
            for f in data.get("latex_fragments", [])
        ]
        parameters = [
            ParameterData(
                x=pd["x"], y=pd["y"],
                params=[list(pair) for pair in pd.get("params", [])],
                preamble_path=_portable_preamble(pd.get("preamble_path", "")),
                svg_b64=pd.get("svg_b64", ""),
                display_width=pd.get("display_width", 200),
                display_height=pd.get("display_height", 80),
                show=bool(pd.get("show", True)),
                latex_scale=_latex_scale_in(pd),
            )
            for pd in data.get("parameters", [])
        ]
        analysis_items = [
            AnalysisData(
                x=a["x"], y=a["y"],
                source=list(a.get("source", [])),
                detector=[list(d) for d in a.get("detector", [])],
                lgref=list(a.get("lgref", [])),
                show=bool(a.get("show", True)),
                latex_scale=_latex_scale_in(a),
            )
            for a in data.get("analysis_items", [])
        ]
        shapes = [
            ShapeData(
                kind=s["kind"],
                x=s["x"], y=s["y"],
                rel_points=[tuple(pt) for pt in s.get("rel_points", [])],
                # "color" is the legacy field name — migrate transparently
                stroke_color=s.get("stroke_color", s.get("color", "#000000")),
                fill_color=s.get("fill_color", "#ffffff"),
                fill_style=s.get("fill_style", "none"),
                line_style=s.get("line_style", "solid"),
                line_end_start=s.get("line_end_start", "none"),
                line_end_end=s.get("line_end_end", "none"),
                line_width=float(s.get("line_width", 1.5)),
                rotation=float(s.get("rotation", 0.0)),
                head_width=float(s.get("head_width", 4.0)),
                head_length=float(s.get("head_length", 6.0)),
                arc_start=float(s.get("arc_start", 0.0)),
                arc_sweep=float(s.get("arc_sweep", 270.0)),
                closed=bool(s.get("closed", False)),
                expression=s.get("expression", ""),
                var=s.get("var", "x"),
                x_range=list(s.get("x_range", [0.0, 1.0])),
                y_range=list(s.get("y_range", [])),
                x_log=bool(s.get("x_log", False)),
                num=int(s.get("num", 200)),
                trace_var=s.get("trace_var", ""),
                trace_label=s.get("trace_label", ""),
                data=[list(p) for p in s.get("data", [])],
                flip_x=bool(s.get("flip_x", False)),
                z=float(s.get("z", 0.0)),
            )
            for s in data.get("shapes", [])
        ]
        model_defs = [
            ModelData(
                x=m["x"], y=m["y"],
                model_name=m.get("model_name", ""),
                model_type=m.get("model_type", ""),
                simulator=m.get("simulator", "SLiCAP"),
                params=[list(p) for p in m.get("params", [])],
                preamble_path=_portable_preamble(m.get("preamble_path", "")),
                svg_b64=m.get("svg_b64", ""),
                display_width=m.get("display_width", 200),
                display_height=m.get("display_height", 80),
                show=bool(m.get("show", True)),
                latex_scale=_latex_scale_in(m),
            )
            for m in data.get("model_defs", [])
        ]
        p = data.get("properties", {})
        properties = DocumentProperties(
            title=p.get("title", ""),
            author=p.get("author", ""),
            project=p.get("project", ""),
            created=p.get("created", ""),
            last_modified=p.get("last_modified", ""),
            page_size=p.get("page_size", "A4"),
            page_width_mm=float(p.get("page_width_mm", 210.0)),
            page_height_mm=float(p.get("page_height_mm", 297.0)),
            is_subcircuit=p.get("is_subcircuit", False),
            subcircuit_ports=list(p.get("subcircuit_ports", [])),
            subcircuit_params=[list(pair) for pair in p.get("subcircuit_params", [])],
            control_section=p.get("control_section", ""),
            implicit_casts=bool(p.get("implicit_casts", True)),
        )
        return cls(components=components, wires=wires,
                   junctions=junctions, free_texts=free_texts,
                   libs=libs, images=images,
                   border=border, latex_fragments=latex_fragments,
                   parameters=parameters, analysis_items=analysis_items,
                   hyperlinks=hyperlinks, shapes=shapes,
                   pins=[PinData(x=float(p["x"]), y=float(p["y"]), name=p.get("name", ""), number=int(p.get("number", 1)))
                         for p in data.get("pins", [])],
                   symbol_texts=[SymbolTextData(x=float(t["x"]), y=float(t["y"]), content=t.get("content", ""), size=float(t.get("size", 8.0)))
                                 for t in data.get("symbol_texts", [])],
                   opaques=[OpaqueData(x=float(o["x"]), y=float(o["y"]), xml=o.get("xml", "")) for o in data.get("opaques", [])],
                   origin=(list(data["origin"]) if data.get("origin") else None),
                   model_defs=model_defs, properties=properties,
                   label_offsets=str(data.get("label_offsets", "local")))

    def normalize_origin(self, grid_size: int = 5) -> None:
        """Shift all positions so the bounding-rect centre lands on the origin.

        Keeps every item on the grid by snapping the shift to grid_size.
        Called before saving so the file always loads with content near (0,0).
        """
        xs, ys = [], []
        for c in self.components:
            xs.append(c.x); ys.append(c.y)
        for w in self.wires:
            for px, py in w.points:
                xs.append(px); ys.append(py)
        for j in self.junctions:
            xs.append(j.x); ys.append(j.y)
        for item in (*self.free_texts, *self.hyperlinks,
                     *self.libs, *self.images, *self.latex_fragments,
                     *self.parameters, *self.analysis_items, *self.model_defs):
            xs.append(item.x); ys.append(item.y)
        for s in self.shapes:
            xs.append(s.x); ys.append(s.y)
        if self.border is not None:
            xs.append(self.border.x); ys.append(self.border.y)

        if not xs:
            return

        cx = (min(xs) + max(xs)) / 2
        cy = (min(ys) + max(ys)) / 2
        dx = round(cx / grid_size) * grid_size
        dy = round(cy / grid_size) * grid_size
        if dx == 0 and dy == 0:
            return

        for c in self.components:
            c.x -= dx; c.y -= dy
        for w in self.wires:
            w.points = [(px - dx, py - dy) for px, py in w.points]
        for j in self.junctions:
            j.x -= dx; j.y -= dy
        for item in (*self.free_texts, *self.hyperlinks,
                     *self.libs, *self.images, *self.latex_fragments,
                     *self.parameters, *self.analysis_items, *self.model_defs):
            item.x -= dx; item.y -= dy
        for s in self.shapes:
            s.x -= dx; s.y -= dy
        if self.border is not None:
            self.border.x -= dx; self.border.y -= dy

    def save(self, path: Path) -> None:
        self.normalize_origin()
        doc_type = "poster" if str(path).lower().endswith(".slicap_poster") else "schematic"
        path.write_text(self.to_json(doc_type), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> SchematicData:
        return cls.from_json(path.read_text(encoding="utf-8"))
