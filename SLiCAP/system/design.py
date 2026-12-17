"""The design of filters, shared by every library (SystemExtensionSpecs.md
2.13): ``createIIR()`` and ``createFIR()`` make a ``FilterResult`` from a
Laplace transfer. ``load_designs()`` runs the design files of a project,
``makeFilter()`` evaluates one design and ``check_design()`` tests a
design against the pins of a block.

The design ends at the poles and zeros of the sections and the gain
(``FilterResult.sections()``). It does not know a sample period, a
discretisation method or a number format. A library makes the blocks
from it (``libs.float.realise()``). The only name of a library in this
module is the argument ``numtype`` of ``makeFilter()``, resolved in the
registry when the function is called.
"""

import numpy as np
import sympy as sp

import SLiCAP.SLiCAPconfigure as ini
from pathlib import Path

__all__ = ["FilterResult", "SectionDesign", "createIIR", "createFIR",
           "load_designs", "makeFilter", "check_design", "filter_pins"]


def filter_pins(design):
    """The parameter pins of a filter block: the parameters of the
    transfer of its filter *design* and, for a stationary filter whose
    sample period is a parameter, that parameter (Anton, 2026-11-20: "make
    it a parameter, then we can set it from a parent block"). A property
    of the BLOCK: ``FilterResult.pins`` was REMOVED 2026-11-25 (Anton: the
    filter has a transfer; pins belong to the block)."""
    return list(design.params) + ([design.ts_param] if design.ts_param else [])


# ---------------------------------------------------------------------------
# Filter design: createIIR() and createFIR()
# ---------------------------------------------------------------------------

_WINDOWS = {"rect": None, "hann": np.hanning, "hamming": np.hamming,
            "blackman": np.blackman, "bartlett": np.bartlett}


def _window(name, length):
    """One-sided window of *length* taps: the right half of the symmetric
    numpy window of 2*length-1 points, so w[0] = 1 and the taps taper to
    the end. A causal impulse response starts with its largest values,
    which a symmetric window would attenuate."""
    try:
        fn = _WINDOWS[name]
    except KeyError:
        raise ValueError("unknown window %r; one of %s"
                         % (name, ", ".join(sorted(_WINDOWS)))) from None
    if fn is None:
        return np.ones(length)
    return fn(2 * length - 1)[length - 1:]


def _expr_of(source, attr, what):
    """The sympy expression of *source*: the attribute *attr* of a SLiCAP
    result object, or the expression itself (sympy or str)."""
    if hasattr(source, attr):
        expr = getattr(source, attr)
        if isinstance(expr, (list, tuple)):
            raise ValueError("%s: the result is stepped; design one filter "
                             "per step" % what)
        if not isinstance(expr, sp.Basic):
            raise ValueError("%s: the result has no %s" % (what, attr))
        return expr
    if isinstance(source, str):
        # SLiCAP's parser: Q, beta, ... are parameters of the filter.
        # sp.sympify was REPLACED (2026-11-22): it read Q as sympy's
        # assumptions object, so a transfer with Q raised TypeError.
        # Scale factors are read as everywhere in SLiCAP, numbers stay
        # floats (Anton, 2026-11-23). Full SLiCAP notation, with numbers as
        # exact fractions, was considered and REJECTED (2026-11-23): texts
        # that work today would change from floats to exact numbers.
        from SLiCAP.SLiCAPlex import _sympify, _replaceScaleFactors
        return _sympify(_replaceScaleFactors(source))
    if isinstance(source, sp.Basic):
        return source
    raise TypeError("%s: expected a SLiCAP result or an expression, got %r"
                    % (what, type(source).__name__))


class SectionDesign:
    """What the design of a filter ends at, for one set of parameter
    values: the sections of the filter without a sample period, a
    discretisation or a number format. A library turns it into blocks
    (``libs.float.realise()``).

    Attributes: ``dataType`` ("iir" or "fir"), ``values`` (the parameter
    values), and

    - IIR: ``gain`` (overall gain, not folded into a section) and
      ``structure``, per section ``{"poles": [...], "zeros": [...]}``,
      complex, one or two poles per section, ordered by decreasing Q. It
      is also the ``previous`` of the next update of a programmable
      filter.
    - FIR: ``b`` and ``a``, the coefficients of the Laplace transfer,
      decreasing powers of s, and ``window``, the window weights of the
      taps.
    """

    def __init__(self, dataType, values, gain=1.0, structure=None,
                 b=None, a=None, window=None):
        self.dataType = dataType
        self.values = dict(values)
        self.gain = float(gain)
        self.structure = structure
        self.b = b
        self.a = a
        self.window = window

    def __repr__(self):
        if self.dataType == "fir":
            return "SectionDesign(fir, %d taps)" % len(self.window)
        return "SectionDesign(iir, %d section%s)" % (
            len(self.structure), "" if len(self.structure) == 1 else "s")


