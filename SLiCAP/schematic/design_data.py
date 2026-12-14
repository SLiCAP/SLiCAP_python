"""Design-data manifest (SLNG.md "Design data panel", 2026-07-11).

The instruction runner writes ``results/design_data.json`` after every run:
the generated ``main.py`` imports the instruction file as a module and then
calls :func:`write_run_manifest`. That records the file and every project
file it imported. The Design data panel only READS the manifest
(:func:`read_manifest`).

Files stay the source of truth (ACDE.md): the manifest is a rebuildable
index — variable name, runtime type, preview data, artifact pointer — and
is never the only holder of design information. Sympy content persists as
``srepr`` (re-parseable text) plus the rendered LaTeX string, NEVER as
pickles. A figure is not part of the manifest: every plot saves its image in
the img folder and its curves and settings in
``results/<fileName>.figure.npz`` (SLiCAPplots, 2026-12-08), from which it is
opened again with its cursors.

Manifest structure (one per project, sections keyed by Python file)::

    {"version": 1,
     "sections": {
        "GUItest.py": {
            "hash": "<sha1 of the source at run time>",
            "timestamp": <epoch seconds>,
            "variables": [
                {"name": "LAPLACE1", "kind": "result",
                 "class": "SLiCAPinstruction.instruction", ...preview...},
                ...]}}}

The per-section source hash gives the panel its staleness test: when the
current instruction file no longer hashes to the recorded value, the
section is shown greyed. Writes are atomic (temp file + rename), so two
runs cannot corrupt the manifest. This module must stay import-light on
the Qt side: no PySide imports here.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

MANIFEST_NAME = "design_data.json"

# Friendly type keys ("kinds") the view preferences filter on. Anything not
# classified below is reported as kind "other" with its class name, so the
# panel can COUNT it as hidden — nothing silently disappears — and the
# preferences can enable it once it is added there.
KNOWN_KINDS = ["result", "circuit", "figure", "traces", "measurements",
               "dataset", "expression", "matrix", "snippet", "number",
               "array", "list", "text", "other"]

# A lone object of a family is FILTERED as its family: `MEAS4 = sl.measure(...)`
# is classified "measurement" (the dict form is "measurements") and a single
# trace is "trace", but the view preferences offer one entry per CONCEPT.
# Without this a single measurement fell through to "other", which is hidden
# by default, so MEAS4 was silently absent from the panel (Anton, 2026-08-03).
KIND_FAMILY = {"measurement": "measurements", "trace": "traces",
               "axis": "figure", "statespace": "matrix", "numbers": "list"}


def filter_kind(kind: str) -> str:
    """The kind the view preferences filter on, for a possibly lone object."""
    return KIND_FAMILY.get(kind, kind)

# Result attributes worth exposing as expandable children of a result
# entry (Anton, 2026-07-12: the reference documents these per instruction
# under "Return value attributes" — e.g. doPZ → poles, zeros, DCvalue).
# doMatrix(method="tc") adds Nr, Cr, Rr and reactances (2026-10-18).
# Only attributes with a non-empty value are listed.
_RESULT_ATTRS = ["laplace", "numer", "denom", "poles", "zeros", "DCvalue",
                 "dc", "dcSolve", "onoise", "inoise", "ovar", "ivar",
                 "time", "impulse", "stepResp", "solve", "M", "Iv", "Dv",
                 "Nr", "Cr", "Rr", "reactances", "stateSpace"]

# A result object of another kind than a SLiCAP instruction presents
# itself to the Design data with the class attribute ``design_data_attrs``,
# the tuple of attribute names to list as its children (2026-11-16). It
# is classified "result"; ``dataType`` and ``simType`` go into the header
# when it has them, and ``laplace`` gives the typeset preview as for an
# instruction result.
_SELF_DESCRIBING = "design_data_attrs"


# dataType of a pole-zero analysis (doPoles, doZeros, doPZ) -> viewer heading
_PZ_TYPES = {"poles": "Poles", "zeros": "Zeros", "pz": "Poles and zeros"}


def _is_numbers(value) -> bool:
    """A non-empty list or tuple of plain real numbers (no bool)."""
    import numpy as np
    return (isinstance(value, (list, tuple)) and bool(value) and all(
        isinstance(v, (int, float, np.integer, np.floating))
        and not isinstance(v, bool) for v in value))


def _class_name(value) -> str:
    c = type(value)
    return f"{c.__module__}.{c.__qualname__}"


def classify(value) -> str:
    """Friendly type key of an instruction-file variable."""
    import sympy as sp
    import numpy as np
    cname = _class_name(value)
    if cname.endswith("SLiCAPinstruction.instruction"):
        return "result"
    if hasattr(type(value), _SELF_DESCRIBING):
        return "result"
    if cname.endswith("SLiCAPprotos.circuit"):
        return "circuit"
    if cname.endswith("SLiCAPplots.figure"):
        return "figure"
    # An axis is a first-class object since phase 7 (AX1 = sl.traceAxis(...)),
    # so it must not fall through to "other", which is hidden by default -
    # four axes vanished from the panel that way (Anton, 2026-08-03). It is
    # FILTERED with the figures (KIND_FAMILY): one entry per concept.
    if cname.endswith("SLiCAPplots.axis"):
        return "axis"
    if cname.endswith("SLiCAPprotos.Snippet"):
        return "snippet"
    # the realization of doStateSpace (a named tuple A, B, C, D, x, u, y);
    # filtered with the matrices (KIND_FAMILY)
    if cname.endswith("SLiCAPstateSpace.StateSpace"):
        return "statespace"
    # A dataset: the numeric arrays of one analysis, which sl.make_traces()
    # and sl.measure() read. It reaches the instruction file as
    # SP1 = sl.makeSpectrum(...) or D1 = sl.makeDataset(...). Without this
    # branch it is "other", which the panel hides, so the variable would be
    # invisible (Anton, 2026-12-01).
    from SLiCAP.SLiCAPtraces import dataset as _dataset
    if isinstance(value, _dataset):
        return "dataset"
    # A trace set: identified by the class, not by its module path - the
    # trace class lives in SLiCAPtraces and is re-exported by SLiCAPplots.
    from SLiCAP.SLiCAPtraces import trace as _trace, measurement as _meas
    if isinstance(value, dict) and value and all(
            isinstance(v, _trace) for v in value.values()):
        return "traces"
    # a measured value, and a dict of them (the n x 1 case: several
    # variables at one condition, e.g. an operating point)
    if isinstance(value, _meas):
        return "measurement"
    if isinstance(value, dict) and value and all(
            isinstance(v, _meas) for v in value.values()):
        return "measurements"
    # any other dict is a record ({signal: clock domain} of a system run,
    # for instance): filtered with the lists and shown field by field, so
    # it does not fall through to "other", which the panel cannot open
    # (Anton, 2026-11-17: "the whole domain is not viewable")
    if isinstance(value, dict):
        return "list"
    if isinstance(value, sp.MatrixBase):
        return "matrix"
    if isinstance(value, sp.Basic):
        return "expression"
    # True or False is a WORD, not a number: "number" would show it as
    # 1.0. It was "other" until 2026-11-28, and "other" carries no value
    # at all, so the manifest held the name of a flag without its state:
    # the stopped and ended of a system run, and the slope of a net
    if isinstance(value, bool):
        return "text"
    if isinstance(value, (int, float, complex)):
        return "number"
    if isinstance(value, np.ndarray):
        return "array"
    # coefficient lists are kept as JSON numbers, so a GUI can read them
    # back (filtered with the lists: KIND_FAMILY)
    if _is_numbers(value):
        return "numbers"
    if isinstance(value, (list, tuple)):
        return "list"
    if isinstance(value, str):
        return "text"
    return "other"


def _slicap_latex(expr) -> str:
    """LaTeX via SLiCAP's own chokepoint (engineering notation + IEEE
    upright subscripts — the same typesetting as the schematic labels);
    plain sympy.latex as fallback. Raw sympy would print numeric
    coefficients as giant exact rationals."""
    import sympy as sp
    try:
        from SLiCAP.SLiCAPlatex import exprLatex
        from SLiCAP.SLiCAPlatex import sub2rm
        s = exprLatex(expr)
        return sub2rm(s) if s else sp.latex(expr)
    except Exception:
        return sp.latex(expr)


def _sympy_preview(expr) -> dict:
    import sympy as sp
    # LaTeX math must stay WHOLE. Truncating it mid-expression breaks brace
    # balance, so pdflatex aborts with "File ended while scanning \frac" and
    # the data viewer cannot typeset it — even though the HTML report renders
    # the same (full) string with MathJax. Keep the latex complete; only for a
    # pathologically large expression drop it entirely, so the viewer falls
    # back to the pprint text cleanly instead of to invalid LaTeX. (pprint and
    # srepr are plain text — truncating those is harmless.)
    latex = _slicap_latex(expr)
    if len(latex) > 200_000:
        latex = ""
    # the free symbols say what an expression is a function of: the Traces
    # dialog offers one in s, f or t as a source (TRACES.md phase 9)
    symbols = sorted(str(v) for v in getattr(expr, "free_symbols", ()))
    return {"pprint": sp.pretty(sp.N(expr, 4))[:2000],
            "latex":  latex,
            "srepr":  sp.srepr(expr)[:5000],
            "symbols": symbols}


def _pz_preview(result, data_type: str) -> dict:
    """The pole-zero table of the report (LaTeXformatter.pz), and the text of
    listPZ() for a viewer without LaTeX. *data_type* selects what is listed:
    "poles", "zeros" or "pz" (both).  Parameter stepping is not supported by
    either formatter."""
    from copy import copy
    from SLiCAP.SLiCAPlatex import LaTeXformatter
    from SLiCAP.SLiCAPtxt import TXTformatter
    selection = copy(result)
    selection.dataType = data_type
    if data_type == "poles":
        selection.zeros = []
    if data_type == "zeros":
        selection.poles = []
    try:
        # color=None: no preamble colour definitions needed, as for circuits
        latex = str(LaTeXformatter().pz(selection, color=None))
    except Exception:                      # a table must never kill a run
        latex = ""
    try:
        text = str(TXTformatter().pz(selection)).strip()
    except Exception as exc:
        text = str(exc)[:200]
    if len(latex) > 200_000:
        latex = ""
    title = _PZ_TYPES[data_type]
    return {"latex": latex, "pprint": text[:20000],
            "sections": [{"title": title, "latex": latex,
                          "text": text[:20000]}]}


def _preview(value, kind: str) -> dict:
    """Kind-specific preview data for the manifest; must stay JSON-safe."""
    import sympy as sp
    try:
        if kind in ("expression", "matrix"):
            return _sympy_preview(value)
        if kind == "result":
            out = {}
            for attr in ("dataType", "gainType", "detLabel", "simType"):
                v = getattr(value, attr, None)
                if isinstance(v, str):
                    out[attr] = v
            out["step"] = bool(getattr(value, "step", False))
            expr = getattr(value, "laplace", None)
            if isinstance(expr, sp.Basic):
                out.update(_sympy_preview(expr))
            # expandable children: all non-empty return-value attributes
            # (Anton, 2026-07-12 — poles/zeros/DCvalue etc. of a doPZ)
            out["attributes"] = _attr_entries(value)
            if out.get("dataType") in _PZ_TYPES and not out["step"]:
                out.update(_pz_preview(value, out["dataType"]))
            return out
        if kind == "circuit":
            return _circuit_preview(value)
        if kind == "snippet":
            return {"value": str(getattr(value, "snippet", value))[:5000],
                    "format": str(getattr(value, "format", "")),
                    "path": str(getattr(value, "saved_path", ""))}
        if kind == "statespace":
            r, m, p = value.A.rows, value.B.cols, value.C.rows
            rows = ["x^T = " + sp.pretty(value.x.T, use_unicode=False),
                    "u^T = " + sp.pretty(value.u.T, use_unicode=False),
                    "y^T = " + sp.pretty(value.y.T, use_unicode=False)]
            return {"value": f"{r} states, {m} inputs, {p} outputs",
                    "pprint": "\n".join(rows)[:2000]}
        if kind == "numbers":
            nums = [float(v) for v in value]
            return {"value": nums,
                    "pprint": ", ".join("{0:.6g}".format(v) for v in nums)[:2000]}
        if kind == "list":
            if isinstance(value, dict):
                # a record: one child row per field, each classified
                return {"value": "{0} field{1}".format(
                            len(value), "" if len(value) == 1 else "s"),
                        "pprint": "\n".join(
                            "{0}: {1}".format(k, v)
                            for k, v in list(value.items())[:50])[:2000],
                        "attributes": _dict_entries(value)}
            if value and all(isinstance(it, str) for it in value):
                # a list of names (the parameters of a filter design):
                # the names themselves, not "3 items"
                return {"value": ", ".join(value)[:200],
                        "pprint": "\n".join(value)[:2000]}
            items = list(value)[:6]
            parts = []
            for it in items:
                if isinstance(it, sp.Basic):
                    parts.append(sp.pretty(sp.N(it, 4)))
                else:
                    parts.append(repr(it))
            if len(value) > 6:
                parts.append(f"… ({len(value)} items in total)")
            out = {"value": f"{len(value)} items",
                   "pprint": "\n".join(parts)[:2000]}
            # a list of records (dicts): one expandable child per record,
            # the record's fields as its children, so a table of sections
            # or rows shows as rows (2026-11-16)
            if all(isinstance(it, dict) for it in value):
                out["attributes"] = [
                    {"name": f"[{i}]", "kind": "list", "class": "builtins.dict",
                     "value": ", ".join(str(it.get(k)) for k in it
                                        if isinstance(it.get(k), str)),
                     "attributes": _dict_entries(it)}
                    for i, it in enumerate(value[:100])]
            return out
        if kind == "figure":
            return {"fileName": getattr(value, "fileName", ""),
                    "fileType": getattr(value, "fileType", ""),
                    "traces": list(getattr(value, "traceDict", {}))[:100]}
        if kind == "dataset":
            return _dataset_preview(value)
        if kind == "traces":
            # expandable children, like a result's attributes: one row per
            # TRACE, so the explorer shows what is in the dictionary instead
            # of only its name (Anton, 2026-07-31)
            return {"labels": list(value)[:100],
                    "value": "{0} trace{1}".format(
                        len(value), "" if len(value) == 1 else "s"),
                    "attributes": _trace_entries(value)}
        if kind == "axis":
            # what it SHOWS and how: the traces on it, then its own
            # attributes (scales, labels, limits) like a trace's
            traces = list(getattr(value, "traces", []))
            return {"value": "{0} trace{1} on {2}".format(
                        len(traces), "" if len(traces) == 1 else "s",
                        "a polar axis" if getattr(value, "polar", False)
                        else "{0}/{1}".format(getattr(value, "xScale", "lin"),
                                              getattr(value, "yScale", "lin"))),
                    "labels": [str(getattr(t, "label", "")) for t in traces][:100],
                    "attributes": _object_entries(value)}
        if kind == "measurement":
            return {"value": "{0:.6g}{1}".format(
                        value.value, " " + value.units if value.units else ""),
                    "units": value.units}
        if kind == "measurements":
            return {"value": "{0} measurement{1}".format(
                        len(value), "" if len(value) == 1 else "s"),
                    "attributes": [
                        dict({"name": str(k), "kind": "measurement",
                              "class": _class_name(v)},
                             **_preview(v, "measurement"))
                        for k, v in list(value.items())[:100]]}
        if kind == "number":
            return {"value": repr(value)}
        if kind == "array":
            import numpy as np
            return {"shape": list(value.shape), "dtype": str(value.dtype),
                    "pprint": np.array2string(value, precision=4,
                                              threshold=24)[:2000]}
        if kind == "text":
            return {"value": str(value)[:500]}       # str: a bool is a word
    except Exception as e:               # preview must never kill the run
        return {"error": str(e)[:200]}
    return {}


def _circuit_preview(cir) -> dict:
    """Manifest preview for a circuit: the SAME tables the report shows.

    The tables come from SLiCAP's own LaTeX formatter (``elementData``,
    ``parDefs``, ``params``) — the panel and the report then show the same
    thing, from the same functions (Anton, 2026-08-16).  They are generated
    HERE, at manifest-write time, because that is where the circuit OBJECT
    lives: the GUI only ever reads the manifest, so a viewer could not call
    them.  Only strings are built (no pdflatex), and checking a circuit
    "never takes more than a second or so, even with transistor subcircuits"
    (Anton), so this is done eagerly.

    ``color=None``: no ``\\rowcolor``, so the tables need no colour
    definitions from a preamble.  A plain-text version of each table is
    stored alongside, so the viewer stays useful without a TeX installation.
    """
    from SLiCAP.SLiCAPlatex import LaTeXformatter

    def _txt(rows) -> str:
        if not rows:
            return "(none)"
        width = max(len(str(k)) for k, _v in rows)
        return "\n".join("{0}  {1}".format(str(k).ljust(width), v)
                         for k, v in rows)

    ltx = LaTeXformatter()
    sections = []
    for title, method, rows in (
            ("Element data", "elementData", _circuit_element_rows(cir)),
            ("Parameter definitions", "parDefs",
             [(k, v) for k, v in getattr(cir, "parDefs", {}).items()]),
            ("Undefined parameters", "params",
             [(p, "") for p in _circuit_undefined(cir)])):
        try:
            latex = str(getattr(ltx, method)(cir, color=None))
        except Exception as exc:                 # a table must never kill a run
            latex = ""
            rows = rows or [("error", str(exc)[:200])]
        sections.append({"title": title, "latex": latex, "text": _txt(rows)})

    elements = getattr(cir, "elements", {}) or {}
    nodes = getattr(cir, "nodes", []) or []
    errors = getattr(cir, "errors", 0)
    return {
        "title": str(getattr(cir, "title", "") or ""),
        "value": "{0} element{1}, {2} node{3}".format(
            len(elements), "" if len(elements) == 1 else "s",
            len(nodes), "" if len(nodes) == 1 else "s"),
        "errors": int(errors) if isinstance(errors, int) else 0,
        "sections": sections,
        # What the instruction dialogs validate against: the legal sources,
        # detectors and loop-gain references of THIS circuit.
        "attributes": _circuit_interface_entries(cir),
        "pprint": "\n\n".join("{0}\n{1}\n{2}".format(
            s["title"], "-" * len(s["title"]), s["text"]) for s in sections),
    }


def _circuit_element_rows(cir) -> list:
    """(refdes, model + nodes) rows — the plain-text element table."""
    rows = []
    for name, el in (getattr(cir, "elements", {}) or {}).items():
        nodes = " ".join(str(n) for n in (getattr(el, "nodes", []) or []))
        model = str(getattr(el, "model", "") or "")
        rows.append((str(name), (model + "  " + nodes).strip()))
    return rows


def _circuit_undefined(cir) -> list:
    """Names of the parameters that have no definition."""
    params = getattr(cir, "params", None)
    if isinstance(params, dict):
        return [str(p) for p in params.keys()]
    if params:
        return [str(p) for p in params]
    return []


def _circuit_interface_entries(cir) -> list[dict]:
    """Child rows: the circuit's legal sources, detectors and lgrefs."""
    out = []
    try:
        detectors = sorted(str(d) for d in cir.depVars())
    except Exception:
        detectors = []
    for label, names in (("sources", sorted(str(s) for s in
                                            getattr(cir, "indepVars", []) or [])),
                         ("detectors", detectors),
                         ("loop-gain references",
                          sorted(str(c) for c in
                                 getattr(cir, "controlled", []) or []))):
        out.append({"name": label, "kind": "list", "class": "list",
                    "value": "{0} item{1}".format(
                        len(names), "" if len(names) == 1 else "s"),
                    "pprint": "\n".join(names[:200]) or "(none)"})
    return out


