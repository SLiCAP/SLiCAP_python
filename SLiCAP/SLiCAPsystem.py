"""SLiCAP system-level simulation: the script interface.

This module holds the functions that run a system and imports the
libraries and the filter design. A script gets everything it needs from
here::

    from SLiCAP.SLiCAPsystem import *

    clk = ClockTree(1e9).domain("ref")
    clk.node("slow", d=5).domain("slow")
    sys = System(clk)
    nco = sys.add(NCO(48e6, -2e6, -1e4, 1e4), "NCO", domain="ref")
    ...
    result = run(sys, 2_500_000)

The function classes are in the libraries of ``SLiCAP/system/libs``
(SystemExtensionSpecs.md 2.9). The classes of the ``float`` library are
imported here under their class names. The filter design is in
``SLiCAP/system/design.py``. The engine is the package ``SLiCAP.system``.
"""

import functools
from pathlib import Path

import numpy as np
import sympy as sp

import SLiCAP.SLiCAPconfigure as ini
from SLiCAP.system import (Algebraic, Clocked, ClockTree, System, run,
                           RunResult, EndOfData, load_state, save_state,
                           request_stop, envelope, AlgebraicLoop)
from SLiCAP.system.libs import libs
from SLiCAP.system.libs.floating import *
from SLiCAP.system.design import *

__all__ = ["libs", "ClockTree", "System", "run", "RunResult", "EndOfData", "load_state",
           "save_state", "request_stop", "envelope", "AlgebraicLoop",
           "Algebraic", "Clocked", "Add2", "Add3", "Add4", "Mul2", "Gain",
           "Clip", "Comparator", "Switch", "Router", "Mul", "Div", "Mag", "Atan", "SinSum", "Constant", "Signal",
           "WAVEFORMS", "Delay", "Mux", "Demux", "Bilin", "Biquad", "FIR", "Downsample",
           "Upsample", "CordicIQ", "CordicMag", "NCO", "PhaseDetector", "Filter",
           "FilterUpdate", "FilterResult", "SectionDesign", "createIIR",
           "createFIR", "load_designs", "makeFilter", "check_design",
           "filter_pins", "Scope", "SystemResult", "runSystem", "runSpectrum",
           "run_main"]


# ---------------------------------------------------------------------------
# The parameters of a run (Specs 10.4)
# ---------------------------------------------------------------------------

class Scope:
    """The parameters a run script evaluates its values in (Specs 10.4.4):
    the global SLiCAP parameters of the compiled libraries (q, k, c,
    mu_0, epsilon_0, T, U_T), the parameter table of the sheet on top,
    the values of the run (``params=`` of ``runSystem``, the step value)
    on top of that. Every value is a SLiCAP expression, resolved
    recursively (``fullSubs``). The run script makes one at the top of
    ``build()``: ``P = Scope(PARAMS, params)``, and writes every argument
    that is not a plain number as ``P("expr")`` or ``P.int("expr")``.

    A name found nowhere, or an integer argument that does not come out
    as an integer, is refused with the argument named: the engine never
    sees an expression.
    """

    def __init__(self, sheet=None, run=None):
        import SLiCAP
        from SLiCAP.SLiCAPmath import _checkExpression
        if not ini.SLiCAPPARAMS:
            SLiCAP.loadProject()           # compiles the libraries: the globals
        self.defs = {}
        for name, value in ini.SLiCAPPARAMS.items():
            self.defs[sp.Symbol(str(name))] = value
        from SLiCAP.SLiCAPlex import check_name
        self.sheet = dict(sheet or {})
        self.run = dict(run or {})
        for source in (self.sheet, self.run):
            for name, value in source.items():
                # the names of the sheet and of the run, the step parameter
                # included (NAMES.md N.3.e)
                reason = check_name(str(name), "system")
                if reason:
                    raise ValueError(reason)
                if isinstance(value, sp.Basic):
                    expr = value                   # a selectPars() dictionary
                else:
                    expr = _checkExpression(value if isinstance(value, str) else float(value))
                if expr is None:
                    raise ValueError("parameter %s: not an expression: %r" % (name, value))
                self.defs[sp.Symbol(str(name))] = expr

    def value(self, text, what="value"):
        """*text*, a SLiCAP expression, resolved to a sympy number."""
        from SLiCAP.SLiCAPmath import _checkExpression, fullSubs
        expr = _checkExpression(text if isinstance(text, str) else float(text))
        if expr is None:
            raise ValueError("%s: not an expression: %r" % (what, text))
        expr = fullSubs(expr, self.defs)
        free = sorted(str(s) for s in getattr(expr, "free_symbols", ()))
        if free:
            raise ValueError(
                "%s = %r names %s, defined nowhere: not in the parameter table "
                "of the sheet, not in the run (params=) and not a global "
                "SLiCAP parameter" % (what, text, ", ".join(free)))
        return sp.N(expr)

    def __call__(self, text, what="value"):
        """*text* as a float."""
        value = self.value(text, what)
        try:
            return float(value)
        except TypeError:
            raise ValueError("%s = %r is not a real number: %s" % (what, text, value))

    def int(self, text, what="value"):
        """*text* as an integer; a value that is not one is refused."""
        value = self(text, what)
        if value != int(round(value)):
            raise ValueError("%s = %r must be an integer, it is %g" % (what, text, value))
        return int(round(value))

    def numbers(self):
        """``{name: float}`` of every parameter of the sheet and of the run
        (Specs 21.1.c), resolved as :meth:`value` resolves them. A name
        whose value is not a real number is left out; the global SLiCAP
        parameters are not included."""
        out = {}
        for name in list(self.sheet) + list(self.run):
            try:
                out[str(name)] = float(self.value(str(name), str(name)))
            except (ValueError, TypeError):
                continue
        return out

    def child(self, given, table, instance):
        """The scope of a hierarchical block's diagram (Specs 10.4.6),
        like a subcircuit instance in SLiCAP: the global parameters, the
        child diagram's own table *table* (its defaults) and, on top, the
        values *given* on the block, expressions in THIS scope, the
        parent's, resolved here. A name of the parent's sheet is not
        seen inside the child unless the block passes it, as a subcircuit
        parameter is local. *instance* names the block in refusals."""
        return Scope(table, {name: self.value(text, "%s.%s" % (instance, name))
                             for name, text in given.items()})