class FilterResult:
    """The filter that ``createIIR()`` or ``createFIR()`` makes, stored in
    the design data like any other result (SystemExtensionDesign.md 6,
    Specs 10.3.1): a transfer with the way it is computed, not its
    coefficients.

    Attributes of the design: ``name``, ``dataType`` ("iir" or "fir"),
    ``laplace`` (the Laplace transfer, sympy, its parameters as symbols),
    ``params`` (the names of the free symbols of the transfer other than
    the Laplace variable, in alphabetical order), ``method`` (IIR) or
    ``window`` and ``length`` (FIR), ``stationary``, ``Ts`` and
    ``ts_param``.

    The design holds no coefficients: they depend on the parameter values
    and on the sample period, and are computed in the run by
    ``sections()`` and a library. ``stationary`` (Specs 15.3) says what the sample period
    is: True, a digital filter with fixed coefficients, computed for
    ``Ts``, the filter's own sample period, or for the value of the
    parameter ``ts_param``; False, the discrete-time implementation of an
    analog filter, whose coefficients follow the actual sample period of
    its clock in the run (``Filter``, the modal state-space form). ``Ts``
    and ``sections`` as attributes of the result were built 2026-11-16 and
    REPLACED (Anton, 2026-11-17: "it should just take the connected
    clock"); ``Ts`` came back 2026-11-20 as the stationary filter's own
    property (Anton: "it is a property of the filter and not of the
    system").

    ``makeFilter()`` fixes ONE evaluation (Anton, 2026-11-25): it sets
    ``Ts`` (the clock period of a non-stationary filter, the value of a Ts
    parameter) and ``values``, and computes ``H_s``, the Laplace transfer,
    and ``H_z``, the z-transfer the run executes, with every value
    substituted, and their frequency responses, expressions in
    ``ini.frequency``: ``H_fs``, H_s at s = j 2 pi f, and ``H_fz``, H_z at
    z = exp(j 2 pi f Ts) (TRACES.md phase 9). ``impulse()`` and
    ``stepResp()`` give the sample responses at k Ts. ``sweepData()`` evaluates them, and they can be combined
    like the ``laplace`` attribute of a SLiCAP result. A second class for
    the evaluated filter was considered and REJECTED the same day, and so
    was a separate ``Tclk``: ``Ts`` is the sample period of ``H_z``.

    REMOVED 2026-11-25 (Anton: the filter has a transfer; pins and a
    schematic belong to the block): ``pins``, now ``filter_pins()`` of the
    block side; ``schematic``, now read by the editor from the design
    script's makeCircuit line; ``sweep_dataset()``, now ``sweepData()`` on
    the trace side; ``simType`` and ``step``, never meaningful for a filter.
    """

    design_data_attrs = ("laplace", "method", "window", "length", "params",
                         "stationary", "Ts", "ts_param", "values", "H_s",
                         "H_z", "H_fs", "H_fz")

    def __init__(self, dataType, name=None):
        self.dataType = dataType
        self.name = name
        self.laplace = None
        self.method = None
        self.window = None
        self.length = None
        self.stationary = True
        self.Ts = None            # the sample period: the filter's own, or set by makeFilter()
        self.ts_param = None      # ... or the name of the parameter that gives it
        self.params = []
        # one evaluation, set by makeFilter()
        self.values = None
        self.H_s = None
        self.H_z = None
        self.H_fs = None
        self.H_fz = None
        self._coefficient_function = None

    def __getstate__(self):
        state = dict(self.__dict__)
        state["_coefficient_function"] = None        # a lambdified function
        return state

    def coefficients(self, values=None):
        """``(b, a)``: the float coefficient lists of the Laplace transfer,
        decreasing powers of s, for the parameter *values*: a dict
        ``{name: value}`` or a sequence in the order of ``params``."""
        from SLiCAP.SLiCAPmath import _laplaceRational
        given = self._values(values)
        if self._coefficient_function is None:
            num, den = _laplaceRational(self.laplace)
            syms = sorted(self.laplace.free_symbols - {ini.laplace}, key=str)
            self._coefficient_function = sp.lambdify(
                syms, [num.all_coeffs(), den.all_coeffs()], "numpy")
        b, a = self._coefficient_function(*[given[n] for n in self.params])
        return [float(c) for c in b], [float(c) for c in a]

    def _values(self, values):
        if values is None:
            values = {}
        elif not isinstance(values, dict):
            values = dict(zip(self.params, values))
        missing = [n for n in self.params if n not in values]
        extra = [n for n in values if n not in self.params]
        if missing or extra:
            raise ValueError(
                "%s: the design has the parameters %s; got values for %s"
                % (self.name or "filter", ", ".join(self.params) or "none",
                   ", ".join(sorted(values)) or "none"))
        return {n: float(values[n]) for n in self.params}

    def sections(self, values=None, previous=None):
        """The sections of the design for the parameter *values*
        (``coefficients()``): a ``SectionDesign``, the end of the design.
        *previous* is the ``structure`` of an earlier ``SectionDesign``,
        the new poles and zeros are then assigned to its sections by
        continuity (``coeffs2poleszeros()``, Specs 10.3.5).

        The sample period and the number format are not known here. A
        library computes the coefficients of its blocks from the result
        (``libs.float.realise()``).
        """
        from SLiCAP.SLiCAPmath import coeffs2poleszeros
        given = self._values(values)
        b, a = self.coefficients(given)
        if self.dataType == "fir":
            return SectionDesign("fir", given, b=b, a=a,
                                 window=_window(self.window, self.length))
        paired = coeffs2poleszeros(b, a, previous)
        return SectionDesign("iir", given, paired["gain"],
                             paired["structure"])

    # The response of a filter for a sample period and parameter values,
    # as the run computes it (Anton, 2026-11-24): the filter object knows
    # how it is executed, so it gives its z-transfer. By default for the Ts
    # and the values makeFilter() gave it. A missing Ts or missing values
    # give a warning and None, not an exception: a script continues (Anton,
    # 2026-11-24). makeFilter() itself refuses them with an error.

    def period(self, Ts, what):
        """*Ts* as a positive float (a number, or a text in SLiCAP
        notation), by default the filter's ``Ts``; None with a warning."""
        if Ts is None:
            Ts = self.Ts
        if isinstance(Ts, str):
            from SLiCAP.SLiCAPlex import _sympify, _replaceScaleFactors
            try:
                Ts = _sympify(_replaceScaleFactors(Ts))
            except sp.SympifyError:
                Ts = None
        try:
            Ts = float(Ts)
        except (TypeError, ValueError):
            Ts = None
        if Ts is None or not Ts > 0:
            print("Warning: %s: %s() needs a positive sample period Ts; make "
                  "the filter with sl.makeFilter()." % (self.name or "filter", what))
            return None
        return Ts

    def checked_values(self, values, what):
        """The parameter values as ``_values()`` checks them, by default
        those makeFilter() gave; None with a warning when they do not match
        the parameters of the filter."""
        if values is None and self.values is not None:
            values = {n: v for n, v in self.values.items() if n in self.params}
        try:
            return self._values(values)
        except (ValueError, TypeError) as exc:
            print("Warning: %s() of %s" % (what, exc))
            return None

    # The sample responses, as the run computes them, for makeDataset()
    # (TRACES.md phase 9). METHODS, not attributes: unlike H_fs, a sample
    # response depends on the range (Anton, 2026-11-25). The names are
    # those of a SLiCAP result, so FLT1.stepResp and LAPLACE1.stepResp read
    # alike.

    def _sample_range(self, start, stop, what):
        """``(k0, k1, Ts)``: the sample indices from *start* to *stop*.
        Raises ValueError for a filter not made with makeFilter() or a
        range without a sample time."""
        from SLiCAP.SLiCAPmath import _checkNumber
        if self.H_z is None or not self.Ts:
            raise ValueError("%s: %s() needs the filter made with "
                             "sl.makeFilter()" % (self.name or "filter", what))
        limits = []
        for value in (start, stop):
            number = _checkNumber(value)
            if number is None:
                raise ValueError("%s: %s(): %r is not a number"
                                 % (self.name or "filter", what, value))
            limits.append(float(number))
        Ts = float(self.Ts)
        k0 = max(int(np.ceil(limits[0] / Ts - 1e-9)), 0)
        k1 = int(np.floor(limits[1] / Ts + 1e-9))
        if k1 < k0:
            raise ValueError("%s: %s(): no sample time k*Ts in [%g, %g] s"
                             % (self.name or "filter", what, limits[0], limits[1]))
        return k0, k1, Ts

    def impulse(self, start, stop):
        """``(t, y)``: the response to one sample of value 1 at k = 0,
        divided by Ts so that it lies on the impulse response of the Laplace
        transfer (Anton, 2026-11-24), at the sample times k Ts from *start*
        to *stop* (numbers or SLiCAP notation)."""
        from SLiCAP.SLiCAPmath import _zFilter
        k0, k1, Ts = self._sample_range(start, stop, "impulse")
        x = np.zeros(k1 + 1)
        x[0] = 1.0
        return np.arange(k0, k1 + 1) * Ts, _zFilter(self.H_z, x)[k0:] / Ts

    def stepResp(self, start, stop):
        """``(t, y)``: the response to a unit step at k = 0, at the sample
        times k Ts from *start* to *stop* (numbers or SLiCAP notation)."""
        from SLiCAP.SLiCAPmath import _zFilter
        k0, k1, Ts = self._sample_range(start, stop, "stepResp")
        return (np.arange(k0, k1 + 1) * Ts,
                _zFilter(self.H_z, np.ones(k1 + 1))[k0:])

    def __repr__(self):
        return "FilterResult(%s, %s)" % (
            self.dataType, ", ".join(self.params) or "no parameters")


