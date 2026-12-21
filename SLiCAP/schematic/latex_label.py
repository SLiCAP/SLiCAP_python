"""
LaTeX expression rendering for schematic labels.

Values wrapped in { } are treated as sympy-parseable expressions:

  1. Strip outer braces:  {1/(2*pi*R*C)}  →  1/(2*pi*R*C)
  2. SLiCAP._checkExpression(str)  →  sympy object
  3. SLiCAP.exprLatex(sympy_obj)   →  LaTeX string
  4. Wrap in a minimal standalone LaTeX document and run pdflatex → DVI
     (``-output-format=dvi``)
  5. dvisvgm  DVI → SVG   (DVI input needs no Ghostscript; ``--pdf`` would)

SVG bytes are cached as <cache>/<sha256>.svg so each expression is rendered only
once.  The cache directory is per-schematic (the ``<name>.cache`` sidecar,
carried by the scene and passed explicitly as ``cache_dir``); non-schematic
callers use the session temp.  Returns None on any failure; callers fall back
to plain text.

A bulk build (opening a schematic) renders its cache misses together: one
pdflatex and one dvisvgm run per kind of document, instead of one pair per
expression.  See :func:`render_batch`.
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import subprocess
import tempfile
import threading
import contextlib
import re
from pathlib import Path

from .child_process import NO_WINDOW     # no console window (pythonw.exe)

# ── cache directories ─────────────────────────────────────────────────────────
# The render cache is PER-SCHEMATIC (the ``<name>.cache`` sidecar): every
# render function takes an explicit ``cache_dir``.  Callers not bound to a
# schematic (dialog previews, the design-data viewer, calibration) omit it and
# use one process-wide session temp, auto-created on first use.  There is no
# repointable global cache pointer.

_session_cache: Path | None = None


def session_cache_dir() -> Path:
    """The session-temp cache for renders not owned by any schematic."""
    global _session_cache
    if _session_cache is None:
        _session_cache = Path(tempfile.mkdtemp(prefix="slicap_latex_"))
    _session_cache.mkdir(parents=True, exist_ok=True)
    return _session_cache


def _resolve_cache(cache_dir) -> Path:
    if cache_dir is None:
        return session_cache_dir()
    p = Path(cache_dir)
    p.mkdir(parents=True, exist_ok=True)
    return p


def cache_dir_of(item):
    """The render-cache dir of an item's schematic (its scene), or None —
    meaning the session temp — when the item is not scene-bound (yet)."""
    scene = item.scene() if hasattr(item, "scene") else None
    return getattr(scene, "cache_dir", None)


# ── cache garbage collection (Anton, 2026-07-12) ─────────────────────────────
# Every cache READ or WRITE records the filename per cache dir.  On schematic
# save the panel sweeps the sidecar: files not used this session are deleted.
# Everything currently displayed IS used (labels re-render — with cache hits —
# on load), so nothing live is ever removed; entries orphaned by edits are
# used no more after the edit and age out on the next session's first save at
# the latest.

_touched: dict[str, set] = {}


def _touch(cache: Path, filename: str) -> None:
    _touched.setdefault(str(cache), set()).add(filename)


def sweep_cache(cache_dir) -> int:
    """Delete renders in a schematic's ``.cache`` sidecar that were not used
    this session (called on schematic save).  Returns the number removed."""
    if cache_dir is None:
        return 0
    cache = Path(cache_dir)
    if not cache.is_dir():
        return 0
    used = _touched.get(str(cache), set())
    if not used:
        # This session never rendered/read from this cache (e.g. LaTeX
        # rendering disabled for the schematic) — it knows nothing about
        # which entries are live, so it must not sweep (Anton, 2026-07-12:
        # "the whole cache is cleared!").
        return 0
    removed = 0
    for f in cache.glob("*.svg"):
        if f.name not in used:
            try:
                f.unlink()
                removed += 1
            except OSError:
                pass
    return removed

# ── tool availability ─────────────────────────────────────────────────────────

# Tool paths come from SLiCAP.ini (the [commands] section, like ngspice), so
# rendering uses an ABSOLUTE path and never depends on the GUI's launch-time
# PATH — the source of the "checkbox is greyed out" confusion. A PATH lookup is
# the fallback when the config has no entry. Resolved lazily and CWD-safely via
# _ensure_slicap (which reads the config in the session cache dir, not the
# project folder), then cached once complete.
#
# Whether LaTeX rendering is *wanted* is a per-schematic preference
# (Style.LATEX_RENDERING_ENABLED); schematic-bound callers check both,
# non-schematic callers (e.g. the design-data viewer) only LATEX_INSTALLED.
_latex_tools_cache: "tuple[str, str] | None" = None


def _latex_tools() -> "tuple[str, str]":
    """(pdflatex, dvisvgm) executable paths — SLiCAP.ini first, PATH fallback."""
    global _latex_tools_cache
    if _latex_tools_cache is not None:
        return _latex_tools_cache
    pdftex = dvisvgm = ""
    if _ensure_slicap():
        try:
            import SLiCAP.SLiCAPconfigure as _ini
            pdftex  = (getattr(_ini, "pdflatex", "") or "").strip()
            dvisvgm = (getattr(_ini, "dvisvgm",  "") or "").strip()
        except Exception:
            pass
    pdftex  = pdftex  or (shutil.which("pdflatex") or "")
    dvisvgm = dvisvgm or (shutil.which("dvisvgm")  or "")
    tools = (pdftex, dvisvgm)
    if pdftex and dvisvgm:          # cache only a complete resolution, so a
        _latex_tools_cache = tools  # later config edit / install can still take
    return tools                    # effect on the next check


def _latex_installed() -> bool:
    pdftex, dvisvgm = _latex_tools()
    return bool(pdftex) and bool(dvisvgm)


def __getattr__(name):
    # PEP 562: LATEX_INSTALLED resolves lazily against the config at each read
    # (all callers import it inside functions, so this evaluates at runtime).
    if name == "LATEX_INSTALLED":
        return _latex_installed()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

# ── LaTeX documents ───────────────────────────────────────────────────────────
# Every render is one page of the standalone class: the class OPTIONS, a
# PREAMBLE and a BODY.  _document() joins them the way the renders always
# have, so a single render compiles the same document as before the batch
# render existed.

_LABEL_OPTIONS  = "preview,varwidth=true,border=2pt"
_LABEL_PREAMBLE = "\\usepackage{amsmath}\n\\usepackage{graphicx}\n"


def _document(options: str, preamble: str, body: str) -> str:
    return ("\\documentclass[" + options + "]{standalone}\n" + preamble
            + "\\begin{document}\n" + body + "\n\\end{document}\n")

# ── lazy SLiCAP import ────────────────────────────────────────────────────────
# Imported on first use so that startup is unaffected.
# CWD is changed to the session cache dir during the import so that SLiCAP.ini
# is created there rather than in the schematic project folder.

_slicap_ready: bool | None = None   # None = not yet attempted
_slicap_check = None
_slicap_latex = None                # exprLatex + sub2rm (IEEE, single values)
_slicap_latex_eng = None            # exprLatex alone (tables: sub2rm runs
                                    # once over the finished snippet instead)


def _ensure_slicap() -> bool:
    global _slicap_ready, _slicap_check, _slicap_latex, _slicap_latex_eng
    if _slicap_ready is not None:
        return _slicap_ready
    orig = os.getcwd()
    try:
        os.chdir(session_cache_dir())
        with contextlib.redirect_stdout(io.StringIO()):
            from SLiCAP.SLiCAPmath import _checkExpression
            from SLiCAP.SLiCAPlatex import exprLatex
            from SLiCAP.SLiCAPlatex import sub2rm
        _slicap_check = _checkExpression
        # IEEE typesetting: subscripts that are plain alphanumeric labels are set
        # upright (\mathrm) rather than italic.  Applied here, at the single
        # SLiCAP→LaTeX boundary, so every generated equation/symbol — component
        # value labels and the parameter & model tables alike — is formatted
        # consistently.  (Free-form user LaTeX fragments do not pass through here
        # and keep whatever formatting the user wrote.)
        def _latex_ieee(sympy_obj):
            s = exprLatex(sympy_obj)
            return sub2rm(s) if s else s
        _slicap_latex = _latex_ieee
        _slicap_latex_eng = exprLatex    # tables: sub2rm afterwards, once
        _slicap_ready = True
    except Exception:
        _slicap_ready = False
    finally:
        os.chdir(orig)
    return _slicap_ready


# ── public API ────────────────────────────────────────────────────────────────

def is_expression(value_str: str) -> bool:
    """True when the value string is a {…} expression."""
    s = value_str.strip()
    return s.startswith("{") and s.endswith("}")


def _is_placeholder(expr_str: str) -> bool:
    """True for the bare "?" reminder used for unset values/models.

    It is shown literally as a prompt to the user and must never be handed to
    SLiCAP's expression parser, which would raise a Sympify error on it."""
    return expr_str.strip() == "?"