def _step_values(step):
    """The step of a run (Specs 10.4.7), the step dictionary of the
    NGspice instruction: ``(names, rows)``, the stepped parameter names
    and one row of their values per run, shape (n_runs, n_params). The
    methods ``lin``, ``log`` and ``list`` step one parameter. ``array``
    steps several, with the values in the NGspice layout: one list per
    run, ``{"method": "array", "params": ["r", "D_s"], "values": [[1, 1],
    [2, 1], [1, -1]]}`` (Anton, 2026-12-05). The interpretation follows
    ``SLiCAPngspice._step_values``, without the deck resolver: the values
    are numbers in SLiCAP notation."""
    from SLiCAP.SLiCAPlex import _scale_float
    method = str(step.get("method", "list")).lower()
    names = step.get("params") if method == "array" else step.get("param")
    if names is None:
        names = step.get("param") or step.get("params")
    if isinstance(names, str):
        names = [names]
    names = [str(n) for n in (names or [])]
    if not names:
        raise ValueError('step definition without "%s"'
                         % ("params" if method == "array" else "param"))
    if method != "array" and len(names) != 1:
        raise ValueError('step method "%s" steps one parameter; several '
                         'parameters take the method "array"' % method)
    if method in ("lin", "log"):
        missing = [k for k in ("start", "stop", "num") if step.get(k) is None]
        if missing:
            raise ValueError('step method "%s" without %s'
                             % (method, ", ".join(missing)))
        start, stop = (_scale_float(str(step[k])) for k in ("start", "stop"))
        num = int(_scale_float(str(step["num"])))
        space = np.linspace if method == "lin" else np.geomspace
        return names, space(start, stop, num).reshape(-1, 1)
    values = step.get("values")
    if method not in ("list", "array"):
        raise ValueError("step method must be lin, log, list or array; got %r"
                         % method)
    if not values:
        raise ValueError('step method "%s" without "values"' % method)
    if method == "list":
        return names, np.asarray([_scale_float(str(v)) for v in values],
                                 dtype=float).reshape(-1, 1)
    rows = []
    for i, row in enumerate(values):
        row = list(row) if isinstance(row, (list, tuple)) else [row]
        if len(row) != len(names):
            raise ValueError('step method "array": run %d has %d values for '
                             'the %d parameters %s; give one list per run'
                             % (i + 1, len(row), len(names), ", ".join(names)))
        rows.append([_scale_float(str(v)) for v in row])
    return names, np.asarray(rows, dtype=float)


# ---------------------------------------------------------------------------
# The run of a diagram's run script (Specs 8.2, 8.3; Design 9)
# ---------------------------------------------------------------------------
#
# The schematic editor writes <project root>/<name>.py from a .system_sch
# diagram: a build() that returns the System. runSystem() imports it, stores
# the selected signals, runs the engine and returns a SystemResult, a result
# object of the design data like any SLiCAP result. run_main() is the
# command-line entry the script itself calls under __main__.