def _design(source, what, name, dataType):
    """The common part of the create functions: the Laplace transfer of
    *source*, checked rational and proper, and its parameters."""
    from SLiCAP.SLiCAPmath import _laplaceRational
    Hs = _expr_of(source, "laplace", what)
    num, den = _laplaceRational(Hs)
    if num.degree() > den.degree():
        raise ValueError(
            "%s: improper transfer function (numerator degree %d above "
            "denominator degree %d). Make it proper (a series resistance "
            "with a capacitance, for example)." % (what, num.degree(),
                                                   den.degree()))
    res = FilterResult(dataType, name)
    res.laplace = Hs
    res.params = sorted(str(v) for v in Hs.free_symbols - {ini.laplace})
    return res


def createIIR(source, method=None, name=None, stationary=True, Ts=None):
    """Designs an IIR filter from a Laplace transfer function: a cascade of
    second-order and first-order sections, realised in the run for the
    sample period of the filter and the values of its parameters
    (``FilterResult.sections()`` and ``libs.float.realise()``, Specs 10.3). A NON-STATIONARY filter
    (Specs 15.3), the implementation of an analog filter, runs instead
    in state-space form stepped exactly over the actual tick, its
    matrices recomputed when the clock changes; *method* is then
    "zoh" (default), the input held over the tick, exact for a DAC
    output, or "foh", the input linear between the samples, for a
    sampled analog signal (no half-tick lag).

    :param source: a SLiCAP result with a ``laplace`` attribute
                   (``doLaplace()``), or the transfer function itself
                   (sympy.Expr or str), rational in ``ini.laplace``; its
                   free symbols other than the Laplace variable are the
                   parameters of the filter. A str may have scale factors
                   ("1/(1+s/1k)"), its numbers stay floats.
    :param method: stationary: "bilinear" (default), "zoh", "foh", ... as
                   ``laplace2z()``; non-stationary: "zoh" (default) or
                   "foh"
    :type method: str
    :param name: name of the result (default None)
    :type name: str
    :param stationary: True (default): fixed coefficients for the sample
                       period *Ts*; False: the coefficients follow the
                       actual clock
    :type stationary: bool
    :param Ts: the sample period of a stationary filter [s], a property
               of the filter, or the name of a parameter pin of the block
               that gives it in the run (a parent block can pass it); a
               stationary design without it can be realised by hand
               (``libs.float.realise(design, Ts)``) but not placed as a block
    :type Ts: float, str
    :return: FilterResult
    """
    res = _design(source, "createIIR", name, "iir")
    res.stationary = bool(stationary)
    if method is None:
        method = "bilinear" if res.stationary else "zoh"
    if not res.stationary and method not in ("zoh", "foh"):
        raise ValueError("createIIR: a non-stationary filter steps with "
                         "\"zoh\" or \"foh\", not %r" % (method,))
    res.method = method
    _sample_period(res, Ts, "createIIR")
    return res


