"""Generator of the tick program (SystemExtensionSpecs.md 4.7,
SystemExtensionDesign.md 9.1).

From a ``System`` and its ``Schedule`` the generator writes the source
of a self-contained Python module: the kernels of the functions, copied
from their modules, and one function ``block(n, t0, ...)`` that runs
*n* master ticks with the hyperperiod written out as straight-line
code. Every signal is a local variable, every state vector an array
argument, every parameter an argument. There is no lookup of a wire or
a function during the run.

The program runs in plain Python as it is. When every function has
kernels and numba is installed, the same source is compiled with
``numba.njit`` before the first tick. A function without kernels is
driven by its methods inside the program, which is Python but not
compilable; the program then reports it.
"""

import hashlib
import importlib.util
import inspect
import keyword
import os
import re
import sys
import textwrap
import types

import numpy as np

from .net import resolve as _resolve_nets

_IDENT = re.compile(r"[^0-9a-zA-Z_]")

#: The compiled ``block`` of the programs of this session, by source text.
#: A program is self-contained: every state, parameter and noise sample
#: is an ARGUMENT, so two programs with the same source are the same code
#: and the second one needs no compilation. That is the case for the K runs
#: of ``runSpectrum()`` and for a step over a parameter that is only an
#: argument. A program with another source misses and compiles. The cache
#: keeps the last few programs, so a session that changes its system does
#: not hold them all.
_COMPILED = {}
_COMPILED_MAX = 8

#: The compiled programs on disk (PARALLEL.md 16.aa to 16.ac). The source of
#: a program is written to a file named by the hash of the source, and numba
#: keeps the compiled code next to that file. Another process that runs the
#: same program loads it and does not compile. A program with another source
#: has another file, so an old compile is never loaded for it. The folder
#: belongs to the user. The newest ``_DISK_MAX`` programs are kept.
_DISK_MAX = 20


def _disk_folder():
    """The folder of the compiled programs, made if it is not there. None
    when it cannot be made or written: the program is then compiled in
    memory only."""
    import SLiCAP.SLiCAPconfigure as ini
    folder = os.path.join(ini.app_folder(), "cache")
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        return None
    return folder if os.access(folder, os.W_OK) else None


def _disk_module(source, folder):
    """The module of the file of *source* in *folder*, written if it is not
    there. The file is written under another name and then renamed, so that
    another process never reads half of it."""
    name = "tick_" + hashlib.sha256(source.encode("utf-8")).hexdigest()[:24]
    path = os.path.join(folder, name + ".py")
    if not os.path.exists(path):
        temporary = "%s.%d.tmp" % (path, os.getpid())
        with open(temporary, "w", encoding="utf-8") as f:
            f.write(source)
        os.replace(temporary, path)
        _prune(folder, keep=name)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _prune(folder, keep):
    """Remove the oldest programs, and their compiled code, beyond the
    newest ``_DISK_MAX``. The program *keep* stays."""
    files = [f for f in os.listdir(folder)
             if f.startswith("tick_") and f.endswith(".py")]
    if len(files) <= _DISK_MAX:
        return
    files.sort(key=lambda f: os.path.getmtime(os.path.join(folder, f)))
    cache = os.path.join(folder, "__pycache__")
    for f in files[:len(files) - _DISK_MAX]:
        stem = f[:-3]
        if stem == keep:
            continue
        try:
            os.remove(os.path.join(folder, f))
            for g in os.listdir(cache):
                if g.startswith(stem + "."):
                    os.remove(os.path.join(cache, g))
        except OSError:
            pass        # another process removed it first


def _ident(name):
    """A valid identifier made from a function name."""
    s = _IDENT.sub("_", str(name))
    if not s or s[0].isdigit() or keyword.iskeyword(s):
        s = "_" + s
    return s


