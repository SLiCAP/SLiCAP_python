"""NGspice SPICE netlist builder.

Produces a standard SPICE netlist from an NGspice schematic
(``.spice_sch``).  The format is:

    * Title
    .include "lib/..."
    .param ...

    R1 N+ N- 1k
    ...

    .end

Parameter formatting follows NGspice conventions:
  - R, C, L, E, G, F, H, K: the ``value`` param is written positionally;
    any remaining params use ``key=value`` notation.
  - V, I sources: written as ``dc val [ac val] [tran val]``.
  - B (behavioral): written as ``V=expr`` / ``I=expr``.
  - All other elements (Q, M, J, Z, D, S, W, T, X, O ...):
    use ``key=value`` for all params.
"""
from __future__ import annotations

from PySide6.QtCore import QPointF

from SLiCAP.SLiCAPlex import _replaceScaleFactors

from .connectivity import resolve_nets, _rpt
from .netlist import library_lines, definition_lines, NetlistError


_ANNOTATION = {"0", "port"}

# Prefixes whose first param ("value") is written positionally in SPICE.
_POSITIONAL_VALUE = {"R", "C", "L", "E", "G", "F", "H", "K"}

# Param names whose values must NOT be wrapped in {} (boolean/integer flags).
_NO_BRACES = {"noisy", "off"}

# Param names handled outside _format_params (e.g. converted to ON/OFF in
# _element_lines) and therefore excluded from all param output here.
_SKIP_PARAMS = {"onoff"}

# Devices whose initial state "off" is the instance parameter onoff of
# SLiCAPprotos.py (2026-11-20, the NGspice symbols carry every parameter of
# that list): 0 writes the keyword off, 1 or empty leaves the default, on.
_OFF_DEVICES = {"D", "Q", "J", "Z", "M"}


def _convert_braced(text: str) -> str:
    """Convert every ``{…}`` group of a composed waveform string.

    A stimulus is built as ``PULSE({0} {0.3} {1n} …)`` - the values are the
    user's SLiCAP notation, so they need the same boundary conversion as any
    other value. ``1n`` happens to mean the same in both notations, but
    ``1M`` would reach NGspice as 1 milli (Anton, 2026-08-16).
    """
    import re
    from SLiCAP.SLiCAPngspice import _deck_expr
    return re.sub(r"\{([^{}]*)\}",
                  lambda m: _deck_expr(m.group(1), "stimulus"), text)


def _param_text(value: str) -> str:
    """A ``.param`` / ``.subckt`` default as deck text (same converter)."""
    from SLiCAP.SLiCAPngspice import _deck_expr
    return _deck_expr(value, "parameter")


def _wrap(value: str, key: str = "") -> str:
    """A value as NGspice deck text.

    Values are written in SLiCAP notation and converted at THIS boundary by
    the one shared converter (:func:`SLiCAP.SLiCAPngspice._deck_expr`): scale
    factors are expanded, constants such as ``pi`` are evaluated, symbols are
    kept in braces for NGspice to resolve from its own ``.param``, and
    anything that is not SLiCAP notation is refused with a message.

    Braced expressions used to be passed through untouched, so a ``1M``
    inside ``{2*1M}`` reached NGspice as 1 milli - silently wrong by a factor
    of a million; and ``pi`` in a value aborted the run from the log file
    rather than at the user's screen (Anton, 2026-08-16).

    Skips conversion when the key is a known boolean / integer flag
    (listed in _NO_BRACES)."""
    from SLiCAP.SLiCAPngspice import _deck_expr
    v = value.strip()
    if not v or key in _NO_BRACES:
        return _replaceScaleFactors(v)
    if key.lower() == "ic" and "," in v:
        # an initial condition of several values, vbe,vce of a BJT,
        # vds,vgs,vbs of a MOSFET or v1,i1,v2,i2 of a transmission line
        # (SLiCAPprotos.py): each one converted
        return ",".join(_deck_expr(part.strip(), key) for part in v.split(","))
    return _deck_expr(v, key or "value")