class SystemResult:
    """The result of :func:`runSystem` (SystemExtensionSpecs.md 6.9): the
    report of the run, the clock domains and the stored signals.

    Every sample was recorded at an integer master tick, and that integer
    is kept. Time is derived from it, t = k * Ts, or, with a driven
    reference clock (Specs 15), read from the recorded time of every
    tick that has a stored sample (Specs 21.4). A signal of a clocked
    domain with period P and phase p has its sample n at k = p + n * P,
    so time, master tick and sample index are one axis under a scale and
    an offset (6.9.1).

    The report: ``script`` (the run script), ``ticks`` (master ticks
    run), ``tick`` (the tick count after the run, the start of a
    continuation), ``master_tick`` (Ts in seconds), ``hyperperiod`` (in
    master ticks), ``mode`` ("jit" or "python"), ``seconds``,
    ``compile_seconds``, ``stopped``, ``ended`` and ``state_file``.

    ``domains``: per clock domain its ``period`` in master ticks, its
    ``phase``, the ``samples`` recorded and its stored ``signals``. A
    signal of an algebraic block fed from two domains lies on the joined
    domain "CK1+CK2", which has no period and no sample index (6.9.3).

    ``traces``: one SLiCAP trace per stored signal, named as the
    instruction asked, with time on the x axis. :meth:`trace` gives a
    signal against "time", "tick" or "sample"; :meth:`dataset` gives the
    signals of one domain as a dataset for ``sl.make_traces`` with the
    same choice of x (6.9.4, 6.9.5).
    """

    design_data_attrs = ("script", "ticks", "tick", "master_tick",
                         "hyperperiod", "mode", "seconds", "compile_seconds",
                         "runtime", "setup_seconds", "total_ticks", "stopped",
                         "ended", "state_file", "step_params", "clocks",
                         "domains", "nets", "traces")
    dataType = "system"
    simType = "numeric"

    #: the x axes of :meth:`trace` and :meth:`dataset`; each is the name
    #: of the x array, an identifier, so an expression may use it
    X_AXES = ("time", "tick", "sample")

    def __init__(self, script, system, result, asked=None, step=None, runs=(),
                 runtime=None, averages=1, others=()):
        """*system* and *result* are the system and the engine result of
        the run, or of the FIRST run of a stepped run, whose other runs
        come as *runs*, ``[(system, result), ...]``, with *step* the
        ``(names, rows)`` of the stepped parameters, one row of values per
        run (Specs 10.4.8, ``_step_values``);
        *runtime* the wall-clock time of the whole instruction. For the
        record of ``runSpectrum()``, *averages* is its number of averages
        and *others* are the engine results of the runs that were made and
        not kept: they count in the report."""
        self.averages = int(averages)
        refs = {v: k for k, v in (asked or {}).items()}   # name -> "block.output"
        clocks = system.clocks
        self.script = str(script)
        self.system = system
        self.ticks = result.ticks
        self.tick = result.tick
        self.master_tick = clocks.master_tick
        self.hyperperiod = clocks.hyperperiod
        self.mode = result.mode
        self.reason = result.reason
        every = [result] + [r for _s, r in runs] + list(others)
        self._every = every
        self.seconds = sum(r.seconds for r in every)             # the loops
        self.compile_seconds = sum(r.compile_seconds for r in every)
        self.total_ticks = sum(r.ticks for r in every)
        # the processes that made the runs. With more than one, the times of
        # the loops and of the compiling are sums over the processes, and
        # *runtime* is the wall-clock time (PARALLEL.md 16.af)
        self.processes = len({getattr(r, "pid", None) for r in every})
        self.runtime = runtime if runtime is not None else self.seconds + self.compile_seconds
        # the rest of the instruction: the library files, the builds. It is
        # not defined when the runs overlap
        self.setup_seconds = (max(0.0, self.runtime - self.seconds - self.compile_seconds)
                              if self.processes == 1 else 0.0)
        self.stopped = result.stopped
        self.ended = result.ended
        self.state_file = str(result.state_file) if result.state_file else None
        # the stepped parameter and its value per run: {} for one run
        self.step_params = ({n: [float(row[j]) for row in step[1]]
                             for j, n in enumerate(step[0])} if step else {})
        self.step = bool(step)
        self._runs = [(system, result)] + list(runs)
        # per run the parameter values of its scope (Specs 21.3.a)
        self._params = [sysm.scope.numbers() if sysm.scope is not None else {}
                        for sysm, _res in self._runs]
        # per run: signal -> integer master ticks, signal -> values
        self._ticks = []
        self._values = []
        self._time = []           # per run: (recorded ticks, their seconds) or None
        self._domain = {}         # signal -> clock domain
        self._labels = {}         # signal -> the net's label, where it has one
        for sysm, res in self._runs:
            ticks, values = {}, {}
            rt = getattr(res, "time", None)
            self._time.append((np.asarray(rt[0], dtype=np.int64),
                               np.asarray(rt[1], dtype=float))
                              if rt is not None and len(rt[0]) else None)
            for name, (k, y) in res.traces.items():
                block, _, out = refs.get(name, name).rpartition(".")
                fn = sysm[block]
                ticks[name] = np.asarray(k, dtype=np.int64)
                values[name] = y
                self._domain[name] = _domain_of(sysm, fn)
                # the net's label, for plotting (Specs 18.12.1): the trace
                # carries it instead of the signal's name
                net = sysm.nets.get((fn, out))
                if net is not None and net.label:
                    self._labels[name] = str(net.label)
            self._ticks.append(ticks)
            self._values.append(values)
        # the clock tree as it ran: every node's frequency, period in
        # master ticks and phase; what the editor annotates on the clock
        # symbols after a run (Specs 10.4.9). Recorded only when every run
        # of a stepped result shares it: a step over a clock parameter
        # leaves no single tree to show (Anton, 2026-11-19: a step over a
        # temperature left the labels empty)
        self.clocks = {}
        for node, parent, f, period, phase in clocks.table():
            self.clocks[node] = {"parent": parent or "", "frequency": float(f),
                                 "period": period, "phase": phase}
        for sysm, _res in self._runs[1:]:
            if sysm.clocks.table() != clocks.table():
                self.clocks = {}
                break
        # the nets as they were resolved (Specs 18.12.3), keyed by the
        # DRIVING OUTPUT, which is what a diagram can always derive: the
        # two properties of the user and the four the engine resolved.
        # The editor displays them on the wire and does not let the
        # resolved ones be edited (Specs 18.12.2), reading them from this
        # record as it reads the clock tree from "clocks" (step 13.8.b)
        self.nets = {}
        for (fn, out), net in system.nets.items():
            rec = {"name": net.name or "", "label": net.label or "",
                   "type": str(net.dtype), "rate": " + ".join(net.rate),
                   "slope": bool(net.slope)}
            if net.range is not None:
                rec["min"], rec["max"] = net.range
            self.nets["%s.%s" % (fn.name, out)] = rec
        self.domains = {}
        first = self._ticks[0]
        for dom in sorted(set(self._domain.values())):
            names = [n for n in first if self._domain[n] == dom]
            rec = {}
            if dom in clocks.domains:
                rec["frequency"] = float(clocks.frequency(dom))
                rec["period"] = clocks.period(dom)
                rec["phase"] = clocks.phase(dom)
            rec["samples"] = int(first[names[0]].size)
            rec["signals"] = ", ".join(names)
            self.domains[dom] = rec
        self.traces = {}
        for name in first:
            if not self.step:
                self.traces[name] = self.trace(name)
            else:
                # one trace per run, labelled as make_traces labels a
                # stepped sweep: "f_dev  tau=24" (Specs 10.4.8)
                from SLiCAP.SLiCAPtraces import _step_label
                sname = (next(iter(self.step_params))
                         if len(self.step_params) == 1 else None)
                for i in range(len(self._runs)):
                    key = _step_label(name, sname, self.step_params.get(sname), i)
                    self.traces[key] = self.trace(name, run=i)

    def _x(self, name, x, run=0):
        """``(x array, axis name)`` of signal *name* in *run* for the axis *x*."""
        ticks = self._ticks[run]
        if name not in ticks:
            raise ValueError("no stored signal %r; stored: %s"
                             % (name, ", ".join(ticks) or "none"))
        if x not in self.X_AXES:
            raise ValueError('x must be "time", "tick" or "sample", not %r' % (x,))
        k = ticks[name]
        clocks = self._runs[run][0].clocks
        if x == "time":
            rt = self._time[run]
            if rt is not None:                   # a driven clock: the recorded times
                # the time is recorded at the ticks of the stored samples
                # only (Specs 21.4), so a sample finds its tick there
                recorded, seconds = rt
                return seconds[np.searchsorted(recorded, k)], "time"
            return k * clocks.master_tick, "time"
        if x == "tick":
            return k, "tick"
        dom = self._domain[name]
        if dom not in clocks.domains:
            raise ValueError("signal %r lies on the joined domain %s, which "
                             "has no sample index; use x=\"tick\" or \"time\""
                             % (name, dom))
        return (k - clocks.phase(dom)) // clocks.period(dom), "sample"

    def trace(self, name, x="time", run=0):
        """The stored signal *name* as a SLiCAP trace against *x*: "time"
        in seconds, "tick" (the integer master tick) or "sample" (the
        integer sample index of its clock domain); *run* selects the run
        of a stepped result."""
        from SLiCAP.SLiCAPtraces import trace
        xd, xname = self._x(name, x, run)
        tr = trace([xd, self._values[run][name]])
        label = self._labels.get(name, name)
        tr.xName, tr.yName, tr.label = xname, name, label
        if self.step:
            # one stepped parameter: its value in the label; several
            # (array): the run number, as make_traces labels them
            from SLiCAP.SLiCAPtraces import _step_label
            sname = (next(iter(self.step_params)) if len(self.step_params) == 1
                     else None)
            tr.label = _step_label(label, sname, self.step_params.get(sname), run)
        return tr

    def dataset(self, domain=None, x="time"):
        """The stored signals of one clock *domain* as a ``dataset`` for
        ``sl.make_traces``, against *x* as in :meth:`trace`. Without
        *domain* the stored signals must lie in one domain. A stepped
        result gives one row per run, with the step parameter, so
        ``make_traces`` labels the runs and a goal function gives one
        value per run (Specs 10.4.8). Runs on different grids, from a
        stepped clock or a run length per step, give a ragged dataset:
        one array per run, each reduced on its own points."""
        from SLiCAP.SLiCAPtraces import dataset
        if domain is None:
            if len(self.domains) != 1:
                raise ValueError("the stepped signals lie in several clock "
                                 "domains (%s): give the domain"
                                 % ", ".join(self.domains))
            domain = next(iter(self.domains))
        if domain not in self.domains:
            raise ValueError("no stored signal in clock domain %r; the run "
                             "has: %s" % (domain, ", ".join(self.domains)))
        names = [n for n in self._ticks[0] if self._domain[n] == domain]
        xd, xname = self._x(names[0], x)
        units = {"time": "s"} if x == "time" else {}
        params, step_params = self._dataset_params()
        if not self.step:
            signals = {n: self._values[0][n] for n in names}
            return dataset(xname, xd, signals, step_params, params, units=units)
        runs = range(len(self._runs))
        grids = [self._x(names[0], x, run)[0] for run in runs]
        if any(g.shape != xd.shape or not np.array_equal(g, xd) for g in grids):
            # the runs lie on different grids (a stepped clock, a run length
            # per step): a ragged dataset, one array per run. A goal function
            # reduces each run on its own points; an expression over all runs
            # at once is refused by make_traces. Refusing the dataset itself
            # was the rule until 2026-12-05 and was REPLACED (Anton)
            signals = {n: [np.asarray(self._values[r][n]) for r in runs]
                       for n in names}
            return dataset(xname, grids, signals, step_params, params, units=units)
        signals = {n: np.vstack([self._values[r][n] for r in runs]) for n in names}
        return dataset(xname, xd, signals, step_params, params, units=units)

    def _dataset_params(self):
        """``(params, step_params)`` of a dataset of this result (Specs
        21.3.b): a parameter with the same value in every run is a
        parameter of the dataset; one whose value differs between runs,
        the stepped parameter and every parameter computed from it, has
        one value per run."""
        params, step_params = {}, dict(self.step_params)
        names = set()
        for values in self._params:
            names.update(values)
        for name in sorted(names):
            if name in step_params:
                continue
            per_run = [values.get(name) for values in self._params]
            if any(v is None for v in per_run):
                continue                       # not resolved in every run
            if all(v == per_run[0] for v in per_run):
                params[name] = per_run[0]
            else:
                step_params[name] = per_run
        return params, step_params

    @property
    def clock_errors(self) -> dict:
        """``{domain: (ticks, largest |e|/T)}`` of the clock domains whose
        timing error left the bound |e| < T/2 of Specs 18.3, over every
        run of this result: the number of ticks on which it did and the
        largest |e|/T reached (Specs 18.3.1). Empty when every error
        stayed inside the bound, which it does in any design whose
        jitter is small against the period. The error itself is used as
        the signal gives it, so a run with counts here has simulated a
        clock the model of Specs 18.3 does not cover."""
        out = {}
        for run in self._every:
            for domain, (n, worst) in run.clock_errors.items():
                was = out.get(domain, (0, 0.0))
                out[domain] = (was[0] + n, max(was[1], worst))
        return out

    def _kernel_text(self, total):
        """How the runs got their kernels: compiled, loaded from the disk, or
        taken from an earlier run of this process."""
        compiled = sum(1 for r in self._every
                       if r.compile_seconds and not r.compile_cached)
        loaded = sum(1 for r in self._every if r.compile_cached)
        parts = []
        if compiled:
            parts.append("%d compiled" % compiled)
        if loaded:
            parts.append("%d loaded from the cache" % loaded)
        reused = total - compiled - loaded
        if reused:
            parts.append("%d reused" % reused)
        return "%d runs: %s" % (total, ", ".join(parts))

    def report(self, head=None) -> str:
        """The report of the run instruction (Anton, 2026-11-19): the runs,
        the mode, the times, the ticks and the slowdown, the simulation
        time per tick over the master tick (1 is real time). A domain
        whose timing error left its bound gets a line of its own (Specs
        18.3.1)."""
        n = len(self._runs)
        total = len(self._every)
        head = head or "runSystem %s" % Path(self.script).name
        if self.step and len(self.step_params) > 1:
            runs = "%d runs (array: %s)" % (n, ", ".join(self.step_params))
        elif self.step:
            name = next(iter(self.step_params))
            values = self.step_params[name]
            runs = "%d runs (%s = %.4g ... %.4g)" % (n, name, values[0], values[-1])
        else:
            runs = "1 run"
        if self.averages > 1:
            runs = "%s x %d averages" % (runs, self.averages)
        per_tick = self.seconds / self.total_ticks if self.total_ticks else 0.0
        ticks = "{:,}".format(self.total_ticks)
        if total > 1:
            ticks += "   (%d x %s, hyperperiod %d)" % (total, "{:,}".format(self.ticks),
                                                     self.hyperperiod)
        else:
            ticks += "   (hyperperiod %d)" % self.hyperperiod
        if self.mode == "jit":
            compiled = self._kernel_text(total)
        else:
            compiled = "python mode"
        slowdown = per_tick / self.master_tick if self.master_tick else 0.0
        serial_kernels = ("(kernels, %s)" % compiled if self.mode == "jit"
                          else "(python mode)")
        if self.processes > 1:
            # the runs overlapped: the ticks of the runs add up, their times
            # do not. Every time is derived from the wall clock of the whole
            # instruction (Anton, 2026-12-12)
            wall_tick = self.runtime / self.total_ticks if self.total_ticks else 0.0
            wall_slowdown = wall_tick / self.master_tick if self.master_tick else 0.0
            lines = [
                "%s: %s, mode %s%s" % (head, runs, self.mode,
                                       " (%s)" % self.reason if self.reason else ""),
                "  total runtime            : %.2f s   (wall clock)" % self.runtime,
                "  processes                : %d" % self.processes,
                "  kernels                  : %s" % compiled,
                "  total number of ticks    : %s" % ticks,
                "  time per tick            : %s   (total runtime / total ticks)"
                % _si_time(wall_tick),
                "  slowdown, per tick / Ts  : %.3g   (Ts = %s)" % (
                    wall_slowdown, _si_time(self.master_tick)),
                "  stored: %s" % (", ".join(sorted(self._ticks[0])) or "nothing")]
        else:
            lines = [
                "%s: %s, mode %s%s" % (head, runs, self.mode,
                                       " (%s)" % self.reason if self.reason else ""),
                "  total runtime            : %.2f s" % self.runtime,
                "  setup time               : %.2f s   (library files, build)" % self.setup_seconds,
                "  compilation time         : %.2f s   %s" % (self.compile_seconds, serial_kernels),
                "  simulation time          : %.2f s" % self.seconds,
                "  total number of ticks    : %s" % ticks,
                "  simulation time per tick : %s" % _si_time(per_tick),
                "  slowdown, per tick / Ts  : %.3g   (Ts = %s)" % (
                    slowdown, _si_time(self.master_tick)),
                "  stored: %s" % (", ".join(sorted(self._ticks[0])) or "nothing")]
        for domain, (count, worst) in sorted(self.clock_errors.items()):
            lines.append("  WARNING: the timing error of clock domain %s left "
                         "its bound |e| < T/2 on %s tick%s, up to |e| = %.3g T"
                         % (domain, "{:,}".format(count),
                            "" if count == 1 else "s", worst))
        return "\n".join(lines)

    def __repr__(self):
        return "SystemResult(%s, ticks=%d, mode=%s, runs=%d, traces=%s)" % (
            self.script, self.ticks, self.mode, len(self._runs), sorted(self.traces))