def render_stimuli_label(prefix: str, pairs: list, cache_dir=None,
                         report=True) -> bytes | None:
    """Render a stimuli canvas label as SVG.

    Shows: prefix on the first line, then each name=value pair on its own
    indented line.  Names are in {\\footnotesize \\textsf{}}; values are
    LaTeX rendered.

    prefix -- waveform label incl. colon, e.g. 'pulse:'
    pairs  -- list of (param_name, value_str) tuples; value_str is a bare
              number or a {…} expression
    report -- False: an expression that does not parse is not reported
              (see :func:`_expression_parse`)
    """
    if not _latex_installed():
        return None
    safe_pfx = prefix.replace('_', r'\_')
    rows = [rf"\text{{{safe_pfx}}}"]
    for name, value in pairs:
        safe_name = name.replace('_', r'\_').replace('^', r'\^{}')
        val = value.strip()
        if not (val.startswith("{") and val.endswith("}")):
            val = "{" + val + "}"
        val_tex = expression_to_latex(val, report)
        if not val_tex:
            return None          # does not parse -> not rendered (plain text)
        rows.append(rf"\quad {{\footnotesize \textsf{{{safe_name}}}}} = {val_tex}")
    latex = r"\begin{array}{l}" + r" \\".join(rows) + r"\end{array}"
    return _render_latex_str(latex, cache_dir)


def render_name_eq_value(name: str, value_str: str, cache_dir=None,
                         report=True) -> bytes | None:
    """
    Render '\text{name} = value' as SVG for component labels (show_name=True).

    Uses _latex_to_svg directly (not _render_cached) so the combined LaTeX
    string is never passed through the SymPy parser. *report* as in
    :func:`_expression_parse`.
    """
    if not _latex_installed():
        return None
    safe = name.replace('_', r'\_').replace('^', r'\^{}')
    val = value_str.strip()
    if not (val.startswith("{") and val.endswith("}")):
        val = "{" + val + "}"
    val_tex = expression_to_latex(val, report)
    if not val_tex:
        return None              # does not parse -> not rendered (plain text)
    return _render_latex_str(rf"{{\footnotesize \textsf{{{safe}}}}} = {val_tex}", cache_dir)