def _sample_period(res, Ts, what):
    """The sample period of a design: a positive number, the name of a
    parameter pin (an identifier) that gives it in the run, or None.
    A non-stationary filter has none: it follows the clock."""
    if Ts is None:
        return
    if not res.stationary:
        raise ValueError("%s: a non-stationary filter follows the clock and "
                         "has no sample period of its own" % what)
    if isinstance(Ts, str):
        name = Ts.strip()
        if not name.isidentifier():
            raise ValueError("%s: Ts must be a number or the name of a "
                             "parameter, not %r" % (what, Ts))
        if name in res.params:
            raise ValueError("%s: %s is already a parameter of the transfer"
                             % (what, name))
        res.ts_param = name
        return
    res.Ts = float(Ts)
    if res.Ts <= 0.0:
        raise ValueError("%s: Ts must be positive" % what)


def createFIR(source, length, window="hamming", name=None, Ts=None):
    """Designs a FIR filter from a Laplace transfer function: the taps
    are the samples ``Ts * h(k Ts)``, k = 0 ... length-1, of its impulse
    response, times a one-sided window (w[0] = 1, tapering to the end),
    realised in the run for the sample period of the filter's clock
    (``libs.float.realise()``, ``coeffs2taps()``). The factor Ts keeps
    the DC gain: the sum of the taps approximates the integral of h(t).
    The direct term of a transfer with equal degrees goes into the first
    tap. A separate ``doImpulse()`` result as the source was built
    2026-11-16 and REPLACED (Specs 10.3.1): the impulse response is
    derived from the Laplace transfer in the run.

    :param source: a SLiCAP result with a ``laplace`` attribute, or the
                   transfer function itself (sympy.Expr or str). A str may
                   have scale factors ("1/(1+s/1k)"), its numbers stay
                   floats.
    :param length: number of taps
    :type length: int
    :param window: "hamming" (default), "hann", "blackman", "bartlett"
                   or "rect"
    :type window: str
    :param name: name of the result (default None)
    :type name: str
    :param Ts: the sample period of the taps [s], a property of the
               filter, or the name of a parameter pin that gives it;
               without it the design can be realised by hand but not
               placed as a block. A FIR filter is stationary.
    :type Ts: float, str
    :return: FilterResult
    """
    length = int(length)
    if length < 1:
        raise ValueError("createFIR: length must be at least 1")
    _window(window, 1)                      # unknown window: refused now
    res = _design(source, "createFIR", name, "fir")
    res.window = window
    res.length = length
    _sample_period(res, Ts, "createFIR")
    return res