def _si_time(seconds) -> str:
    """A time with an SI prefix, three significant digits: 200 ns."""
    for scale, unit in ((1.0, "s"), (1e-3, "ms"), (1e-6, "us"), (1e-9, "ns"), (1e-12, "ps")):
        if abs(seconds) >= scale:
            return "%.3g %s" % (seconds / scale, unit)
    return "%.3g s" % seconds


def _domain_of(system, fn, seen=()):
    """The clock domain a function fires in: its own for a clocked
    function; for an algebraic one the domains of its sources, joined
    with "+" when there are several (it fires when any source fires)."""
    if fn.kind == "clocked":
        return fn.domain
    found = set()
    for src in system.sources_of(fn):
        if src not in seen:
            found.add(_domain_of(system, src, seen + (fn,)))
    return "+".join(sorted(d for d in found if d)) or ""


def _system_dataset(obj):
    """``sl.make_traces(R1, ...)`` on a result whose stored signals lie in
    one clock domain (Specs 6.9.5); with several, the domain must be named
    with ``R1.dataset("CK1")``."""
    if not isinstance(obj, SystemResult):
        return None
    if len(obj.domains) == 1:
        return obj.dataset()
    print("Error: the stored signals lie in several clock domains (%s): "
          "give the domain, as in R1.dataset(\"%s\")"
          % (", ".join(obj.domains), next(iter(obj.domains))))
    return None