def refdes_to_latex(name: str, bold: bool = False) -> str:
    """LaTeX string for a refdes: the symbol name (see :func:`symbol_to_latex`)
    set UPRIGHT (``\\mathrm`` — reference designators are roman, never italic),
    optionally bold (``\\mathbf``).  Upright applies whether or not boldface is
    on.  Shared by ``render_refdes`` (component labels) and the analysis block
    (source / lgref names), so all refdesses render identically."""
    tex = symbol_to_latex(name)
    if not tex:
        return tex
    if bold:
        tex = r"\mathbf{" + tex + "}"
    return r"\mathrm{" + tex + "}"


def render_refdes(refdes: str, bold: bool = False, cache_dir=None,
                  name: str | None = None) -> bytes | None:
    """Render an element identifier as LaTeX for IEEE-style schematics
    (customer request via Anton, 2026-07-11).

    The refdes is rendered as a *symbol name* (sympy ``latex`` + IEEE ``sub2rm``
    upright subscripts: R1 → R_1), NOT number-parsed — so a refdes like ``I1P``
    stays ``I1P`` instead of being misread as I·peta (``I1e15``). *bold* wraps
    the result in ``\\mathrm{\\mathbf{…}}``. With *name* the label reads
    ``name = refdes`` in the style of :func:`render_name_eq_value`, for the
    referenced elements of F, H, HZ and K shown with their name (2026-09-13).
    Returns None when LaTeX is unavailable or the refdes cannot be rendered —
    the caller falls back to text.
    """
    if not _latex_installed():
        return None
    ident = refdes.strip()
    if not ident or _is_placeholder(ident):
        return None
    tex = refdes_to_latex(ident, bold)
    if not tex:
        return None
    if name:
        safe = name.replace('_', r'\_').replace('^', r'\^{}')
        tex = rf"{{\footnotesize \textsf{{{safe}}}}} = {tex}"
    return _render_latex_str(tex, cache_dir)


def display_svg(svg_bytes: bytes, item=None) -> bytes:
    """The bytes an item renders ON SCREEN from a LaTeX render: unchanged in
    the light theme; in the dark theme the LaTeX black is inverted to white,
    the rule config.display_style applies to every style colour. Colour a
    user wrote inside a fragment is left alone. The stored bytes and the
    exports keep the document black (Anton, 2026-09-27)."""
    from .config import dark_theme_active, _invert_lightness
    from PySide6.QtGui import QColor
    if not svg_bytes or not dark_theme_active():
        return svg_bytes
    return recolor_svg(svg_bytes, _invert_lightness(QColor("#000000")).name())


def recolor_svg(svg_bytes: bytes, color: str) -> bytes:
    """Tint a rendered LaTeX SVG (pdf2svg output is black): explicit black
    fills/strokes are replaced, and a fill on the root element recolours
    the paths that inherit. *color* is a #rrggbb string."""
    s = svg_bytes.decode("utf-8", "replace")
    s = s.replace("rgb(0%,0%,0%)", color).replace("#000000", color)
    s = re.sub(r"<svg\b", f'<svg fill="{color}"', s, count=1)
    return s.encode("utf-8")


def render_expression(value_str: str, cache_dir=None, report=True) -> bytes | None:
    """
    Convert a {…} value string to SVG bytes.

    Returns cached bytes if available, renders fresh otherwise.
    Returns None when LaTeX rendering is disabled, the value is not an
    expression, SLiCAP is unavailable, or any step in the pipeline fails.
    *report* as in :func:`_expression_parse`.
    """
    if not _latex_installed():
        return None
    if not is_expression(value_str):
        return None
    expr_str = value_str.strip()[1:-1].strip()
    return _render_cached(expr_str, cache_dir, report)


# Parse results per expression string: LaTeX on success, None on failure.
# Memoised because update_labels() runs on every repaint — without it a bad
# expression is re-parsed (and re-reported) endlessly.
_expr_latex_memo: dict = {}
_expr_reported: set = set()


def expression_sympy(value_str: str):
    """The SYMPY OBJECT for a ``{…}`` value string, or None when it does not parse.

    The typed handover: derived labels and tables pass sympy objects on to
    SLiCAP's LaTeX formatter, which decides maths-vs-text BY TYPE and does its
    own escaping.  A value that does not parse never becomes an object, so it
    can never be typeset as maths - the rule is structural rather than a
    convention at each call site (Anton, 2026-08-16).
    """
    if not is_expression(value_str):
        return None
    expr_str = value_str.strip()[1:-1].strip()
    if _is_placeholder(expr_str):
        return None
    return _expression_parse(expr_str)[0]