def _object_entries(obj) -> list[dict]:
    """Child entries for every attribute an object carries, in class order.

    ``vars(obj)`` keeps the order the attributes were assigned in
    ``__init__``, which for a trace is the order of the class documentation:
    the data first, then the names, then how it is drawn. An attribute still
    at its default (``False`` or ``''``) is reported as *not set* rather than
    dropped: for a trace that is information - no colour means the axis
    assigns one from the ini cycle.
    """
    out = []
    for name, value in vars(obj).items():
        if name.startswith("_"):
            continue
        # 'False' and '' are the trace class's own "unset" markers; test them
        # without == , which on a numpy array returns an ARRAY
        if value is False or (isinstance(value, str) and not value.strip()):
            out.append({"name": str(name), "kind": "unset",
                        "value": "not set"})
            continue
        kind = classify(value)
        child = {"name": str(name), "kind": kind, "class": _class_name(value)}
        child.update(_preview(value, kind))
        out.append(child)
    return out


DECIMATE_BUCKETS = 75     # <= 4 * buckets points kept per trace in the manifest


def decimate(x, y, buckets: int = DECIMATE_BUCKETS) -> list:
    """A reduced copy of a trace for the manifest: the first, the minimum,
    the maximum and the last point of each of *buckets* slices, in x order,
    so that peaks survive and the file stays small. A trace of a few hundred
    points or fewer is kept as it is. Returns ``[[x, y], ...]`` of floats;
    points that are not finite are dropped (Anton, 2026-10-06: a trace
    placed on a schematic "must subsample as large as required but not
    larger")."""
    import numpy as np
    x = np.asarray(x, dtype=float).ravel()
    y = np.asarray(np.real(y), dtype=float).ravel()
    n = min(len(x), len(y))
    x, y = x[:n], y[:n]
    keep = np.isfinite(x) & np.isfinite(y)
    x, y = x[keep], y[keep]
    if len(x) <= 4 * buckets:
        return [[float(a), float(b)] for a, b in zip(x, y)]
    out = []
    edges = np.linspace(0, len(x), buckets + 1).astype(int)
    for i0, i1 in zip(edges[:-1], edges[1:]):
        if i1 <= i0:
            continue
        seg = y[i0:i1]
        idx = sorted({0, int(np.argmin(seg)), int(np.argmax(seg)), len(seg) - 1})
        out.extend([[float(x[i0 + i]), float(y[i0 + i])] for i in idx])
    return out