from SLiCAP.SLiCAPtraces import register_dataset_adapter as _register
_register(_system_dataset)
del _register


def _load_script(script):
    """Import the run script *script* ("osc", "osc.py" or a path, relative
    to the project root, the working directory) and return (module, path)."""
    import importlib.util
    import sys
    path = Path(script)
    if path.suffix != ".py":
        path = path.with_suffix(".py")
    if not path.is_file():
        raise FileNotFoundError("run script %s not found; the instruction file "
                                "creates it with sl.makeCircuit(\"sch/%s.system_sch\")"
                                % (path, path.stem))
    root = str(path.resolve().parent)
    if root not in sys.path:
        sys.path.insert(0, root)              # for the project's lib/<Name>.py
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not hasattr(module, "build"):
        raise ValueError("%s is not a run script: it has no build()" % path)
    return module, path


def _execute(script, build, ticks=None, t_end=None, store=(), resume=False,
             jit="auto", results=None, stem=None, signals=None, params=None,
             step=None, averages=1, each=None):
    """Build, store, run: the core of runSystem(), runSpectrum() and
    run_main(). *signals* is the script's SIGNALS table, ``{name:
    "block.output"}``: a stored signal is named by the label of its wire or
    by the output itself; the traces carry the names asked for. *params*
    are the values of the run, *step* the step dictionary (Specs 10.4.7):
    one build and one run per step value. The script builds its filter
    designs itself (Specs 10.3.1); a ``designs`` argument that passed them
    from the instruction file was REPLACED (2026-11-18).

    *each* is given by runSpectrum() only. The run of every step value is
    then made *averages* times, with the sequence of every noise source
    another one each time, and ``each(index of the step value, system,
    result, asked)`` is called after every run. The first run of every step
    value is kept in the returned result; the records of the others are
    dropped after the call."""
    import os
    import pickle
    # runs that wait for a worker write their files first: the results folder
    # then follows the order of the instructions (PARALLEL.md 7.l)
    _finish_pending()
    stem = stem or Path(script).stem
    results = results if results is not None else ini.results_path
    os.makedirs(results, exist_ok=True)
    values, step_info = _step_runs(params, step, resume)
    # the records that are in memory at the same time: the kept runs, and
    # with averages the working one
    in_memory = len(values) + (1 if averages > 1 else 0)
    import time
    t_start = time.time()
    kept, others, asked = [], [], None
    for i, run_params in enumerate(values):
        copy = None
        for r in range(averages):
            run_stem = stem if step is None else "%s_s%d" % (stem, i)
            if each is not None:
                run_stem = "%s_a%d" % (run_stem, r)
            if copy is not None:
                # the averages of a step value run on copies of one built
                # system: building it again is much slower (PARALLEL.md 16.t)
                prepared = (pickle.loads(copy[0]),) + copy[1:]
            else:
                prepared = _prepare_run(
                    build, run_params, ticks, t_end, store, signals,
                    in_memory if (i, r) == (0, 0) else None,
                    each is not None)
                if averages > 1:
                    copy = _copy_of(prepared)
            system, result, asked = _run_prepared(prepared, resume, results,
                                                  run_stem, jit, r)
            if each is not None:
                each(i, system, result, asked)
            if r == 0:
                if kept:
                    _share_ticks(kept[0][1], result)
                kept.append((system, result))
            else:
                result.traces, result.time = {}, None
                others.append(result)
    return _collect(script, kept, others, asked, step_info,
                    time.time() - t_start, averages, results, stem)


def _copy_of(prepared):
    """``prepared`` of ``_prepare_run`` with the system as bytes, or None for
    a system that cannot be copied: its runs are then built one by one."""
    import pickle
    system, asked, n_ticks, by_time = prepared
    try:
        return (pickle.dumps(system, -1), asked, n_ticks, by_time)
    except Exception:
        return None


def _finish_pending():
    """Wait for the runs that workers are making (PARALLEL.md section 7)."""
    import sys
    parallel = sys.modules.get("SLiCAP.SLiCAPparallel")
    if parallel is not None:
        parallel.finish_all()


def _step_runs(params, step, resume):
    """The parameter values of every run of an instruction, and the step
    ``(names, rows)``, None for a run without step."""
    if step is None:
        return [dict(params or {})], None
    names, rows = _step_values(step)
    if resume:
        raise ValueError("a stepped run cannot be resumed")
    values = [dict(params or {}, **{n: float(v) for n, v in zip(names, row)})
              for row in rows]
    return values, (names, rows)


def _collect(script, kept, others, asked, step_info, runtime, averages,
             results, stem):
    """The result of an instruction from its runs, and the signals file.
    *kept* are the ``(system, result)`` pairs of the runs in the result."""
    import os
    (system, result), rest = kept[0], kept[1:]
    out = SystemResult(script, system, result, asked, step=step_info,
                       runs=rest, runtime=runtime, averages=averages,
                       others=others)
    # per signal the integer master ticks and the values (Specs 6.9.6); a
    # stepped run keeps one block per run
    arrays = {}
    for i in range(len(kept)):
        tag = "" if len(kept) == 1 else ":run%d" % i
        for sig in out._ticks[i]:
            arrays[sig + tag + ":tick"] = out._ticks[i][sig]
            arrays[sig + tag + ":value"] = out._values[i][sig]
    if step_info is not None:
        names, rows = step_info
        for j, n in enumerate(names):
            arrays[n + ":step"] = np.asarray(rows, dtype=float)[:, j]
    np.savez(os.path.join(results, stem + ".signals.npz"), **arrays)
    return out