def _expression_parse(expr_str: str, report=True):
    """``(sympy object, LaTeX)`` for an expression string; ``(None, None)`` when
    it does not parse.  Memoised and reported once - see :func:`_expression_latex`.

    *report* False: nothing is printed. The caller is an NGspice schematic,
    where the value can be an NGspice expression such as ``I(V1)``: it does
    not parse as a SLiCAP expression and its label is the plain text, which
    is correct (Anton, 2026-12-17). In a SLiCAP schematic an expression that
    does not parse stays an error (Anton, 2026-08-16). Converting NGspice
    vector syntax to LaTeX is a TODO."""
    if expr_str not in _expr_latex_memo:
        if not _ensure_slicap():
            return (None, None)          # transient: do not memoise
        result = (None, None)
        try:
            import sympy as sp
            sympy_obj = _slicap_check(expr_str)
            if isinstance(sympy_obj, sp.Basic):
                latex = _slicap_latex(sympy_obj)
                if latex:
                    result = (sympy_obj, latex)
        except Exception:
            result = (None, None)
        _expr_latex_memo[expr_str] = result
    result = _expr_latex_memo[expr_str]
    # After the memo lookup, so that a silent parse for an NGspice schematic
    # does not hide the error from a SLiCAP schematic.
    if report and result[0] is None and expr_str not in _expr_reported:
        _expr_reported.add(expr_str)
        # ASCII only - this goes to the console/log on every platform.
        print("Error: '{0}' is not a valid SLiCAP expression; it is NOT "
              "rendered (the label shows the plain text).".format(expr_str))
    return result


def _expression_latex(expr_str: str, report=True) -> "str | None":
    """The ONE SLiCAP expression -> LaTeX boundary.  None when it does not parse.

    Rendering runs over SLiCAP: ``_checkExpression`` (SLiCAPmath) must yield a
    SYMPY object, which ``exprLatex`` + ``sub2rm`` then typeset.  The result is
    type-checked rather than trusted, because a failed parse does not raise:
    ``_checkExpression`` prints its message and hands the RAW STRING back, and
    an input like ``I(x)`` raises TypeError instead (``I`` is SymPy's imaginary
    unit).  Both used to flow on into LaTeX, which typeset ``V_DS*(1+tanh(x))``
    as "V_D S * (1 + tanh(x))" and SUCCEEDED - a silently wrong label.

    A value that does not parse is NEVER rendered; the caller falls back to
    plain text and the reason is reported once (Anton, 2026-08-16).
    """
    return _expression_parse(expr_str, report)[1]


def slicap_table(header: list, rows: list, title=None, title_align="c",
                 upright=None) -> "str | None":
    """A SLiCAP LaTeX table for canvas blocks (parameters, model definitions).

    Built by SLiCAP's OWN formatter (``LaTeXformatter.nestedLists``) rather
    than by concatenating LaTeX here: cells that are sympy objects are set as
    maths, plain strings are set as escaped text, and the escaping is the
    formatter's business.  ``color=None`` drops the alternating row colour
    (the canvas has no preamble colour definitions), and ``sub2rm`` runs once
    over the finished snippet for IEEE upright subscripts - it only rewrites
    ``_{alphanumeric}``, is idempotent, and leaves escaped underscores in text
    cells alone (Anton, 2026-08-16: "sub2rm can run afterwards on any LaTeX
    object").  Values are formatted with SLiCAP's engineering notation so a
    table matches the component labels beside it.

    :param header: column headers; all-empty means no header row.
    :param rows: list of ``[name, value]`` cells; sympy objects -> maths.
    :param title: heading centred ACROSS the columns (so a long title does
                  not widen the first column - Anton, 2026-08-16).
    :param title_align: 'c' (bold, centred) or 'l' (a heading line flush
                        with the first column, not bold).
    :param upright: index of a column whose string cells are identifiers
                    set as ``$\\mathrm{...}$`` (model parameter names).
    :return: LaTeX snippet, or None when SLiCAP is unavailable.
    """
    if not _ensure_slicap():
        return None
    from SLiCAP.SLiCAPlatex import LaTeXformatter, sub2rm
    snippet = LaTeXformatter().nestedLists(header, rows, color=None,
                                           value_fn=_slicap_latex_eng,
                                           title=title,
                                           title_align=title_align,
                                           upright=upright)
    return sub2rm(str(snippet))


def expression_to_latex(value_str: str, report=True) -> "str | None":
    """
    Convert a value string to a LaTeX math string using the SLiCAP pipeline.

    If the value is a {…} expression, it is parsed by SLiCAP's
    _checkExpression and converted to LaTeX via exprLatex — identical to how
    component value labels are typeset.  Any other string is returned as-is
    (treated as raw LaTeX).

    Returns **None** when a {…} expression does not parse: an invalid
    expression must produce an error message, never a wrongly rendered label
    (Anton, 2026-08-16).  Callers skip rendering and fall back to plain text.

    Used by ParameterItem.build_latex so parameter names and values are
    rendered with the same method as component values.
    """
    if not is_expression(value_str):
        return value_str
    expr_str = value_str.strip()[1:-1].strip()
    if _is_placeholder(expr_str):
        return expr_str                  # unset "?" reminder — render literally
    return _expression_latex(expr_str, report)


def symbol_to_latex(name: str) -> str:
    """LaTeX for an identifier rendered as a *symbol name*, never number-parsed.

    Schematic wrapper around ``SLiCAP.SLiCAPlatex.symbolLatex`` (the core lives
    there, next to ``sub2rm``, reusable package-wide): adds the schematic-only
    placeholder guard and availability gate, and falls back to the plain name.
    Used for refdesses and detector names, so a name like ``I1P`` stays ``I1P``
    instead of being misread as I·peta (``I1e15``) by the number formatter.
    """
    name = (name or "").strip()
    if not name or _is_placeholder(name):
        return name
    if not _ensure_slicap():
        return name
    try:
        from SLiCAP.SLiCAPlatex import symbolLatex
        return symbolLatex(name) or name
    except Exception:
        return name


# ── implementation ────────────────────────────────────────────────────────────

# Bump when the SLiCAP→LaTeX formatting changes (e.g. sub2rm IEEE subscripts),
# so SVGs cached under an older formatting are re-rendered rather than reused.
_FORMAT_VERSION = "ieee-sub2rm-2"      # 2: exact glyph boxes (dvisvgm --exact-bbox)