def subsample(points: list, n: int) -> list:
    """At most *n* points of ``[[x, y], ...]``, the extremes kept the same
    way as decimate: what a box on a schematic can resolve."""
    if n < 4 or len(points) <= n:
        return [list(p) for p in points]
    xs = [p[0] for p in points]; ys = [p[1] for p in points]
    return decimate(xs, ys, max(1, n // 4))


def manifest_traces(project_root) -> list:
    """The traces of the Design data with their decimated data:
    ``[(trace_var, label, [[x, y], ...]), ...]`` (Draw -> Function curve,
    trace source)."""
    out = []
    for e in _manifest_entries(project_root, "traces"):
        for child in e.get("attributes", []):
            if child.get("kind") == "trace" and child.get("data"):
                out.append((e["name"], child["name"], child["data"]))
    return out


def _trace_entries(traces) -> list[dict]:
    """Child entries of a trace dictionary: one row per trace.

    A trace is x/y data plus what it is called and how it is drawn, so the
    row carries the axis headings (``xName``/``yName`` - the two expressions
    it was built from), the number of points, the colour when one was chosen,
    and the first values of both arrays, formatted like an array row.
    """
    import numpy as np
    out = []
    for label, tr in list(traces.items())[:100]:
        x_data = np.asarray(getattr(tr, "xData", []))
        y_data = np.asarray(getattr(tr, "yData", []))
        info = ["{0} points".format(len(y_data))]
        colour = getattr(tr, "color", False)
        if colour:
            info.append("color: {0}".format(colour))
        entry = {"name": str(label), "kind": "trace",
                 "class": _class_name(tr),
                 "x": str(getattr(tr, "xName", "x")),
                 "y": str(getattr(tr, "yName", "y")),
                 "value": ", ".join(info)}
        # EVERY attribute of the trace object as a child row, in the order the
        # class defines them (Anton, 2026-07-31: "why not all the attributes?"
        # - a result lists all of its non-empty ones, so a trace should too).
        # The arrays can be opened and read like any other array; an attribute
        # left at its default is shown as "not set", because for a trace that
        # is meaningful: no colour means the axis assigns one.
        entry["attributes"] = _object_entries(tr)
        # the data itself, decimated: a trace placed on a schematic takes
        # its points from here after every run
        try:
            entry["data"] = decimate(x_data, y_data)
        except Exception:
            entry["data"] = []
        try:
            entry["pprint"] = "{0} = {1}\n{2} = {3}".format(
                entry["x"], np.array2string(x_data, precision=4,
                                            threshold=12)[:900],
                entry["y"], np.array2string(y_data, precision=4,
                                            threshold=12)[:900])
        except Exception:
            pass
        out.append(entry)
    return out


def _dict_entries(d: dict) -> list[dict]:
    """Child entries for the fields of a record (dict), each classified."""
    out = []
    for name, v in d.items():
        kind = classify(v)
        entry = {"name": str(name), "kind": kind, "class": _class_name(v)}
        entry.update(_preview(v, kind))
        out.append(entry)
    return out


def _dataset_preview(data) -> dict:
    """Manifest preview for a dataset: what it is a function of, how many
    points it holds, and one child row per SIGNAL.

    The signals are the children, and the abscissa is not one of them. The
    Traces dialog reads the child names as the signals the dataset offers
    (``trace_sources.signal_names``), so a row that is not a signal would
    be offered as one (2026-12-01).
    """
    x_name = str(getattr(data, "x_name", "") or "")
    x_data = getattr(data, "x_data", None)
    points = 0 if x_data is None else len(x_data)
    signals = dict(getattr(data, "signals", {}) or {})
    units = dict(getattr(data, "units", {}) or {})
    out = []
    for name, values in list(signals.items())[:100]:
        kind = classify(values)
        entry = {"name": str(name), "kind": kind, "class": _class_name(values)}
        entry.update(_preview(values, kind))
        if units.get(name):
            entry["units"] = str(units[name])
        out.append(entry)
    return {"value": "{0} signal{1}, {2} point{3} vs {4}".format(
                len(signals), "" if len(signals) == 1 else "s",
                points, "" if points == 1 else "s", x_name or "no abscissa"),
            "x_name": x_name,
            "points": points,
            "step": bool(getattr(data, "step_params", None)),
            "attributes": out}


def _attr_entries(result) -> list[dict]:
    """Child entries for a result's non-empty return-value attributes."""
    out = []
    # NGspice results carry their result DICT on the instruction's
    # <dataType> slot ({signal: scalar | array}, incl. the sweep vector) —
    # expose every signal as a child row (Anton, 2026-07-12: "where does
    # the result dictionary go?"). SLiCAP results are unaffected: their
    # dataType slots hold sympy objects, not dicts.
    data_type = getattr(result, "dataType", "")
    sig_dict = getattr(result, data_type, None) if data_type else None
    if isinstance(sig_dict, dict):
        for name, v in sig_dict.items():
            kind = classify(v)
            entry = {"name": str(name), "kind": kind, "class": _class_name(v)}
            entry.update(_preview(v, kind))
            out.append(entry)
    # Fourier harmonics table (sl.tran(..., fourier=…)): attached NEXT TO
    # the time-domain result on instr.fourier — mag/phase/normalized arrays
    # per harmonic + THD scalars (build-order items 3/4, 2026-07-12).
    four = getattr(result, "fourier", None)
    if isinstance(four, dict):
        for name, v in four.items():
            kind = classify(v)
            entry = {"name": f"fourier: {name}", "kind": kind,
                     "class": _class_name(v)}
            entry.update(_preview(v, kind))
            if isinstance(v, str):
                # the verbatim harmonics table: keep it whole (the generic
                # text preview caps at 500 chars)
                entry["value"] = v[:5000]
            out.append(entry)
    for attr in getattr(type(result), _SELF_DESCRIBING, _RESULT_ATTRS):
        v = getattr(result, attr, None)
        if v is None:
            continue
        if isinstance(v, (list, tuple, dict)) and not v:
            continue
        kind = classify(v)
        entry = {"name": attr, "kind": kind, "class": _class_name(v)}
        entry.update(_preview(v, kind))
        # the poles and zeros of a pole-zero analysis: the same table as the
        # result itself, for this list only
        if (attr in ("poles", "zeros") and data_type in _PZ_TYPES
                and not getattr(result, "step", False)):
            entry.update(_pz_preview(result, attr))
        out.append(entry)
    return out


def _source_hash(path: Path) -> str:
    try:
        return hashlib.sha1(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def variables_of(namespace: dict) -> list[dict]:
    """Manifest entries for the plottable/viewable variables of an executed
    instruction-file namespace. Dunders, modules, callables and classes are
    not design data and are skipped entirely."""
    import types
    out = []
    for name, value in namespace.items():
        if name.startswith("_"):
            continue
        if isinstance(value, (types.ModuleType, types.FunctionType,
                              types.BuiltinFunctionType, type)):
            continue
        if value is None:
            continue
        kind = classify(value)
        entry = {"name": name, "kind": kind, "class": _class_name(value)}
        entry.update(_preview(value, kind))
        out.append(entry)
    return out


def _manifest_entries(project_root, kind: str) -> list[dict]:
    """The manifest entries of one *kind*, newest section first, one per
    name (a name defined by two instruction files: the last run wins)."""
    from . import project
    manifest = read_manifest(project.folder("results", project_root))
    sections = sorted(manifest.get("sections", {}).values(),
                      key=lambda s: s.get("timestamp", 0), reverse=True)
    seen, out = set(), []
    for section in sections:
        for entry in section.get("variables", []):
            if entry.get("kind") == kind and entry.get("name") not in seen:
                seen.add(entry["name"])
                out.append(entry)
    return out


def manifest_results(project_root, data_type=None) -> list:
    """The result objects of the last runs, from the Design data, as
    ``[(name, dataType), ...]``, newest first; *data_type* (a string or a
    tuple of strings) keeps only the results of those data types. This is
    what a dialog offers when an instruction takes an earlier result as
    its input (2026-11-16)."""
    if isinstance(data_type, str):
        data_type = (data_type,)
    out = []
    for e in _manifest_entries(project_root, "result"):
        dt = e.get("dataType", "")
        if data_type is None or dt in data_type:
            out.append((e["name"], dt))
    return out


def manifest_figures(project_root) -> list:
    """The figure objects of the last runs, from the Design data: ``[(name,
    "img/<fileName>.svg"), ...]``. A Figure placed on a schematic links one
    by NAME; its image is derived here (Anton, 2026-10-06: "input for
    Figures and Snippets must be taken from the Variable pane")."""
    from . import project
    img = project.folder_rel("img", project_root)
    out = []
    for e in _manifest_entries(project_root, "figure"):
        if e.get("fileName"):
            out.append((e["name"], img + "/" + e["fileName"] + ".svg"))
    return out


def manifest_expressions(project_root, source_name: str) -> list[str]:
    """The expressions one instruction file produced, from the Design data:
    ``["TIME1.laplace", "TIME1.time", "NOISE1.onoise", "H", ...]``.

    Every attribute of kind ``expression`` of every result, as
    ``NAME.attribute``, plus every variable of kind ``expression`` by its
    name, in the order of the last run of *source_name*. This is what the
    snippet dialog offers for ``eqn``, ``eqnInline`` and ``expr`` (Anton,
    2026-11-09: "I can only select DC1.laplace? but there's much more").
    The list is empty until the file has run.
    """
    from . import project
    manifest = read_manifest(project.folder("results", project_root))
    section = manifest.get("sections", {}).get(source_name, {})
    out = []
    for entry in section.get("variables", []):
        kind, name = entry.get("kind"), entry.get("name", "")
        if kind == "expression":
            out.append(name)
        elif kind == "result":
            out.extend(f"{name}.{a['name']}" for a in entry.get("attributes", [])
                       if a.get("kind") == "expression")
    return out


def manifest_snippets(project_root) -> list:
    """The LaTeX snippet objects of the last runs, from the Design data:
    ``[(name, latex_code), ...]``. The text is the snippet itself, so a
    snippet needs no saved file to be placed (``EX1 = ltx.expr(e)``). Other
    formats are left out: only LaTeX can be typeset on a schematic."""
    out = []
    for e in _manifest_entries(project_root, "snippet"):
        if str(e.get("format", "")).lower() == "latex" and e.get("value"):
            out.append((e["name"], str(e["value"])))
    return out


def manifest_path(results_dir=None) -> Path:
    if results_dir is None:
        import SLiCAP.SLiCAPconfigure as ini
        results_dir = ini.results_path
    return Path(results_dir) / MANIFEST_NAME


def manifest_section(manifest: dict, source_name: str) -> dict:
    """The section of the instruction file *source_name* (its file name,
    the key ``write_manifest`` stores it under), or an empty section.
    A variable name is a name in ONE file's namespace: the dialogs that
    compose an instruction for a file read that file's section and no
    other (a scan over every section took the TR1 of an older file
    for the TR1 of the file being edited, Anton, 2026-11-19)."""
    section = (manifest.get("sections") or {}).get(source_name or "")
    return section if isinstance(section, dict) else {}


def read_manifest(results_dir=None) -> dict:
    """The manifest, or an empty skeleton when none exists / unreadable."""
    path = manifest_path(results_dir)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("sections"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "sections": {}}


def _section(namespace: dict, source_path: Path) -> dict:
    """The manifest section of one executed file."""
    return {
        "hash": _source_hash(source_path),
        "timestamp": time.time(),
        "variables": variables_of(namespace),
    }


def _store_sections(sections: dict, results_dir=None) -> Path:
    """Merge *sections* into the project manifest in one write. *sections*
    maps a section name to its section, or to None to remove it."""
    path = manifest_path(results_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = read_manifest(results_dir)
    for name, section in sections.items():
        if section is None:
            data["sections"].pop(name, None)
        else:
            data["sections"][name] = section
    # atomic: two runs must not corrupt the manifest
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
        # Windows refuses to replace a file another process has open; the
        # GUI's Design data panel may be reading it at this very moment
        # (a user saw WinError 5 on the first run, 2026-09-25): retry.
        for attempt in range(20):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.05)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def section_name(source_file, project_root=None) -> str:
    """The manifest key of a Python file: its path relative to the project
    folder (the current working directory by default), with "/" on every
    system. A file in the project folder itself is keyed by its name."""
    root = Path(project_root or os.getcwd()).resolve()
    return Path(os.path.relpath(Path(source_file).resolve(), root)).as_posix()


def _finish_runs() -> None:
    """The manifest records results: runs that a worker is still making are
    waited for first."""
    parallel = sys.modules.get("SLiCAP.SLiCAPparallel")
    if parallel is not None:
        parallel.finish_all()


def write_manifest(namespace: dict, source_name: str,
                   results_dir=None, source_dir=None) -> Path:
    """Merge one file's section into the project manifest.

    *results_dir* and *source_dir* default to the project's results path
    and the current working directory (the project folder).
    """
    _finish_runs()
    source = Path(source_dir or os.getcwd()) / source_name
    return _store_sections({source_name: _section(namespace, source)},
                           results_dir)


def _project_modules(project_root: Path) -> list:
    """``[(source file, module), ...]`` of the imported modules whose file
    is in the project folder or a subfolder of it. ``sys.modules`` keeps
    them in the order in which their imports finished. A module whose
    import failed is not in it."""
    found = []
    for name, module in list(sys.modules.items()):
        if name in ("__main__", "__mp_main__"):
            continue
        file_name = str(getattr(module, "__file__", None) or "")
        # A module imported from a file has an absolute file name. PySide6
        # keeps internal modules in memory under a relative one
        # ("shibokensupport/feature.py"), which resolve() would place in
        # the project folder.
        if not file_name.endswith(".py") or not os.path.isabs(file_name):
            continue
        source = Path(file_name).resolve()
        if not source.is_file():
            continue
        try:
            inside = source.relative_to(project_root)
        except ValueError:
            continue
        # a virtual environment inside the project folder is not design data
        if "site-packages" in inside.parts or "dist-packages" in inside.parts:
            continue
        found.append((source, module))
    return found


def write_run_manifest(run_stem: str, results_dir=None,
                       project_root=None) -> Path:
    """Record a run in the project manifest: one section for the file that
    was run and one for every project file it imported, directly or
    indirectly. The generated ``main.py`` calls this, also when the run
    stopped with an error: the files whose import finished are recorded.

    An imported file without design data gets no section. The file that
    was run is the last to finish, so it is the newest section: where two
    files use one name, its value is the one the dialogs offer.
    """
    _finish_runs()
    root = Path(project_root or os.getcwd()).resolve()
    run_name = run_stem + ".py"
    sections = {}
    now = time.time()
    for order, (source, module) in enumerate(_project_modules(root)):
        name = section_name(source, root)
        section = _section(vars(module), source)
        # one step apart: the order of the run decides which is newest
        section["timestamp"] = now + order * 1e-6
        if section["variables"] or name == run_name:
            sections[name] = section
        else:
            sections[name] = None
    return _store_sections(sections, results_dir)


def section_is_stale(section: dict, source_path: Path) -> bool:
    """True when the instruction file changed since the recorded run."""
    return _source_hash(Path(source_path)) != section.get("hash", "")