def _node_resolver(components: list, wires: list):
    from .connectivity import net_name_conflicts
    conflicts = net_name_conflicts(components, wires)
    if conflicts:
        raise NetlistError(["net with several names: " + ", ".join(c) for c in conflicts])
    net_map = resolve_nets(components, wires)

    def _node(comp, lx: float, ly: float) -> str:
        return net_map.get(_rpt(comp.mapToScene(QPointF(lx, ly))), "?")

    return _node


def _expand_pwl(params: dict) -> str:
    """Read a PWL data file and return a PWL(...) string for the netlist."""
    path = params.get("_pwl_file", "").strip()
    if not path:
        raise NetlistError(["PWL source has no file selected."])
    try:
        tokens = open(path).read().split()
    except OSError as exc:
        raise NetlistError([f"Cannot read PWL file '{path}': {exc}"]) from exc
    if len(tokens) % 2 != 0:
        raise NetlistError([f"PWL file '{path}' has an odd number of tokens (need T V pairs)."])
    from SLiCAP.SLiCAPngspice import _deck_expr
    inner = " ".join("{0} {1}".format(_deck_expr(tokens[i], "PWL time"),
                                      _deck_expr(tokens[i + 1], "PWL value"))
                     for i in range(0, len(tokens), 2))
    r  = params.get("_pwl_r",  "").strip()
    td = params.get("_pwl_td", "").strip()
    suffix = (f" r={r}" if r else "") + (f" td={td}" if td else "")
    return f"PWL({inner}){suffix}"


def _format_params(prefix: str, params: dict) -> list[str]:
    """Return param tokens for an NGspice element line."""
    parts: list[str] = []

    if prefix in _POSITIONAL_VALUE:
        val = params.get("value", "").strip()
        if val:
            parts.append(_wrap(val))
        for k, v in params.items():
            if k == "value" or k.startswith("_") or k in _SKIP_PARAMS:
                continue
            v = v.strip()
            if v:
                parts.append(f"{k}={_wrap(v, k)}")

    elif prefix in ("V", "I"):
        # dc/ac/tran are owned by the source-stimuli dialog, nothing else.
        # The symbol's generic "value" field was a second key for the DC
        # value (a Windows user's "V1 1 0" lost its 1 V, 2026-09-28) and
        # was REMOVED from the NGspice V/I symbols on 2026-11-07; old files
        # and frozen symbol caches are migrated on load. A source without
        # any stimulus netlists as "V1 1 0", a 0 V source: INTENDED, a
        # missing-value check was offered and DECLINED (Anton, 2026-11-07).
        dc = params.get("dc", "").strip()
        if dc:
            parts.append(f"dc {_wrap(dc)}")
        ac = params.get("ac", "").strip()
        if ac:
            parts.append("ac " + " ".join(_wrap(t) for t in ac.split()))
        tran = params.get("tran", "")
        if tran.strip() == "_PWL_":
            parts.append(_expand_pwl(params))
        elif tran.strip():
            # PULSE(...) / SIN(...) composed by the dialog: its {values} are
            # SLiCAP notation and are converted here, at the one boundary.
            parts.append(_convert_braced(tran.strip()))

    elif prefix == "B":
        for k, v in params.items():
            if k.startswith("_") or k in _SKIP_PARAMS:
                continue
            v = v.strip()
            if v:
                parts.append(f"{k}={_wrap(v, k)}")

    else:
        # Q, M, J, Z, D, S, W, T, X and everything else
        for k, v in params.items():
            if k.startswith("_") or k in _SKIP_PARAMS:
                continue
            v = v.strip()
            if v:
                parts.append(f"{k}={_wrap(v, k)}")

    return parts