_EXACT_BBOX: "bool | None" = None


def _dvisvgm_args() -> list:
    """dvisvgm's options. ``--exact-bbox`` makes the SVG's box follow the
    glyph outlines instead of the font metrics: the top of the A of
    \\LaTeX, raised above its metric box, was outside the SVG box, so the
    item painted outside its boundingRect and left ghosts when dragged
    (Anton, 2026-10-21). Probed once: older dvisvgm versions lack it."""
    global _EXACT_BBOX
    if _EXACT_BBOX is None:
        try:
            out = subprocess.run([_latex_tools()[1], "--help"], capture_output=True,
                                 text=True, timeout=20, creationflags=NO_WINDOW).stdout
        except Exception:
            out = ""
        _EXACT_BBOX = "--exact-bbox" in out
    return ["--no-fonts"] + (["--exact-bbox"] if _EXACT_BBOX else [])


def _cache_path(expr_str: str, cache: Path) -> Path:
    h = hashlib.sha256((_FORMAT_VERSION + "\x00" + expr_str).encode()).hexdigest()[:24]
    return cache / f"{h}.svg"


def _render_cached(expr_str: str, cache_dir=None, report=True) -> bytes | None:
    cache = _resolve_cache(cache_dir)
    path = _cache_path(expr_str, cache)
    if path.exists():
        _touch(cache, path.name)
        return path.read_bytes()
    return _render_fresh(expr_str, path, report)


def _render_fresh(expr_str: str, path: Path, report=True) -> bytes | None:
    if not _latex_installed() or not _ensure_slicap():
        return None
    if _is_placeholder(expr_str):
        return None                      # unset "?" reminder — not an expression
    latex_str = _expression_latex(expr_str, report)      # the one parse boundary
    if not latex_str:
        return None
    return _latex_to_svg(latex_str, path)


def _render_latex_str(latex_str: str, cache_dir=None) -> bytes | None:
    """Cache and render a pre-built LaTeX math string, bypassing SymPy parsing."""
    if not _latex_installed():
        return None
    cache = _resolve_cache(cache_dir)
    h = hashlib.sha256(("raw:" + _FORMAT_VERSION + "\x00" + latex_str).encode()).hexdigest()[:24]
    path = cache / f"{h}.svg"
    if path.exists():
        _touch(cache, path.name)
        return path.read_bytes()
    return _latex_to_svg(latex_str, path)


def _latex_to_svg(latex_str: str, path: Path) -> bytes | None:
    """Render a LaTeX math string as a label into the cache file *path*."""
    return _render_into(path, _LABEL_OPTIONS, _LABEL_PREAMBLE,
                        f"${latex_str}$")[0]


def _render_into(path: Path, options: str, preamble: str, body: str,
                 shared: bool = True) -> "tuple[bytes | None, str]":
    """Render one document into the cache file *path*: ``(svg, error)``.

    Inside a render batch for the cache of *path* (:func:`render_batch`)
    the document is queued instead, and ``(None, "")`` returned. Inside
    :func:`deferred_renders` for that cache it is left to the worker
    thread (:class:`BackgroundRenders`), also with ``(None, "")``. A
    document that must not share a pdflatex run (*shared* False, see
    :func:`render_latex_raw`) is rendered at once in both cases."""
    batch = _batches.get(path.parent)
    if batch is not None and shared:
        batch.queue(options, preamble, body, path)
        return None, ""
    deferred = _deferred.get(path.parent)
    if deferred and shared:
        if background.queue(options, preamble, body, path):
            deferred[-1].paths.append(path)
        return None, ""
    svg, err = _compile(options, preamble, body, path.parent)
    if svg is not None:
        _store(path, svg)
    return svg, err


def _store(path: Path, svg: bytes) -> None:
    """Write a render into the cache: under a temporary name first, then
    renamed, so that a reader never sees half a file. The worker thread of
    the background renders writes while the editor reads."""
    part = path.with_name("%s.%d.part" % (path.name, threading.get_ident()))
    part.write_bytes(svg)
    os.replace(part, path)
    _touch(path.parent, path.name)


def _compile(options: str, preamble: str, body: str,
             workdir: Path) -> "tuple[bytes | None, str]":
    """Compile one document to SVG via pdflatex (DVI) + dvisvgm:
    ``(svg, "")``, or ``(None, reason)``.

    pdflatex is run with ``-output-format=dvi`` so dvisvgm reads a DVI, not a
    PDF.  DVI needs NO Ghostscript (``dvisvgm --pdf`` on a PDF would), so a
    plain TeX distribution is the only prerequisite -- no extra packages."""
    with tempfile.TemporaryDirectory(dir=workdir) as tmp:
        tmpdir = Path(tmp)
        (tmpdir / "expr.tex").write_text(_document(options, preamble, body),
                                         encoding="utf-8")
        subprocess.run(
            [_latex_tools()[0], "-interaction=batchmode",
             "-output-format=dvi", "expr.tex"],
            cwd=tmpdir, capture_output=True, creationflags=NO_WINDOW,
        )
        if not (tmpdir / "expr.dvi").exists():
            errs = _tex_errors(tmpdir / "expr.log")
            return None, ("\n".join(errs[:5]) if errs else
                          "pdflatex failed" if (tmpdir / "expr.log").exists()
                          else "pdflatex failed (no output)")
        subprocess.run(
            [_latex_tools()[1], *_dvisvgm_args(), "expr.dvi", "-o", "expr.svg"],
            cwd=tmpdir, capture_output=True, creationflags=NO_WINDOW,
        )
        svg = tmpdir / "expr.svg"
        if not svg.exists():
            return None, "dvisvgm failed"
        return svg.read_bytes(), ""