def _literal(value):
    """Python source of a plain parameter value."""
    if isinstance(value, (bool, np.bool_)):
        return "True" if value else "False"
    if isinstance(value, (int, np.integer)):
        return repr(int(value))
    if isinstance(value, (float, np.floating)):
        return repr(float(value))
    raise TypeError("not a literal: %r" % (value,))


class KernelSource:
    """Collects the source of the kernels and of the module-level
    functions and constants they use, so that the program is one
    self-contained module."""

    def __init__(self):
        self.functions = []      # (name, source) in dependency order
        self.imports = set()
        self.constants = {}      # name -> literal source
        self._done = set()

    def add(self, fn):
        """Add function *fn* and what it references; returns its name
        in the program."""
        key = (fn.__module__, fn.__qualname__)
        if key in self._done:
            return fn.__name__
        self._done.add(key)
        try:
            # A kernel made at run time, for a function whose number of
            # pins is a parameter (float.Mux), carries its own source.
            src = getattr(fn, "kernel_source", None) or inspect.getsource(fn)
        except (OSError, TypeError):
            raise ValueError(
                "kernel %s.%s: source not available (a kernel must be a "
                "function in a module file)" % key) from None
        src = textwrap.dedent(src)
        # drop decorators: the program decides about compilation
        body = src.lstrip()
        while body.startswith("@"):
            body = body.split("\n", 1)[1]
        g = fn.__globals__
        for name in fn.__code__.co_names:
            if name not in g:
                continue              # a builtin or an attribute name
            value = g[name]
            if isinstance(value, types.FunctionType):
                if getattr(value, "python_only", False):
                    # a Python function the kernel reaches through object
                    # mode (scipy inside): imported, never compiled
                    self.imports.add("from %s import %s"
                                     % (value.__module__, name))
                elif value.__module__ == fn.__module__:
                    self.add(value)
                else:
                    self.imports.add("from %s import %s"
                                     % (value.__module__, name))
            elif isinstance(value, types.ModuleType):
                self.imports.add("import %s as %s" % (value.__name__, name))
            elif isinstance(value, (bool, int, float, np.integer,
                                    np.floating)):
                self.constants[name] = _literal(value)
            elif isinstance(value, types.BuiltinFunctionType):
                mod = getattr(value, "__module__", None) or "builtins"
                if mod != "builtins":
                    self.imports.add("from %s import %s" % (mod, name))
            elif isinstance(value, type):
                if value.__module__ != "builtins":
                    self.imports.add("from %s import %s"
                                     % (value.__module__, name))
            else:
                # any other object the kernel names (numba's objmode context,
                # 2026-11-20): the kernel's own module holds it
                self.imports.add("from %s import %s" % (fn.__module__, name))
        self.functions.append((fn.__name__, body.rstrip() + "\n"))
        return fn.__name__

    @property
    def lines(self):
        """The source blocks of the functions, in dependency order."""
        return [source for _, source in self.functions]

    def text(self):
        out = sorted(self.imports)
        out += ["%s = %s" % kv for kv in sorted(self.constants.items())]
        out.append("")
        out += self.lines
        return "\n".join(out)


def block_code(cls):
    """The Python code behind the block of function class *cls*, as
    ``[(title, text), ...]`` for a viewer.

    The first entry is the class: its pins, its kernels by name and its
    constructor. Then come the imports and constants that the kernels use,
    and then every kernel and module-level helper function in dependency
    order, as ``KernelSource`` collects them for the tick program. The
    text is therefore the code that runs, not a description of it. A class
    without kernels (``kernels = None``) writes ``output()`` and
    ``update()`` itself, and those methods are in the class text."""
    parts = [(cls.__name__, textwrap.dedent(inspect.getsource(cls)))]
    source = KernelSource()
    kernels = list(cls.kernels or ())
    kernels += list(cls.kernels_no_input_error or ())
    for name in ("input_kernel", "slope_kernel"):
        kernel = getattr(cls, name, None)
        if kernel is not None:
            kernels.append(kernel)
    for kernel in kernels:
        source.add(kernel)
    header = sorted(source.imports)
    header += ["%s = %s" % kv for kv in sorted(source.constants.items())]
    if header:
        parts.append(("Imports and constants", "\n".join(header) + "\n"))
    parts += source.functions
    return parts