#: the designs of the design files that were executed in this process:
#: ``{path: (signature of the project sources, {name: design})}``. The
#: design files are not parameterised from the sheet (Specs 10.4.2), so one
#: execution serves every run and every parameter value.
_DESIGNS = {}

#: the project folders a design script may read (PARALLEL.md 6.c)
_SOURCE_FOLDERS = ("sch", "lib", "csv", "cir")


def _source_signature():
    """What a design script may read: the name, time and size of the Python
    files in the project folder and of the files in its sch, lib, csv and
    cir folders. Compiled files and caches are not sources, and neither are
    the netlists that SLiCAP itself writes in cir."""
    import os
    root = str(Path.cwd())
    found = [os.path.join(root, name) for name in os.listdir(root)
             if name.endswith(".py")]
    for folder in _SOURCE_FOLDERS:
        for here, folders, files in os.walk(os.path.join(root, folder)):
            folders[:] = [f for f in folders
                          if f != "__pycache__" and not f.endswith(".cache")]
            found.extend(os.path.join(here, name) for name in files
                         if not name.endswith((".slicap_cir", ".spice_cir")))
    signature = []
    for name in sorted(found):
        try:
            status = os.stat(name)
        except OSError:
            continue
        signature.append((name, status.st_mtime_ns, status.st_size))
    return tuple(signature)