def _tex_errors(log: Path) -> list:
    """The error lines ("! ...") of a pdflatex log, [] without a log."""
    if not log.exists():
        return []
    return [l for l in log.read_text(encoding="utf-8", errors="replace").splitlines()
            if l.startswith("!")]


# ── batch render (Anton, 2026-10-21) ──────────────────────────────────────────
# Opening a schematic with a cold cache cost one pdflatex and one dvisvgm run
# per label, about 0.4 s each: seconds per schematic, with the window frozen.
# A batch renders every miss of a bulk build (SchematicScene.from_data) in ONE
# pdflatex and ONE dvisvgm run per document head (class options + preamble):
# the standalone class in multi-page mode puts every body on its own page,
# wrapped exactly as it wraps the body of a single document, and dvisvgm
# writes one SVG per page.  The pages draw exactly what single renders draw.
# Only internal ids differ (the font numbers in the glyph ids, the page
# number), and the export prefixes those anyway.  The cache keys and the
# single render of a label edited afterwards are unchanged.
#
# Only code that changes no LaTeX state may share a run.  A user's fragment
# renders in a document of its own: a numbered equation on a shared page
# would continue the numbering of the page before it.  A batch with a LaTeX
# error in its pages, or without one page per body, writes nothing.  The
# caller's second build then renders those documents one by one, as before.
#
# Batching fragments with the counters reset on every page was considered
# and REJECTED: a fragment can also define a macro or change a catcode for
# the pages after it.  Failing a batch on ANY error was tried and REVERTED
# (2026-10-21): the SLiCAP report preamble, the default of a parameter
# table, always reports one, so every such table cost an extra run.  One
# preamble for labels and tables was considered and REJECTED: it changes
# the documents, and a table's preamble is part of its cache key.

_PAGE_ENV   = "slicappage"
_PAGES_MARK = "SLiCAP render batch: pages"

_batches: "dict[Path, _Batch]" = {}


class _Batch:
    """The cache misses queued by one render batch, per document head."""

    def __init__(self):
        self._jobs: dict = {}           # (options, preamble) -> {path: body}
        self.done = True                # False: the wait was given up (run)

    def queue(self, options: str, preamble: str, body: str, path: Path) -> None:
        self._jobs.setdefault((options, preamble), {})[path] = body

    @property
    def queued(self) -> int:
        """The number of documents queued: renders that returned None."""
        return sum(len(pages) for pages in self._jobs.values())

    def render(self) -> None:
        """Render the queue, one run per document head, into the cache."""
        for (options, preamble), pages in self._jobs.items():
            paths = list(pages)
            svgs = _compile_pages(options, preamble, [pages[p] for p in paths],
                                  paths[0].parent)
            for path, svg in zip(paths, svgs):
                if svg is not None:
                    _store(path, svg)


def _compile_pages(options: str, preamble: str, bodies: list,
                   workdir: Path) -> list:
    """Compile *bodies* as the pages of ONE document: the SVG of every body,
    in order, or None for a body whose page did not come out.  All None
    when pdflatex reports an error in the pages, or wrote another number
    of pages than there are bodies: page n would then not be body n.

    An error of the PREAMBLE is no reason: it occurs in every document
    with that preamble, single or batch (the SLiCAP report preamble loads
    a data file by a path relative to the report, which a render does not
    find).  The log tells them apart by a mark written before the pages."""
    pages = "".join("\\begin{%s}\\ignorespaces\n%s\n\\ifhmode\\unskip\\fi"
                    "\\end{%s}\n" % (_PAGE_ENV, body, _PAGE_ENV)
                    for body in bodies)
    doc = _document(options + ",multi=" + _PAGE_ENV,
                    preamble + "\\newenvironment{%s}{}{}\n" % _PAGE_ENV,
                    "\\typeout{%s}\n" % _PAGES_MARK + pages)
    with tempfile.TemporaryDirectory(dir=workdir) as tmp:
        tmpdir = Path(tmp)
        (tmpdir / "batch.tex").write_text(doc, encoding="utf-8")
        subprocess.run(
            [_latex_tools()[0], "-interaction=batchmode",
             "-output-format=dvi", "batch.tex"],
            cwd=tmpdir, capture_output=True, creationflags=NO_WINDOW,
        )
        log = tmpdir / "batch.log"
        text = (log.read_text(encoding="utf-8", errors="replace")
                if log.exists() else "")
        lines = text.splitlines()
        written = re.search(r"Output written on batch\.dvi \((\d+) pages?", text)
        if (_PAGES_MARK not in lines
                or any(l.startswith("!") for l in lines[lines.index(_PAGES_MARK):])
                or written is None or int(written.group(1)) != len(bodies)):
            return [None] * len(bodies)
        subprocess.run(
            [_latex_tools()[1], *_dvisvgm_args(), "--page=1-", "batch.dvi",
             "-o", "page-%p.svg"],
            cwd=tmpdir, capture_output=True, creationflags=NO_WINDOW,
        )
        # %p is zero-padded to the width of the page count: read the number.
        svgs = {int(f.stem.split("-")[1]): f.read_bytes()
                for f in tmpdir.glob("page-*.svg")}
        return [svgs.get(n) for n in range(1, len(bodies) + 1)]