def _element_lines(components: list, node_fn) -> list[str]:
    lines:  list[str] = []
    errors: list[str] = []

    for comp in components:
        if comp.symbol_name in _ANNOTATION:
            continue

        prefix = comp.prefix or "X"
        pins   = comp.pin_positions()
        nodes  = [node_fn(comp, px, py) for px, py in pins]
        refs   = list(comp.refs)
        model  = comp.model
        params = dict(comp.params)  # preserve insertion order

        cid = comp.instance_id

        if any("?" in n for n in nodes):
            errors.append(f"{cid}: missing connection - '?' in a node name.")
        if any("?" in r for r in refs):
            errors.append(f"{cid}: missing reference - '?' in a referenced element name.")
        if model and "?" in model:
            errors.append(f"{cid}: missing model - '?' in model name.")
        for k, v in params.items():
            if v.strip() and "?" in v:
                errors.append(f"{cid}: missing value - '?' in parameter '{k}'.")

        parts = [cid] + nodes + refs
        if model:
            parts.append(model)
        try:
            parts.extend(_format_params(prefix, params))
        except ValueError as exc:
            # A value the deck converter cannot read. It used to abort
            # generation with a ValueError that only the terminal saw
            # (Anton, 2026-08-19); it is a netlist error like any other, so
            # it is collected WITH the element name and reported.
            errors.append(f"{cid}: {exc}")
            continue

        # Voltage- and current-controlled switches end with ON or OFF
        if prefix in ("S", "W"):
            onoff = params.get("onoff", "0").strip()
            parts.append("ON" if onoff == "1" else "OFF")
        elif prefix in _OFF_DEVICES:
            onoff = params.get("onoff", "").strip()
            if onoff == "0":
                parts.append("off")
            elif onoff not in ("", "1"):
                errors.append(f"{cid}: onoff is 0 (off) or 1 (on), not '{onoff}'.")
                continue

        lines.append(" ".join(parts))

    if errors:
        raise NetlistError(errors)
    return lines


def _include_lines(lib_item, root) -> list[str]:
    """NGspice netlists go straight to ngspice (no SLiCAPyacc parse, so no
    "cannot find library" backstop): every library file as an absolute
    ``.include`` for THIS machine."""
    return [f'.include "{path}"'
            for _d, path, _c, _exists in lib_item.resolved_entries(root)]


def _name_errors(names, where: str) -> list[str]:
    """The reasons SLiCAPlex.check_name() gives for *names* in the dialect
    "ngspice", each prefixed by *where* (NAMES.md N.3.b)."""
    from SLiCAP.SLiCAPlex import check_name
    reasons = [check_name(str(n).strip().strip("{}"), "ngspice") for n in names
               if str(n).strip()]
    return ["{0}: {1}".format(where, r) for r in reasons if r]


def _ngspice_param_lines(param_item, exclude=None) -> list[str]:
    """A parameter block in NGspice notation; a value the notation cannot
    express, or a name NGspice cannot take, is a netlist error, not a
    crash."""
    errors = _name_errors([n for n, _v in param_item.params], "parameter block")
    if errors:
        raise NetlistError(errors)
    try:
        return param_item.param_lines(exclude=exclude, value_fn=_param_text)
    except ValueError as exc:
        raise NetlistError([f"parameter block: {exc}"]) from exc


def build_ngspice_netlist(
    components:      list,       # list[ComponentItem]
    wires:           list,       # list[WireItem]
    title:           str  = "schematic",
    libs:            list = None, # list[LibraryItem]  (.include lines)
    params:          list = None, # list[ParameterItem] (.param lines)
    control_section: str  = "",   # body of .control…endc (without the wrapper)
    raw_path:        str  = "",   # path for explicit `write` at end of .control
    program_netlist: bool = False, # True → plain netlist, no .control block
    model_defs:      list = None, # list[ModelItem]  (.model blocks on the schematic)
) -> str:
    """Build a NGspice SPICE netlist string.

    When *program_netlist* is ``False`` (default) a ``.control save all … .endc``
    block is emitted for interactive use.  When ``True`` the control block is
    omitted, producing a plain program netlist (``.spice_cir``) suitable for use with
    the SLiCAP simulation API (``sl.op``, ``sl.ac``, etc.), which appends its
    own control block at run time.

    When *raw_path* is provided (interactive mode only), a ``write`` command is
    appended inside ``.control`` so the raw file is written unconditionally.
    """
    _node = _node_resolver(components, wires)

    title_line = f'"{title}"' if " " in title else title
    lines: list[str] = [title_line]

    # library lines, parameter and model blocks: the shared writers of
    # netlist.py, with this dialect's spelling of an include and of a value
    lines.extend(library_lines(libs, _include_lines))
    lines.extend(definition_lines(params, model_defs, _ngspice_param_lines))

    lines.append("")
    lines.extend(_element_lines(components, _node))

    if not program_netlist:
        lines.append("")
        lines.append(".control")
        lines.append("save all")
        if control_section.strip():
            lines.extend(control_section.splitlines())
        if raw_path:
            lines.append(f"write {raw_path}")
        lines.append(".endc")

    lines += ["", ".end"]
    return "\n".join(lines)