def load_designs(files):
    """The filter designs of the library *files* of a diagram (Specs
    10.3.1: the sheet's library block names them, the run script lists
    them as ``LIBRARIES``): every file, a path relative to the project
    root, is run as an instruction file in a namespace of its own, and
    every ``FilterResult`` it assigns is collected under the name it is
    assigned to. Returns ``{name: design}``. The project of the working
    directory is loaded first, as an instruction file's main.py does:
    a design file calls makeCircuit() and doLaplace(). A name two files
    assign is an error.

    A design file is executed once per process (PARALLEL.md 6.b): its
    designs are kept, and the file is executed again only when it or a
    project source file has changed (``_source_signature``). While it runs
    it writes no HTML pages (6.a). Keeping the designs for one run
    instruction only (``_DESIGNS_OF_RUN``) was REPLACED (2026-12-11).

    This is the loader of the run script. An instruction file makes one
    filter with ``makeFilter()``. A *name* argument for that use, added
    2026-11-24, was REMOVED 2026-11-25 when makeFilter() took the role.

    :param files: paths of the design files, relative to the project root
    :type files: list
    :return: ``{name: design}``
    :rtype: dict
    """
    import runpy
    import SLiCAP
    from SLiCAP.SLiCAPhtml import no_html
    designs, where = {}, {}
    for file in files:
        path = Path.cwd() / str(file)         # the project root, as loadProject() takes it
        if not path.is_file():
            raise FileNotFoundError("library file not found: %s" % file)
        kept = _DESIGNS.get(str(path))
        if kept is not None and kept[0] == _source_signature():
            found = kept[1]
        else:
            SLiCAP.loadProject()
            with no_html():
                ns = runpy.run_path(str(path), run_name=path.stem)
            found = {name: obj for name, obj in ns.items()
                     if isinstance(obj, FilterResult)
                     and not name.startswith("_")}
            # the signature after the run: a design script may itself write
            # a file in one of the source folders
            _DESIGNS[str(path)] = (_source_signature(), found)
        for name, obj in found.items():
            if name in designs and where[name] != file:
                raise ValueError("the design %s is assigned in %s and in %s"
                                 % (name, where[name], file))
            if obj.name is None:
                obj.name = name
            designs[name], where[name] = obj, file
    return designs