def _averages(value):
    """The number of averages as an integer of at least 1."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = 0
    if number != value or number < 1:
        raise ValueError("averages=%r: the number of averages must be a whole "
                         "number of at least 1" % (value,))
    return number


def _available_memory():
    """The memory a program can still use, in bytes, or None when the
    system does not tell. Linux: MemAvailable of /proc/meminfo. Windows:
    the available physical memory."""
    try:
        with open("/proc/meminfo") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    try:
        import ctypes

        class _Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                        ("total_phys", ctypes.c_ulonglong),
                        ("avail_phys", ctypes.c_ulonglong),
                        ("total_page", ctypes.c_ulonglong),
                        ("avail_page", ctypes.c_ulonglong),
                        ("total_virtual", ctypes.c_ulonglong),
                        ("avail_virtual", ctypes.c_ulonglong),
                        ("avail_extended", ctypes.c_ulonglong)]
        status = _Status()
        status.length = ctypes.sizeof(_Status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return int(status.avail_phys)
    except (AttributeError, OSError, ImportError):
        pass
    return None


#: The part of the available memory that the records of one instruction may
#: take. The rest is for the editor and the other programs.
_MEMORY_SHARE = 0.5


def _check_memory(system, n_ticks, records, averaged, memory=None):
    """Refuse a run whose records do not fit in memory, before it starts
    (Anton, 2026-12-10: records of 10 million samples and four signals,
    16 of them, needed more than the 30 GB of the machine, and the program
    was killed without a message).

    In words, with the numbers measured on 2026-12-10. One record takes 32
    bytes per sample of a stored signal: its tick, its value, its time and
    the value in its trace. A noise source holds its sequence, 8 bytes per
    sample. With a driven reference clock the record has its own time, 16
    bytes per sample. *records* is the number of records in memory at the
    same time. Beside them, a spectrum (*averaged*) takes 64 bytes per
    sample for the transform of one signal, and a system run stacks the
    values of its runs into one dataset, 8 bytes per sample.

    *memory*, a list, receives the bytes of one record."""
    def samples(fn):
        dom = _domain_of(system, fn)
        period = (system.clocks.period(dom)
                  if dom in system.clocks.domains else 1)
        return int(n_ticks) // max(int(period), 1) + 1

    sizes = [samples(fn) for fn, _out in system.stored]
    if not sizes:
        return
    noise = sum(samples(fn) for fn in system.functions
                if getattr(fn, "waveform", None) == "noise")
    per_record = 32 * sum(sizes) + 8 * noise
    if system.clock_source is not None:
        per_record += 16 * max(sizes)
    if memory is not None:
        memory.append(per_record)
    needed = records * per_record
    needed += 64 * max(sizes) if averaged else 8 * sum(sizes) * records
    available = _available_memory()
    if available is None or needed <= _MEMORY_SHARE * available:
        return
    raise ValueError(
        "the records need about %.1f GB and %.1f GB are available. The run "
        "is not started. Take a shorter run, fewer stored signals or fewer "
        "step values. Closing plot windows that show data of previous runs "
        "frees memory too. (%d stored signal%s of up to %s samples.)"
        % (needed / 1e9, available / 1e9, len(sizes),
           "" if len(sizes) == 1 else "s", "{:,}".format(max(sizes))))


def _share_ticks(first, result):
    """Let the signals of *result* use the tick arrays of *first* where they
    are equal. The samples of every realization lie on the same master
    ticks, so one array serves all of them."""
    for name, (ticks, values) in list(result.traces.items()):
        reference = first.traces.get(name)
        if reference is None:
            continue
        if ticks.shape == reference[0].shape and np.array_equal(ticks, reference[0]):
            result.traces[name] = (reference[0], values)


def _prepare_run(build, run_params, ticks, t_end, store, signals,
                 check=None, averaged=False, memory=None):
    """Build the system of one run and register its stored signals. Returns
    ``(system, asked, number of ticks, t_end by time or None)``. With
    *check*, the number of records in memory at the same time, the memory is
    checked first (``_check_memory``)."""
    try:
        system = build(params=run_params)
    except TypeError as exc:
        if "params" not in str(exc):
            raise
        # a script from before the parameter round, or a hand-written
        # one: it runs without values, it cannot take any
        if run_params:
            raise TypeError("the run script takes no parameters: regenerate it "
                            "(the Create run script instruction, or "
                            "makeCircuit)") from exc
        system = build()
    if (ticks is None) == (t_end is None):
        raise ValueError("give the run length as ticks or as t_end")
    # the run length of THIS run: a number, or an expression in the
    # parameters of the run, resolved per step value (Specs 21.2.a)
    ticks = _run_length(system, ticks, "ticks")
    t_end = _run_length(system, t_end, "t_end")
    n_ticks = ticks
    by_time = None
    if n_ticks is None:
        n_ticks = int(round(float(t_end) / system.clocks.master_tick))
    if int(n_ticks) < 1:
        raise ValueError("the run length is %d master ticks; a run needs at "
                         "least one (the master tick is %g s)"
                         % (int(n_ticks), system.clocks.master_tick))
    if ticks is None and system.clock_source is not None:
        # the tick duration follows a signal: the run stops by time, and the
        # tick count is a cap of twice the nominal (Specs 15.2). The cap is
        # applied AFTER the refusal above: every system clock is driven
        # since 2026-12-01, and 2 n + 1 turned a t_end of no ticks into a
        # run of one
        by_time = float(t_end)
        n_ticks = 2 * n_ticks + 1
    if isinstance(store, str):
        store = [store]
    asked = _store(system, store, signals)
    if check is not None:
        _check_memory(system, n_ticks, check, averaged, memory)
    return system, asked, n_ticks, by_time


def _build_and_run(build, run_params, ticks, t_end, store, signals, resume,
                   results, run_stem, jit, realization=0, check=None):
    """One run of a run instruction, made in this process. *realization* is
    the index of this run among the averages of a spectrum. *check* is
    ``(records, averaged)`` for the memory check. Returns
    ``(system, result, asked)``."""
    records, averaged = check if check is not None else (None, False)
    prepared = _prepare_run(build, run_params, ticks, t_end, store, signals,
                            records, averaged)
    return _run_prepared(prepared, resume, results, run_stem, jit, realization)


def _run_prepared(prepared, resume, results, run_stem, jit, realization=0):
    """Run a system that ``_prepare_run`` has built. Returns ``(system,
    result, asked)``."""
    system, asked, n_ticks, by_time = prepared
    system.realization = realization
    start = load_state(system, results, run_stem) if resume else 0
    result = run(system, start + n_ticks, results=results, stem=run_stem,
                 start=start, jit=jit, t_end=by_time)
    result.traces = {asked.get(k, k): v for k, v in result.traces.items()}
    return system, result, asked


def _run_length(system, value, what):
    """The run length *value* (``ticks`` or ``t_end``, as *what* says) as a
    number: a number as it is, a text in SLiCAP notation, or an expression
    in the parameters of the run, resolved in the scope of *system*
    (Specs 21.2). ``ticks`` must be a whole number of at least 1, ``t_end``
    a positive time. None stays None."""
    if value is None:
        return None
    if isinstance(value, str):
        from SLiCAP.SLiCAPlex import _scale_float
        try:
            value = _scale_float(value.strip())
        except ValueError:
            if system.scope is None:
                raise ValueError("%s=%r names parameters, but the run script "
                                 "keeps no parameters: regenerate it (the "
                                 "Create run script instruction, or "
                                 "makeCircuit)" % (what, value)) from None
            value = system.scope(value, what)
    value = float(value)
    if what == "ticks":
        if value != int(round(value)) or value < 1:
            raise ValueError("ticks=%g: the run length in master ticks must be "
                             "a whole number of at least 1" % value)
        return int(round(value))
    if value <= 0.0:
        raise ValueError("t_end=%g: the run length must be a positive time" % value)
    return value


def _store(system, store, signals):
    """Register the stored signals of a run on *system*: ``{"block.output":
    name asked for}``."""
    signals = dict(signals or {})
    asked = {}
    for name in store:
        ref = signals.get(str(name), str(name))
        fn_name, _, out = ref.rpartition(".")
        if not fn_name or (signals and ref not in signals.values()):
            raise ValueError("unknown signal %r; the diagram has: %s"
                             % (name, ", ".join(signals) or "none"))
        fn = system[fn_name]
        if fn.kind == "algebraic" and not system.sources_of(fn):
            # a constant (Specs 6.1.3): a held value that never fires
            raise ValueError("%r is the output of %s, a held value that "
                             "never changes: there is nothing to record"
                             % (name, fn_name))
        system.store(fn_name, out)
        # against the net's KEY, not against "block.output": a named net
        # is the key of its trace (Specs 18.12.1), and the alias asked for
        # in the instruction must still find it
        asked[system.net(fn_name, out).key] = str(name)
    return asked


def runSystem(script, ticks=None, t_end=None, store=(), resume=False,
              jit="auto", results=None, stem=None, params=None, step=None):
    """Run the system of a diagram: the instruction of the system dialect
    (SystemExtensionSpecs.md 6.3, 8.3).

    :param script: the run script the editor wrote into the project root,
                   by stem ("osc"), file name or path relative to the
                   project root
    :type script: str

    :param ticks: the run length in master ticks: a number, or a text with
                  a number in SLiCAP notation or an expression in the
                  parameters of the run, resolved per step value
    :type ticks: int, str

    :param t_end: the run length in seconds, instead of *ticks*, given as
                  *ticks* is: ``t_end="T_run"``
    :type t_end: float, str

    :param store: the signals to store by their names in the diagram:
                  the label of the wire, or ``"<block>.<output>"``, which
                  a script may always use (the script's SIGNALS table);
                  the result holds one trace per signal under the name
                  asked for
    :type store: list, str

    :param resume: True continues from the state file of the last run of
                   this script (Specs 8.3.1); the run length then counts
                   from there
    :type resume: bool

    :param jit: "auto" compiles the tick program when every function has
                kernels and numba is installed; False runs plain Python
    :type jit: str, bool

    :param results: the results folder, default ``ini.results_path``
    :type results: str

    :param stem: the file stem of the state, stop and signal files in the
                 results folder, default the script's stem
    :type stem: str

    :param params: values of parameters for this run, ``{"tau": 30}``, on
                   top of the sheet's parameter table (Specs 10.4.7)
    :type params: dict

    :param step: a parameter step as for an NGspice instruction,
                 ``{"param": "tau", "method": "lin", "start": 20, "stop":
                 30, "num": 5}`` (``lin``, ``log`` or ``list``): one run
                 per value, the traces labelled with the value
    :type step: dict

    :return: the report of the run, the clock domains and the stored
             signals (SystemExtensionSpecs.md 6.9)
    :rtype: SystemResult

    :Example:

    >>> R1 = sl.runSystem("osc", ticks=20000, store=["fdev", "out"])
    >>> R1.traces["fdev"]                      # against time
    >>> R1.trace("fdev", x="sample")           # against its sample index
    >>> T1 = sl.make_traces(R1.dataset("ref", x="tick"), ["fdev - out"])
    """
    import sys
    module, path = _load_script(script)
    signals = getattr(module, "SIGNALS", None)
    # a continuation reads the state of the run before it: it is made here
    if not resume:
        from SLiCAP import SLiCAPparallel
        if SLiCAPparallel.run_slots() > 1:
            caller = sys._getframe(1)
            where = "%s, line %d" % (caller.f_code.co_filename, caller.f_lineno)
            return SLiCAPparallel.submit(
                path, module.build, ticks, t_end, store, jit, results, stem,
                signals, params, step, where)
    result = _execute(path, module.build, ticks, t_end, store, resume, jit,
                      results, stem, signals, params, step)
    print(result.report())
    return result


def _spectrum_domain(run, signals):
    """The clock domain of the signals of a spectrum: one spectrum has one
    frequency axis."""
    domains = sorted({run._domain[name] for name in signals})
    if len(domains) != 1:
        raise ValueError("runSpectrum: the signals lie in several clock "
                         "domains (%s). Give signals of one domain, and put "
                         "the others in store=" % ", ".join(domains))
    return domains[0]


def _spectrum_of(system, result, asked, script, signals, window, order, start,
                 stop):
    """The squared density spectrum of the signals of one run: the frequency
    axis and ``{signal: spectrum}``. A worker makes it, so that only these
    travel to the caller (PARALLEL.md 16.i)."""
    from SLiCAP.SLiCAPtraces import makeSpectrum
    run = SystemResult(script, system, result, asked)
    data = run.dataset(_spectrum_domain(run, signals))
    one = makeSpectrum(data, signals, window, order, start, stop,
                       density=True)
    return (np.asarray(one.x_data),
            {name: np.array(one.signals[name]) for name in signals})


def _add_spectrum(sums, i, spectrum):
    """Add the spectrum of one run to the running sum of step value *i*."""
    frequency, spectra = spectrum
    if i not in sums:
        sums[i] = (frequency, spectra)
        return
    grid, total = sums[i]
    if grid.shape != frequency.shape or not np.allclose(grid, frequency):
        raise ValueError("runSpectrum: the runs ended at different "
                         "lengths, so their spectra cannot be averaged")
    for name in total:
        total[name] += spectra[name]


def runSpectrum(script, signals, ticks=None, t_end=None, averages=1, store=(),
                window="hanning", order=None, start=None, stop=None,
                density=True, jit="auto", results=None, stem=None, params=None,
                step=None):
    """The averaged spectral density of a system run.

    The system is run *averages* times, with the sequence of every noise
    source another one in each run. Each run is transformed with
    ``sl.makeSpectrum()`` and its squared density is added to a running
    sum. The result is the mean. Its bin width is one over the length of
    one run, and the scatter of a noise floor drops by one over the square
    root of *averages*. Only one record is in memory at a time, apart from
    the first run of every step value, which is kept in the result.

    :param script: the run script, as for :func:`runSystem`
    :type script: str

    :param signals: the signals to transform, by their names in the
                    diagram. They lie in one clock domain
    :type signals: list, str

    :param ticks: the length of one run, as for :func:`runSystem`
    :type ticks: int, str

    :param t_end: the length of one run in seconds, instead of *ticks*
    :type t_end: float, str

    :param averages: the number of runs
    :type averages: int

    :param store: further signals to keep in the record of the first run,
                  not transformed
    :type store: list, str

    :param window: the FFT window, as for ``sl.makeSpectrum()``
    :type window: str

    :param order: the shape of the gaussian window
    :type order: float, NoneType

    :param start: the first time to transform, to leave the settling out
    :type start: str, float, NoneType

    :param stop: the last time, as *start*
    :type stop: str, float, NoneType

    :param density: True for a squared density per Hz, "amplitude" for an
                    amplitude density per square root of Hz. The mean is
                    taken of the squared densities in both cases
    :type density: bool, str

    :param jit: as for :func:`runSystem`
    :type jit: str, bool

    :param results: the results folder, default ``ini.results_path``
    :type results: str

    :param stem: the file stem in the results folder, default the script's
    :type stem: str

    :param params: values of parameters, as for :func:`runSystem`
    :type params: dict

    :param step: a parameter step, as for :func:`runSystem`: one averaged
                 spectrum per value
    :type step: dict

    :return: the spectra, a frequency-domain dataset as
             ``sl.makeSpectrum()`` gives it. Its attribute ``record`` is
             the result of the first run (of every step value), as
             :func:`runSystem` returns it. ``results/<stem>.signals.npz``
             holds the same record
    :rtype: SLiCAPtraces.dataset

    :Example:

    >>> SP1 = sl.runSpectrum("pll", ["out"], t_end="T_run", averages=16,
    ...                      start="1m")
    >>> T1 = sl.make_traces(sl.makeDataset({"PLL": SP1}), ["dB_10(PLL.out)"])
    >>> TR1 = SP1.record.traces                # the first run, against time
    """
    from SLiCAP.SLiCAPtraces import dataset
    averages = _averages(averages)
    if density is not True and density != "amplitude":
        raise ValueError("runSpectrum: density is True or \"amplitude\"; the "
                         "mean of complex amplitude spectra is not defined")
    signals = [signals] if isinstance(signals, str) else list(signals or ())
    if not signals:
        raise ValueError("runSpectrum: give at least one signal to transform")
    store = [store] if isinstance(store, str) else list(store or ())
    recorded = signals + [name for name in store if name not in signals]
    module, path = _load_script(script)
    sums = {}                # step value index -> (frequency, {signal: sum})

    reduce = functools.partial(_spectrum_of, script=script, signals=signals,
                               window=window, order=order, start=start,
                               stop=stop)

    def add(i, system, result, asked):
        _add_spectrum(sums, i, reduce(system, result, asked))

    from SLiCAP import SLiCAPparallel
    record = None
    if SLiCAPparallel.run_slots() > 1:
        record = SLiCAPparallel.run_averages(
            path, module.build, ticks, t_end, recorded,
            getattr(module, "SIGNALS", None), jit, results, stem, params,
            step, averages, reduce, lambda i, data: _add_spectrum(sums, i, data))
    if record is None:
        record = _execute(path, module.build, ticks, t_end, recorded, False,
                          jit, results, stem, getattr(module, "SIGNALS", None),
                          params, step, averages, each=add)
    grids = [sums[i][0] for i in range(len(sums))]
    spectra = {}
    for name in signals:
        rows = [sums[i][1][name] / averages for i in range(len(sums))]
        if density == "amplitude":
            rows = [np.sqrt(row) for row in rows]
        spectra[name] = rows
    # one curve; or one per step value, stacked when they share their
    # frequencies and ragged when they do not (a stepped clock or run length)
    same = all(g.shape == grids[0].shape and np.allclose(g, grids[0])
               for g in grids)
    frequency = grids[0] if same else grids
    for name, rows in spectra.items():
        if not record.step:
            spectra[name] = rows[0]
        elif same:
            spectra[name] = np.vstack(rows)
    run_params, step_params = record._dataset_params()
    out = dataset("frequency", frequency, spectra, step_params, run_params,
                  units={"frequency": "Hz"})
    out.record = record
    print(record.report(head="runSpectrum %s" % path.name))
    return out


def run_main(build, argv, stem="system", signals=None):
    """The command-line run of a run script: ``python <stem>.py <ticks>
    <signal> ...`` from the project root, or ``--t-end <seconds>`` instead
    of the ticks; ``--python`` keeps the plain-Python mode, ``--resume``
    continues the last run. The signals go to results/<stem>.signals.npz
    and the state to results/<stem>.state.npz (Specs 8.3). The library
    files of the diagram load the project themselves (``load_designs``)."""
    import argparse
    parser = argparse.ArgumentParser(
        prog="python %s.py" % stem,
        description="Run the system of the diagram and store signals.")
    parser.add_argument("ticks", nargs="?", type=int,
                        help="run length in master ticks")
    parser.add_argument("signals", nargs="*",
                        help="signals to store, <block>.<output>")
    parser.add_argument("--t-end", help="run length in seconds: a number or "
                        "an expression in the parameters of the run")
    parser.add_argument("--python", action="store_true",
                        help="plain Python, no compilation")
    parser.add_argument("--resume", action="store_true",
                        help="continue from the state file of the last run")
    parser.add_argument("--results", default=ini.results_path,
                        help="results folder (default: the project's)")
    parser.add_argument("--param", action="append", default=[], metavar="NAME=VALUE",
                        help="a parameter value for this run, repeatable")
    args = parser.parse_args(argv)
    params = {}
    for item in args.param:
        name, sep, value = item.partition("=")
        if not sep or not name.strip():
            parser.error("--param takes NAME=VALUE, not %r" % item)
        params[name.strip()] = value.strip()
    result = _execute(stem, build, args.ticks, args.t_end, args.signals,
                      args.resume, False if args.python else "auto",
                      args.results, stem, signals, params)
    print(result.report(head=stem))
    return result