class Program:
    """The tick program of a system.

    :param system: the ``System``
    :param schedule: its ``Schedule``

    Attributes after construction: ``source`` (the module text),
    ``methods`` (names of the functions without kernels, empty when the
    program is compilable), ``signals`` (``[(fn, out), ...]`` in
    ``held`` order), ``stored`` (``[(fn, out), ...]`` in buffer order).
    """

    def __init__(self, system, schedule):
        self.system = system
        self.schedule = schedule
        self.functions = list(schedule.order)
        self.fname = {fn: "f%d_%s" % (i, _ident(fn.name))
                      for i, fn in enumerate(self.functions)}
        self.methods = [fn.name for fn in self.functions
                        if getattr(fn, "kernels", None) is None]
        self.signals = [(fn, out) for fn in self.functions
                        for out in fn.outputs]
        self.sig_index = {so: i for i, so in enumerate(self.signals)}
        # the stored signals of the program; those of the pacing
        # functions are recorded by the engine between blocks
        self.stored = [so for so in system.stored if so[0] in self.functions]
        self.stored_index = {so: j for j, so in enumerate(self.stored)}
        self.wire_in = {}        # (dst, inp) -> (src, out)
        for w in system.wires:
            self.wire_in[(w.dst, w.inp)] = (w.src, w.out)
        # the signal that gives the actual frequency of the reference
        # clock (System.drive_clock): its variable in the program
        self.clock_var = None
        if system.clock_source is not None:
            fn, out = system.clock_source
            if fn not in self.functions:
                raise ValueError("%s drives the reference clock but is not "
                                 "in the tick program" % fn.name)
            self.clock_var = self._var(fn, out)
        # the signal that gives the timing error of a domain
        # (System.drive_error, Specs 18.13): its variable per domain. The
        # error is read where a block asks for it, so there is nothing to
        # emit for a domain whose blocks do not.
        self.error_var = {}
        for domain, (fn, out) in system.clock_errors.items():
            if fn not in self.functions:
                raise ValueError("%s drives the timing error of clock domain "
                                 "%s but is not in the tick program"
                                 % (fn.name, domain))
            self.error_var[domain] = self._var(fn, out)
        # the domains whose timing error is counted against the bound of
        # Specs 18.3, in the order of the counter array terr (18.3.1): two
        # slots each, the number of ticks on which |e| >= T/2 and the
        # largest |e|/T seen. Empty without an error signal, and then the
        # program holds no count at all.
        self.error_domains = [(d, system.clocks.period(d))
                              for d in sorted(self.error_var)]
        # the signals that carry a SLOPE (Specs 18.12.5): resolved from
        # the system before anything is generated, so the program is built
        # against resolved nets whoever builds it. With none, every line
        # below is the line of today.
        _resolve_nets(system, schedule.global_order)
        # an output that drives nothing and is not stored has no net
        self.slopes = [so for so in self.signals
                       if so in system.nets and system.nets[so].slope]
        self.slope_index = {so: j for j, so in enumerate(self.slopes)}
        self.slope_names = {}    # fn -> name of its slope kernel
        self.kernel_names = {}   # fn -> (k_out name, k_upd name | None)
        self.input_names = {}    # rate converter -> name of its input kernel
        self.retime_names = {}   # fn -> name of its retime kernel (Specs 15.3)
        # fn -> its update kernel takes the timing errors of its inputs
        # (Specs 18.7.2). False for a block whose inputs carry no error
        # and which has a kernel pair without the correction: it then runs
        # the program of a version that never had the pin (13.10.c)
        self.takes_input_error = {}
        self.ksrc = KernelSource()
        for fn in self.functions:
            ks = getattr(fn, "kernels", None)
            if ks is None:
                continue
            self.takes_input_error[fn] = fn.uses_input_error
            if (fn.uses_input_error and not self._input_error_live(fn)
                    and fn.kernels_no_input_error is not None):
                ks = fn.kernels_no_input_error
                self.takes_input_error[fn] = False
            names = [self.ksrc.add(k) for k in ks]
            self.kernel_names[fn] = (names[0], names[1] if len(names) > 1
                                     else None)
            ik = getattr(fn, "input_kernel", None)
            if ik is not None:
                self.input_names[fn] = self.ksrc.add(ik)
            rt = getattr(fn, "retime", None)
            if rt is not None:
                self.retime_names[fn] = self.ksrc.add(rt)
            if any((fn, out) in self.slope_index for out in fn.outputs):
                self.slope_names[fn] = self.ksrc.add(fn.slope_kernel)
        self.patterns, self.pattern_of_tick = self._patterns()
        self.args = self._arguments()
        self.source = self._generate()

    # ---- analysis -----------------------------------------------------------

    def _patterns(self):
        """Distinct (outputs, updates) firing patterns of the hyperperiod
        and the pattern index of every tick."""
        patterns, index = [], []
        for outs, ups in self.schedule.ticks:
            key = (tuple(outs), tuple(ups))
            if key not in patterns:
                patterns.append(key)
            index.append(patterns.index(key))
        return patterns, np.array(index, dtype=np.int64)

    def _arguments(self):
        """Argument names of block() after the fixed ones, with the
        objects to pass: ``[(name, value), ...]``."""
        args = []
        for fn in self.functions:
            f = self.fname[fn]
            if fn in self.kernel_names:
                if fn.kind == "clocked":
                    args.append(("s_" + f, fn.state))
                for i, p in enumerate(getattr(fn, "params", ())):
                    args.append(("p%d_%s" % (i, f), p))
            else:
                args.append(("o_" + f, fn))
        for j, (fn, out) in enumerate(self.stored):
            args.append(("r%d_%s_%s" % (j, self.fname[fn], out), None))
        return args

    # ---- generation ---------------------------------------------------------

    def _var(self, fn, out):
        return "v_%s_%s" % (self.fname[fn], out)

    def _dvar(self, fn, out):
        return "d_%s_%s" % (self.fname[fn], out)

    def _input_expr(self, fn, inp):
        """Source of the value of input *inp* of *fn*: the signal that
        drives it, or its present value when nothing does.

        A clocked function whose clock has a timing error reads its
        inputs at t + e (Specs 18.7). Where the signal carries a slope,
        the value read is y + e y'; where it does not, there is nothing
        between the ticks to interpolate and the number of the tick is
        read as it is (Specs 18.7, 13.3.c).
        """
        src = self.wire_in.get((fn, inp))
        if src is None:
            return _literal(getattr(fn, inp))
        var = self._var(*src)
        if src in self.slope_index:
            e = self.error_var.get(self.system.read_error(fn))
            if e is not None:
                return "(%s + %s * %s)" % (var, e, self._dvar(*src))
        return var

    def _input_error_live(self, fn):
        """True when a timing error reaches ANY input of *fn*: one of its
        input error expressions is a signal and not the literal 0.0."""
        return any(self._input_error_expr(fn, i) != "0.0" for i in fn.inputs)

    def _input_error_expr(self, fn, inp):
        """The timing error of the domain that DRIVES input *inp* of *fn*
        (Specs 18.5, 18.7.2): where inside the interval the value on that
        input changed. 0.0 when nothing drives the input, when its domain
        has no error, or when several domains feed it through an
        algebraic function, where there is no one instant to name."""
        src = self.wire_in.get((fn, inp))
        if src is None:
            return "0.0"
        net = self.system.nets.get(src)
        if net is None or len(net.rate) != 1:
            return "0.0"
        return self.error_var.get(net.rate[0], "0.0")

    def _slope_expr(self, fn, inp):
        """The slope of the signal on input *inp* of *fn*: its variable,
        or 0.0 where the signal carries none."""
        src = self.wire_in.get((fn, inp))
        if src is not None and src in self.slope_index:
            return self._dvar(*src)
        return "0.0"

    def _error_expr(self, fn):
        """Source of the timing error of the clock of *fn*: the variable
        of the signal that drives it, or 0.0 when nothing does (Specs
        18.13). The value is passed on as the signal gives it, and the
        bound |e| < T/2 of Specs 18.3 is not tested here: a compare per
        BLOCK per tick was considered and REJECTED, as it was for the
        changed tick duration of Specs 15.3. The bound is counted once
        per domain per tick instead (``_count_errors``, Specs 18.3.1)."""
        return self.error_var.get(self.system.read_error(fn), "0.0")

    def _count_errors(self):
        """Lines that count the ticks on which a domain's timing error
        leaves the bound |e| < T/2 of Specs 18.3, one domain per two
        slots of ``terr`` (Specs 18.3.1): the count and the largest
        |e|/T. T is the period of the domain in THIS tick, its period in
        master ticks times the duration dt of the tick, so with a driven
        clock the bound follows the frequency (Specs 15.1.2). THE PERIOD
        AT THE START OF THE RUN was the first wording and was REPLACED
        (2026-12-01): a clock whose frequency rises during the run gets
        shorter periods, and a bound from the start of the run would
        miss exactly the violations the count exists to find.

        The lines go at the END of the tick, after every block has
        fired, so the value counted is the one the readers of the tick
        saw. The error is NOT clipped: a clipped error is not the error
        the diagram specifies (Specs 18.3.1).

        The count is per domain and not per reading block, which is what
        was REJECTED in ``_error_expr``. Without an error signal the list
        is empty and no line is emitted."""
        L = []
        for i, (domain, m) in enumerate(self.error_domains):
            var = self.error_var[domain]
            pad = "        "
            if m > 1:
                L.append("%sif t %% %d == %d:"
                         % (pad, m, self.system.clocks.phase(domain) % m))
                pad += "    "
            L.append("%sh_e = %s * dt" % (pad, _literal(0.5 * m)))
            L.append("%sif %s >= h_e or %s <= -h_e:" % (pad, var, var))
            L.append("%s    terr[%d] += 1.0" % (pad, 2 * i))
            L.append("%s    r_e = abs(%s) / (h_e + h_e)" % (pad, var))
            L.append("%s    if r_e > terr[%d]:" % (pad, 2 * i + 1))
            L.append("%s        terr[%d] = r_e" % (pad, 2 * i + 1))
        return L

    def error_counts(self, terr):
        """``{domain: (ticks, largest |e|/T)}`` read from the counter
        array *terr* the program filled, for the domains that left the
        bound of Specs 18.3 at least once. The layout of the array is
        the program's (``_count_errors``), so it is read here."""
        out = {}
        for i, (domain, _m) in enumerate(self.error_domains):
            if terr[2 * i]:
                out[domain] = (int(terr[2 * i]), float(terr[2 * i + 1]))
        return out

    def error_array(self):
        """A counter array for a run of this program (``error_counts``
        reads it back). Never empty: numba types an empty array
        badly, and a program without an error signal never indexes it."""
        return np.zeros(2 * max(1, len(self.error_domains)))

    def _wrap(self, fn, out, var):
        dt = fn.dtype(out)
        if dt.kind not in "iu":
            return []
        info = np.iinfo(dt)
        lo, span = int(info.min), int(info.max) - int(info.min) + 1
        return ["%s = (int(%s) - %d) %% %d + %d" % (var, var, lo, span, lo)]

    def _fire(self, fn):
        """Lines of the output call of *fn* and its wrapping."""
        f = self.fname[fn]
        outs = [self._var(fn, o) for o in fn.outputs]
        ins = [self._input_expr(fn, i) for i in fn.inputs]
        lines = []
        if fn in self.kernel_names:
            k_out, _ = self.kernel_names[fn]
            call = (["tm"] if fn.uses_time else [])
            if fn.uses_clock_error:
                call.append(self._error_expr(fn))
            call += list(ins)
            if fn.kind == "clocked":
                call.append("s_" + f)
            call += ["p%d_%s" % (i, f)
                     for i in range(len(getattr(fn, "params", ())))]
            lhs = ", ".join(outs) if outs else "_"
            lines.append("%s = %s(%s)" % (lhs, k_out, ", ".join(call)))
        else:
            o = "o_" + f
            if fn.uses_time:
                lines.append("%s.time = tm" % o)
            if fn.uses_clock_error:
                lines.append("%s.clock_error = %s" % (o, self._error_expr(fn)))
            for inp, expr in zip(fn.inputs, ins):
                lines.append("%s.%s = %s" % (o, inp, expr))
            lines.append("%s.output()" % o)
            for out, var in zip(fn.outputs, outs):
                lines.append("%s = %s.%s" % (var, o, out))
        for out, var in zip(fn.outputs, outs):
            lines += self._wrap(fn, out, var)
        lines += self._fire_slope(fn, ins)
        return lines

    def _fire_slope(self, fn, ins):
        """Lines of the slope call of *fn*, for the outputs whose slope a
        reader needs (Specs 18.7.1). Empty for every other function, so a
        diagram without a timing error gets the program of today."""
        k = self.slope_names.get(fn)
        if k is None:
            return []
        f = self.fname[fn]
        call = (["tm"] if fn.uses_time else [])
        if fn.uses_clock_error:
            call.append(self._error_expr(fn))
        call += list(ins)
        call += [self._slope_expr(fn, i) for i in fn.inputs]
        if fn.kind == "clocked":
            call.append("s_" + f)
        call += ["p%d_%s" % (i, f)
                 for i in range(len(getattr(fn, "params", ())))]
        lhs = ", ".join(self._dvar(fn, o) for o in fn.slope_outputs
                        or fn.outputs)
        return ["%s = %s(%s)" % (lhs, k, ", ".join(call))]

    def _take_input(self, fn):
        """Lines of the call of the input part of rate converter *fn*
        (Specs 19.5): its input kernel with the input values, the state
        and the parameters. A converter takes the value of its input as
        it is: the timing error of a clock (Specs 18.7) does not apply
        to it."""
        f = self.fname[fn]
        call = []
        for inp in fn.inputs:
            src = self.wire_in.get((fn, inp))
            call.append(_literal(getattr(fn, inp)) if src is None
                        else self._var(*src))
        call.append("s_" + f)
        call += ["p%d_%s" % (i, f)
                 for i in range(len(getattr(fn, "params", ())))]
        return ["%s(%s)" % (self.input_names[fn], ", ".join(call))]

    def _update(self, fn):
        f = self.fname[fn]
        if fn in self.kernel_names:
            _, k_upd = self.kernel_names[fn]
            if k_upd is None:
                return []
            call = (["tm"] if fn.uses_time else [])
            if fn.uses_clock_error:
                call.append(self._error_expr(fn))
            call += [self._input_expr(fn, i) for i in fn.inputs]
            if self.takes_input_error[fn]:
                call += [self._input_error_expr(fn, i) for i in fn.inputs]
            call += [self._var(fn, o) for o in fn.outputs]
            call.append("s_" + f)
            call += ["p%d_%s" % (i, f)
                     for i in range(len(getattr(fn, "params", ())))]
            return ["%s(%s)" % (k_upd, ", ".join(call))]
        # a method reads its inputs as attributes: give it the values of
        # this tick, which may have been computed after its output()
        o = "o_" + f
        lines = []
        if fn.uses_clock_error:
            lines.append("%s.clock_error = %s" % (o, self._error_expr(fn)))
        lines += ["%s.%s = %s" % (o, inp, self._input_expr(fn, inp))
                  for inp in fn.inputs]
        return lines + ["%s.update()" % o]

    def _store(self, fn, out):
        j = self.stored_index[(fn, out)]
        buf = "r%d_%s_%s" % (j, self.fname[fn], out)
        return ["%s[cnt[%d]] = %s" % (buf, j, self._var(fn, out)),
                "cnt[%d] += 1" % j]

    def _generate(self):
        hp = self.schedule.hyperperiod
        L = []
        L.append('"""Tick program, generated by SLiCAP.system.program; '
                 'do not edit."""')
        L.append(self.ksrc.text())
        L.append("")
        L.append("HP = %d" % hp)
        L.append("")
        fixed = ["n", "t0", "prog", "clk", "held", "cnt", "pat", "tbuf", "terr"]
        names = fixed + [name for name, _ in self.args]
        L.append("def block(%s):" % ", ".join(names))
        L.append("    # signals held between blocks")
        for i, (fn, out) in enumerate(self.signals):
            var = self._var(fn, out)
            if fn.dtype(out).kind in "iu":
                L.append("    %s = int(held[%d])" % (var, i))
            else:
                L.append("    %s = held[%d]" % (var, i))
        # physical time (Specs 15.2): tm at the start of the tick, dt the
        # duration of the last tick, Ts the nominal master tick, t_end
        # where the run stops by time (inf for a run by ticks)
        for j, (fn, out) in enumerate(self.slopes):
            L.append("    %s = held[%d]"
                     % (self._dvar(fn, out), len(self.signals) + j))
        L.append("    tm = clk[0]")
        L.append("    dt = clk[1]")
        L.append("    Ts = clk[2]")
        L.append("    t_end = clk[3]")
        L.append("    t = t0")
        L.append("    end = t0 + n")
        L.append("    while t < end:")
        L.append("        tbuf[t - t0] = tm")
        L.append("        k = pat[t % HP]")
        # the duration of this tick from the clock's source, the value
        # computed in this tick (Specs 15.1), known once every block has
        # fired and before the states move on, so that a non-stationary
        # filter steps over the duration of THIS tick (Specs 15.3: the
        # retime, one branch per tick for all of them).
        # The signal is the frequency of the REFERENCE clock, and a master
        # tick is 1/(f * master_ratio), the ratio of the tree. "dt = 1/f"
        # was the line until 2026-12-01 and was WRONG for every tree whose
        # master tick is not the reference tick: a 1 MHz reference with one
        # domain at 250 kHz gave a 1 us step on a 4 us tick.
        clock = []
        if self.clock_var is not None:
            per_ref = 1.0 / float(self.system.clocks.master_ratio)
            clock.append("f = %s" % self.clock_var)
            clock.append("if f <= 0.0:")
            clock.append("    raise ValueError('the frequency of the "
                         "reference clock is not positive')")
            clock.append("dt_new = %r / f" % per_ref)
            if self.retime_names:
                clock.append("if dt_new != dt:")
                for fn, k_rt in self.retime_names.items():
                    f = self.fname[fn]
                    args = ["dt_new"] + ["p%d_%s" % (i, f)
                                         for i in range(len(fn.params))]
                    clock.append("    %s(%s)" % (k_rt, ", ".join(args)))
            clock.append("dt = dt_new")
        for p, (outs, ups) in enumerate(self.patterns):
            L.append("        %s k == %d:" % ("if" if p == 0 else "elif", p))
            body = []
            for fn in outs:
                if fn.kind == "input":           # input part of a converter
                    body += self._take_input(fn.fn)
                    continue
                body += self._fire(fn)
                for out in fn.outputs:
                    if (fn, out) in self.stored_index:
                        body += self._store(fn, out)
            body += clock
            for fn in ups:
                body += self._update(fn)
            if not body:
                body = ["pass"]
            L += ["            " + line for line in body]
        L += self._count_errors()
        # the time of the next tick: accumulated with a driven clock, kept
        # exact as t * Ts with the nominal one
        if self.clock_var is not None:
            L.append("        tm += dt")
        else:
            L.append("        dt = Ts")
            L.append("        tm = (t + 1) * Ts")
        L.append("        t += 1")
        L.append("        prog[0] = t")
        # by time: the run ends when the next tick would start at or beyond
        # t_end, to half a tick, as the nominal run rounds its tick count
        L.append("        if tm + 0.5 * dt >= t_end:")
        L.append("            break")
        L.append("    clk[0] = tm")
        L.append("    clk[1] = dt")
        for i, (fn, out) in enumerate(self.signals):
            L.append("    held[%d] = %s" % (i, self._var(fn, out)))
        for j, (fn, out) in enumerate(self.slopes):
            L.append("    held[%d] = %s"
                     % (len(self.signals) + j, self._dvar(fn, out)))
        L.append("    return t")
        L.append("")
        return "\n".join(L)

    # ---- building -----------------------------------------------------------

    def build(self, jit):
        """Execute the source and return ``block``; with *jit* True the
        kernels and ``block`` are compiled with numba first. A compiled
        ``block`` is kept by its source and returned again for the same
        source (see ``_COMPILED``). A program in plain Python is not kept:
        executing the source costs nothing."""
        self.compiled_now = False
        if jit and self.source in _COMPILED:
            return _COMPILED[self.source]
        folder = _disk_folder() if jit else None
        if folder is not None:
            ns = _disk_module(self.source, folder).__dict__
        else:
            ns = {}
            exec(compile(self.source, "<tick program>", "exec"), ns)
        if not jit:
            return ns["block"]
        self.compiled_now = True          # this run pays for the compilation
        import numba
        # with the disk folder the compiled code is loaded from it, and a
        # process that finds it there compiles nothing
        cache = folder is not None
        for name in self._function_names():
            ns[name] = numba.njit(cache=cache)(ns[name])
        ns["block"] = numba.njit(cache=cache)(ns["block"])
        if len(_COMPILED) >= _COMPILED_MAX:
            _COMPILED.pop(next(iter(_COMPILED)))     # the oldest one
        _COMPILED[self.source] = ns["block"]
        return ns["block"]

    def _function_names(self):
        """Names of the kernel functions in the program, in order."""
        names = []
        for line in self.ksrc.lines:
            m = re.match(r"def\s+(\w+)\s*\(", line)
            if m:
                names.append(m.group(1))
        return names

    def feed(self, fn, held):
        """Set the inputs of *fn*, a function outside the program, from
        the ``held`` values of the program's signals; an input driven by
        another function outside the program is copied from that
        function's output attribute."""
        for w in self.system.wires_into(fn):
            i = self.sig_index.get((w.src, w.out))
            if i is None:
                value = getattr(w.src, w.out)
            else:
                value = held[i]
                if w.src.dtype(w.out).kind in "iu":
                    value = int(value)
            setattr(fn, w.inp, value)

    def held_values(self):
        """The present output values of all functions, as the ``held``
        array. The slopes of Specs 18.7.1 follow the values, and start at
        zero: a slope is computed in the tick it is read in."""
        held = np.zeros(len(self.signals) + len(self.slopes))
        for i, (fn, out) in enumerate(self.signals):
            held[i] = float(getattr(fn, out))
        return held

    def set_outputs(self, held):
        """Copy the ``held`` array back to the output attributes."""
        for i, (fn, out) in enumerate(self.signals):
            v = held[i]
            if fn.dtype(out).kind in "iu":
                v = int(v)
            setattr(fn, out, v)