def makeFilter(file, Ts=None, params=None, numtype="float"):
    """Makes the filter of the design script *file* for one sample period
    and one set of parameter values, for its z-transfer and its traces in
    an instruction file (Anton, 2026-11-25)::

        FLT1 = sl.makeFilter("lib/filter_a.py", Ts="10u",
                             params=sl.selectPars("system1", circuit=["f_c"]))
        D1   = sl.makeDataset({"FLT1": FLT1}, x="frequency", start="10",
                              stop="50k", num=200)

    The script runs, as in a system run, so the filter is never out of
    date. The returned object is the filter itself (``FilterResult``)
    with its evaluation set: ``Ts``, ``values``, and ``H_s`` and ``H_z``,
    the Laplace transfer and the z-transfer the run executes, with every
    value substituted, and their frequency responses ``H_fs`` and
    ``H_fz``. They combine like the ``laplace`` attribute of a
    SLiCAP result, ``FLT1.H_s + FLT2.H_s``. A filter data file
    written by createIIR() and read here was considered and REJECTED
    (2026-11-25): it is out of date as soon as the circuit, its parameters
    or the specs change, and only running the script sees that.

    A stationary filter uses its own Ts: *Ts* is not used for it. A Ts
    parameter takes its value from *params*, like the other parameters, and
    that value becomes ``Ts``. A non-stationary filter gets *Ts*, the
    period of its clock.

    Errors, not warnings: the filter is used further on, and a script
    should stop at the cause (Anton, 2026-11-25). The GUI prevents them.

    :param file: the design script, relative to the project root; it must
                 make exactly one filter (createIIR() or createFIR())
    :type file: str
    :param Ts: the clock period of a non-stationary filter: a number, SLiCAP
               notation ("10u") or the name of a parameter in *params*
    :type Ts: str, float, int, NoneType
    :param params: the parameter values, ``{name: value}``, as
                   ``selectPars()`` returns them; a value may be an
                   expression in the other parameters
    :type params: dict, NoneType
    :param numtype: the number type of the library that runs the filter,
                    "float" (default) or "int": its z-transfer is
                    ``libs.<numtype>.ztransfer()``
    :type numtype: str
    :return: the filter
    :rtype: FilterResult
    :raises FileNotFoundError: the script does not exist
    :raises ValueError: the script makes no filter or more than one, a
                        parameter has no numeric value, or a non-stationary
                        filter has no positive Ts
    :raises NotImplementedError: *numtype* is "int", the integer library
                                 does not exist yet
    """
    import copy
    from SLiCAP.SLiCAPmath import _checkNumber, _checkExpression, fullSubs
    from SLiCAP.system.libs import library_of
    library = library_of(numtype)
    if not (Path.cwd() / str(file)).is_file():
        raise FileNotFoundError("makeFilter: the design script %s does not "
                                "exist." % file)
    made = load_designs([file])
    if len(made) != 1:
        raise ValueError("makeFilter: %s must make one filter (createIIR() or "
                         "createFIR()); it makes %s." % (
                             file, ", ".join(sorted(made)) or "none"))
    # its own object: a filter loaded during a run is shared by the run
    flt = copy.copy(next(iter(made.values())))
    par_defs = {}
    for key, value in (params or {}).items():
        par_defs[sp.Symbol(str(key))] = (_checkExpression(value)
                                         if isinstance(value, str)
                                         else sp.sympify(value))
    values = {}
    for name in filter_pins(flt):
        symbol = sp.Symbol(name)
        number = None
        if symbol in par_defs:
            number = sp.N(fullSubs(par_defs[symbol], par_defs))
        if number is None or not (number.is_number and number.is_real):
            raise ValueError("makeFilter: the parameter %s of %s has no "
                             "numeric value in params." % (name, flt.name))
        values[name] = float(number)
    if flt.ts_param and not values[flt.ts_param] > 0:
        raise ValueError("makeFilter: the sample period %s of %s is %g, not "
                         "positive." % (flt.ts_param, flt.name,
                                        values[flt.ts_param]))
    flt.values = values
    if flt.ts_param:
        flt.Ts = values[flt.ts_param]
    elif not flt.stationary:
        period = None if Ts is None else _checkNumber(Ts, par_defs)
        if period is None or not period > 0:
            raise ValueError("makeFilter: %s is non-stationary: it needs the "
                             "clock period Ts, a positive number or a "
                             "parameter in params; got %r." % (flt.name, Ts))
        flt.Ts = float(period)
    given = {n: values[n] for n in flt.params}
    flt.H_s = flt.laplace.xreplace({sp.Symbol(n): v for n, v in given.items()})
    flt.H_z = library.ztransfer(flt, flt.Ts, given)
    # the frequency responses, as z2fourier() and sweepData() take f
    from SLiCAP.SLiCAPmath import z2fourier
    s_f = (2 * sp.pi * sp.I if ini.hz else sp.I) * ini.frequency
    flt.H_fs = flt.H_s.xreplace({ini.laplace: s_f})
    flt.H_fz = z2fourier(flt.H_z, flt.Ts)
    return flt


def check_design(designs, name, controls=()):
    """The design *name* of *designs* (``load_designs()``), checked
    against *controls*, the parameter pins of the block in the diagram:
    a design the library files do not assign, or whose parameters
    changed since the block was placed, is refused with the advice to
    redefine the block (Specs 10.3.2: "the only forbidden thing is to
    change the schematic of a filter without redefining the block").
    ``design_of(designs, name, controls)`` on the ``designs`` argument
    of ``runSystem()`` (2026-11-18) and ``check_design(design,
    controls)`` on a design function of the run script (step 9) were
    REPLACED by the library files (2026-11-19)."""
    design = designs.get(name)
    if design is None:
        raise ValueError(
            "no library file of the diagram assigns the design %s (they "
            "assign %s); add its file to the libraries (System > Library...)"
            % (name, ", ".join(sorted(designs)) or "nothing"))
    if filter_pins(design) != list(controls):
        raise ValueError(
            "%s: the block in the diagram has the parameter pins %s, the "
            "design has the parameters %s; redefine the block (Design... in "
            "its Properties), then wire the new pins"
            % (name, ", ".join(controls) or "none",
               ", ".join(filter_pins(design)) or "none"))
    return design