def build_ngspice_subckt(
    components:   list,        # list[ComponentItem]
    wires:        list,        # list[WireItem]
    name:         str,         # subcircuit (.subckt) name
    ports:        list,        # ordered node names exposed to the parent
    params:       list = None, # list[(name, default)] overridable parameters
    params_items: list = None, # list[ParameterItem] — internal .param definitions
    libs:         list = None, # list[LibraryItem]  (.include lines, e.g. models)
    model_defs:   list = None, # list[ModelItem]    (.model blocks inside the .subckt)
) -> str:
    """Build an NGspice subcircuit library (``.spice_lib``) — one ``.subckt``.

    Mirrors :func:`SLiCAP.schematic.netlist.build_subcircuit`, but emits SPICE
    element lines (this module's :func:`_element_lines`) and **comments the
    title line**: ngspice parses the first line of an ``.include``d file as an
    element, so a bare title would be a syntax error — ``* <name>`` makes it a
    comment.  Ports are emitted in the given order (the parent wires to these
    named nets); a ground (node 0) stays global and is never a port.
    """
    _node = _node_resolver(components, wires)

    title_line = f"* {name}"
    # The banner is DOCUMENTATION for the human opening the file: the
    # names are the CONVENTION the tools derive, and nothing ever parses
    # these lines back (Anton, 2026-08-04) - a renamed file must not be
    # able to lie to a tool.
    banner = ["*" * 50,
              "* NGspice subcircuit definition",
              f"* Subcircuit symbol: {name}.spice_sym",
              f"* Subcircuit schematic: {name}.spice_sch",
              "*" * 50]

    subckt = f".subckt {name}"
    if ports:
        subckt += " " + " ".join(ports)
    if params:
        errors = _name_errors([k for k, _v in params], "subcircuit default")
        if errors:
            raise NetlistError(errors)
        # .subckt defaults are bare (the body references them as {name}); only
        # the SLiCAP->NGspice scale-factor notation needs translating here.
        try:
            subckt += " " + " ".join(f"{k}={_param_text(str(v).strip())}"
                                     for k, v in params if str(k).strip())
        except ValueError as exc:
            raise NetlistError([f"subcircuit default: {exc}"]) from exc

    lines: list[str] = [title_line, *banner]

    # Library includes from the subcircuit schematic (device models, nested
    # subcircuits).  Without them the definition is incomplete: BJTamp's Q1/Q2
    # lost their BC847 model because "inc BC847.lib" was dropped here (Anton,
    # 2026-08-05).  Emitted OUTSIDE the .subckt — .include is a file-level
    # directive and models are global in ngspice.  Same path resolution as
    # build_ngspice_netlist (relative paths resolve against the project root,
    # which is the working directory of every run).
    lines.extend(library_lines(libs, _include_lines))

    lines += ["", subckt]

    # Internal .param definitions (a param passed on the .subckt line wins)
    # and the .model blocks drawn on the subcircuit schematic (2026-09-20):
    # the shared writers.
    passed = {str(k).strip().strip("{}") for k, _ in (params or [])}
    lines.extend(definition_lines(
        params_items, model_defs,
        lambda item: _ngspice_param_lines(item, exclude=passed)))

    lines.append("")
    lines.extend(_element_lines(components, _node))

    # NO ".end" here (Anton, 2026-08-05): this file is .include'd into a
    # parent deck, and ngspice reads ".end" as end-of-NETLIST — it would
    # truncate the including circuit.  The SLiCAP library keeps its ".end"
    # (that dialect's file format requires it); this is one of the recorded
    # dialect differences.
    lines += ["", ".ends"]
    return "\n".join(lines)