@contextlib.contextmanager
def render_batch(cache_dir=None, run=None):
    """Render the cache misses for *cache_dir* in a batch.

    Inside the context a render into that cache that misses is queued and
    returns None: the item shows its plain text.  Leaving the context
    renders the queue and fills the cache.  The caller then builds once
    more, from the cache.  ``batch.queued`` tells whether that is needed::

        with render_batch(scene.cache_dir) as batch:
            build()
        if batch.queued and batch.done:
            build()

    *run* runs the render of the queue as ``run(render, count)`` and
    returns False when the caller gave up waiting: the editor renders on
    a worker thread and keeps its window responsive meanwhile
    (``latex_background.wait_for``).  ``batch.done`` is then False, the
    cache fills later, and the items keep their plain text.  Without
    *run* the queue renders here, as it always did.

    Renders into other caches are not affected.  Not re-entrant per cache.
    The cache directory is not created here: a schematic that renders
    nothing (LaTeX off, NGspice) gets no sidecar.
    """
    cache = session_cache_dir() if cache_dir is None else Path(cache_dir)
    if cache in _batches:
        raise RuntimeError("a render batch is already open for %s" % cache)
    batch = _batches[cache] = _Batch()
    try:
        yield batch
    finally:
        del _batches[cache]
    if not batch.queued:
        return
    if run is None:
        batch.render()
    else:
        batch.done = run(batch.render, batch.queued)


# ── background renders (Anton, 2026-11-20) ────────────────────────────────────
# A placement, a value edit or a paste rendered its labels on the editor's
# thread: pdflatex and dvisvgm, 0.45 s per label on Linux, more with MiKTeX,
# and without end while MiKTeX waits for an answer to its package prompt
# ("With MikTeX it can be really slow so users think it locks up").  Inside
# deferred_renders() a miss is queued and the label shows its plain text.  A
# worker thread renders everything queued at that moment in one run per
# document head (_compile_pages, the batch render's pages), a page that does
# not come out alone (_compile), and writes the cache (_store).  The editor
# hears of every finished round through BackgroundRenders.notify and builds
# the waiting labels again, from the cache (SchematicScene.await_labels).
#
# Only the editor defers, and only the labels of components: a parameter
# table, a model definition or a fragment comes from a dialog with a
# preview, and a script or the command line (make_schematic) renders as it
# always did.  A path that failed once is not queued again: the label keeps
# its plain text, and the next edit of the value makes another path.  The
# worker never runs SymPy and never calls _ensure_slicap (it changes the
# working directory of the process): the LaTeX of every page is made on the
# editor's thread before it is queued.

class _Deferred:
    """The renders one deferred_renders() context left to the worker."""

    def __init__(self, cache: Path):
        self.cache = cache
        self.paths: list = []


_deferred: "dict[Path, list]" = {}      # cache -> stack of open contexts


@contextlib.contextmanager
def deferred_renders(cache_dir=None):
    """Leave the cache misses of a live edit to a worker thread.

    Inside the context a render into *cache_dir* that misses is queued and
    returns None: the item shows its plain text.  The context yields a
    :class:`_Deferred` whose ``paths`` lists the renders it queued.
    Leaving the outermost context for the cache starts the worker
    (:class:`BackgroundRenders`).  A render batch for the cache
    (:func:`render_batch`) comes first: inside it nothing is deferred.
    """
    cache = session_cache_dir() if cache_dir is None else Path(cache_dir)
    deferred = _Deferred(cache)
    stack = _deferred.setdefault(cache, [])
    stack.append(deferred)
    try:
        yield deferred
    finally:
        stack.pop()
        if not stack:
            del _deferred[cache]
            background.start(cache)


class BackgroundRenders:
    """The renders that live edits leave to worker threads, one thread per
    cache at a time.  All methods may be called from any thread.

    ``notify(cache, finished)`` is set by the editor
    (``latex_background.relay``).  It is called from the thread that
    changed the state: ``finished`` True after a round of renders,
    False when a worker starts.
    """

    def __init__(self):
        self._cond = threading.Condition()
        self._jobs: dict = {}       # cache -> {(options, preamble): {path: body}}
        self._inflight: dict = {}   # cache -> paths being rendered now
        self._failed: set = set()   # paths that did not render
        self._stopped = False
        self.notify = None

    def queue(self, options: str, preamble: str, body: str, path: Path) -> bool:
        """Queue the render of *path*.  False when it failed before: the
        label keeps its plain text and nothing is queued."""
        with self._cond:
            if path in self._failed:
                return False
            cache = path.parent
            if path not in self._inflight.get(cache, ()):
                self._jobs.setdefault(cache, {}).setdefault(
                    (options, preamble), {})[path] = body
            return True

    def start(self, cache: Path) -> None:
        """Render the queue of *cache* on a worker thread, unless one runs
        for it already: that one takes the new renders in its next round."""
        with self._cond:
            if cache in self._inflight or not self._jobs.get(cache):
                return
            self._inflight[cache] = set()
        threading.Thread(target=self._drain, args=(cache,), daemon=True,
                         name="SLiCAP LaTeX render").start()
        self._report(cache, False)

    def pending(self, cache: "Path | None" = None) -> int:
        """The renders queued or in progress, for *cache* or for all."""
        with self._cond:
            caches = ([cache] if cache is not None
                      else set(self._jobs) | set(self._inflight))
            return sum(sum(len(pages) for pages in self._jobs.get(c, {}).values())
                       + len(self._inflight.get(c, ())) for c in caches)

    def wait_idle(self, cache: Path) -> None:
        """Block until *cache* has nothing queued or in progress.  Not on
        the editor's thread: latex_background.wait_for runs it."""
        with self._cond:
            while self._jobs.get(cache) or cache in self._inflight:
                self._cond.wait()

    def stop(self) -> None:
        """No notifications any more: the application quits."""
        with self._cond:
            self._stopped = True

    def _drain(self, cache: Path) -> None:
        while True:
            with self._cond:
                heads = self._jobs.pop(cache, None)
                if not heads:
                    del self._inflight[cache]
                    self._cond.notify_all()
                    return
                paths = {p for pages in heads.values() for p in pages}
                self._inflight[cache] = paths
            try:
                failed = _render_heads(heads)
            except Exception:        # whatever went wrong, the paths of this
                failed = paths       # round are settled: they stay plain text
            with self._cond:
                self._failed |= failed
                self._inflight[cache] = set()
            self._report(cache, True)

    def _report(self, cache: Path, finished: bool) -> None:
        notify = self.notify
        if notify is not None and not self._stopped:
            notify(cache, finished)


def _render_heads(heads: dict) -> set:
    """Render queued documents into their cache, one pdflatex run per
    document head; a page that does not come out is tried alone.  Returns
    the paths that did not render."""
    failed = set()
    for (options, preamble), pages in heads.items():
        paths = list(pages)
        workdir = paths[0].parent
        try:
            svgs = (_compile_pages(options, preamble, [pages[p] for p in paths],
                                   workdir)
                    if len(paths) > 1 else [None])
        except OSError:                          # the cache folder is gone
            svgs = [None] * len(paths)
        for path, svg in zip(paths, svgs):
            try:
                if svg is None:
                    svg, _err = _compile(options, preamble, pages[path], workdir)
                if svg is None:
                    failed.add(path)
                else:
                    _store(path, svg)
            except OSError:
                failed.add(path)
    return failed


background = BackgroundRenders()


# ── standalone fragment rendering ─────────────────────────────────────────────

SLICAP_PREAMBLE = "preambuleSLiCAP.tex"


def default_preamble_file() -> str:
    """Path of the SLiCAP preamble of the CURRENT project, or "" if absent.

    The project's copy in its tex folder (``ini.tex_path``) comes first.
    SLiCAP puts it there and the user may edit it.  The copy in the
    installation (``latexfiles`` of SLiCAP.ini) is the fallback.

    A schematic file never stores this path: an empty preamble path in a
    schematic means "the SLiCAP preamble", so a schematic can be copied to
    another user or project (Anton, 2026-12-18).  Storing the absolute path
    of the default preamble in the schematic was REJECTED: the path does
    not exist on another machine and the render fell back silently to
    amsmath only.
    """
    try:
        import SLiCAP.SLiCAPconfigure as _ini
        for folder in (_ini.tex_path, _ini.latex_files):
            candidate = Path(folder) / SLICAP_PREAMBLE
            if candidate.is_file():
                return str(candidate)
    except Exception:
        pass
    return ""


def render_latex_raw(latex_code: str,
                     preamble_path: str = "",
                     max_width: str = "",
                     cache_dir=None,
                     generated: bool = False) -> tuple[bytes | None, str]:
    """
    Compile arbitrary LaTeX code to SVG via pdflatex + dvisvgm.

    latex_code is inserted verbatim inside a standalone document.
    If preamble_path is empty, the SLiCAP preamble of the current user is
    used (:func:`default_preamble_file`).  If preamble_path is a readable
    file its content is included before \\begin{document}.  If no preamble
    can be found, amsmath + amssymb are loaded.

    *generated* marks code that SLiCAP built (a table of
    :func:`slicap_table`): it changes no counter or definition, so in a
    render batch it may share a pdflatex run with other renders.  Code a
    user wrote always renders in a document of its own (see
    :func:`render_batch`).

    Returns (svg_bytes, error_text).  On success error_text is "".
    Results are cached in ``cache_dir`` (session temp when omitted),
    keyed on content hash.  In a render batch a generated miss returns
    (None, "").
    """
    if not _latex_installed():
        return None, "pdflatex or dvisvgm not found"
    if not preamble_path:
        preamble_path = default_preamble_file()
    if preamble_path:
        p = Path(preamble_path)
        preamble = (p.read_text(encoding="utf-8", errors="replace")
                    if p.is_file() else
                    f"% preamble not found: {preamble_path}\n"
                    r"\usepackage{amsmath}" + "\n" + r"\usepackage{amssymb}" + "\n")
    else:
        preamble = r"\usepackage{amsmath}" + "\n" + r"\usepackage{amssymb}" + "\n"

    cache_key = hashlib.sha256(
        (_FORMAT_VERSION + "\x00" + preamble + "\x00" + latex_code + "\x00" + max_width).encode()
    ).hexdigest()[:24]
    cache = _resolve_cache(cache_dir)
    cached = cache / f"frag_{cache_key}.svg"
    if cached.exists():
        _touch(cache, cached.name)
        return cached.read_bytes(), ""

    # varwidth default (≈345pt) wraps text nicely for user fragments, but
    # CLIPS wide single boxes — a 7-column MNA matrix lost its right
    # bracket (Anton, 2026-07-12). Callers rendering natural-width content
    # (viewer math, snippet tables) pass a huge max_width so the page
    # grows to fit instead.
    varwidth = f"varwidth={max_width}" if max_width else "varwidth=true"
    return _render_into(cached, f"preview,{varwidth},border=2pt",
                        preamble + "\n", latex_code, shared=generated)
