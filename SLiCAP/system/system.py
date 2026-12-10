"""The ``System``: functions, wires, clock tree and stored signals.

This is the description the run script builds (SystemExtensionSpecs.md
8.2): instances, their clock domains, the wiring and the stored
signals. It holds no schedule. The engine derives the schedule from it
at the start of the run (Specs 4.2).

Wires carry a data type check (Specs 5.1): an output may feed an input
of another type when the conversion loses no value, numpy's "safe"
casting. The setting ``implicit_casts=False`` refuses every type
change, so that a fixed-point design shows all its casts.
"""

import numpy as np

from .clock import ClockTree
from .function import check_function
from .net import Net


class Wire:
    __slots__ = ("src", "out", "dst", "inp")

    def __init__(self, src, out, dst, inp):
        self.src, self.out, self.dst, self.inp = src, out, dst, inp

    def __repr__(self):
        return "%s.%s -> %s.%s" % (self.src.name, self.out,
                                   self.dst.name, self.inp)


class System:
    """A system to run.

    :param clocks: the ``ClockTree``
    :param implicit_casts: allow safe casts on wires (default True)

    Usage::

        sys = System(ClockTree(1e9).domain("ref"))
        nco = sys.add(NCO(...), "NCO", domain="ref")
        mix = sys.add(CordicIQ(...), "MIX", domain="ref")
        sys.connect(nco, "phi", mix, "phi")
        sys.store(mix, "I")
    """

    def __init__(self, clocks, implicit_casts=True):
        if not isinstance(clocks, ClockTree):
            raise TypeError("clocks must be a ClockTree")
        self.clocks = clocks
        self.implicit_casts = bool(implicit_casts)
        self.functions = []           # in order of adding
        self.wires = []
        self.stored = []              # (function, output) pairs
        self._names = {}
        # (function, output) whose value is the actual frequency of the
        # reference clock, or None for the nominal clock (Specs 15.1)
        self.clock_source = None
        #: the index of the realization this system is run for: 0 for a
        #: single run, 0 ... K-1 for the K runs of ``runSpectrum(averages=K)``
        self.realization = 0
        # domain -> (function, output) whose value is the timing error of
        # that domain in seconds (Specs 18.13); a domain that is absent
        # has no error, and its blocks read 0.0
        self.clock_errors = {}
        # the net per driven or stored output (Specs 18.12): a build-time
        # and result-time object, never read in the tick program
        self.nets = {}
        self.start_time = 0.0         # physical time at the start of a run
        # the Scope the run script evaluated the values of the build in
        # (Specs 21.1.a); None for a system built without a run script
        self.scope = None

    # ---- building -------------------------------------------------------

    def add(self, fn, name, domain=None, ci=None, co=None):
        """Add a function instance under *name*.

        A clocked function needs its *domain*, a domain of the clock
        tree. An algebraic function has none. A rate converter takes its
        input clock *ci* and its output clock *co* in place of a domain
        (Specs 19.1). No other function takes them.
        """
        check_function(fn)
        if name in self._names:
            raise ValueError("function name %r is used twice" % name)
        if getattr(fn, "input_kernel", None) is not None:
            domain = self._rate_clocks(fn, name, domain, ci, co)
        elif ci is not None or co is not None:
            raise ValueError("%r has no input clock and output clock: only a "
                             "rate converter takes ci and co (Specs 19.1)" % name)
        if fn.kind == "clocked" and domain is None and getattr(fn, "pacing", False):
            # an update function without an update clock: it fires in the
            # pass before the first block only, "once" (Specs 10.3.4; Anton,
            # 2026-11-18: constants on the parameter pins need no clock)
            pass
        elif fn.kind == "clocked":
            if domain is None:
                raise ValueError("%s %r needs a clock domain"
                                 % (type(fn).__name__, name))
            if domain not in self.clocks.domains:
                raise ValueError("%r: unknown clock domain %r"
                                 % (name, domain))
            if getattr(fn, "pacing", False) and not self.clocks.is_pacing(domain):
                raise ValueError(
                    "%r fires with an update clock and must be added to a "
                    "pacing domain, not to %r (Specs 10.3.6)" % (name, domain))
            fn.domain = domain
            # the sample period; None until a driven clock has its frequency
            fn.Ts = (None if self.clocks.f_ref is None
                     else 1.0 / self.clocks.frequency(domain))
            fn.period = self.clocks.period(domain)      # in master ticks
        elif domain is not None:
            raise ValueError("%r is algebraic and has no clock domain" % name)
        fn.name = name
        self._names[name] = fn
        self.functions.append(fn)
        return fn

    def _rate_clocks(self, fn, name, domain, ci, co):
        """Give rate converter *fn* its input clock *ci* and its output
        clock *co* (Specs 19.1, 19.5) as ``fn.ci`` and ``fn.co``. Return
        the domain of *fn* (Specs 2.7): *co*, the clock of its output
        part. Its input part runs at the ticks of *ci*."""
        if domain is not None:
            raise ValueError("%s %r takes an input clock ci and an output "
                             "clock co, not a domain (Specs 19.5)"
                             % (type(fn).__name__, name))
        for pin, d in (("ci", ci), ("co", co)):
            if d is None:
                raise ValueError("%s %r needs an input clock ci and an output "
                                 "clock co (Specs 19.1)" % (type(fn).__name__, name))
            if d not in self.clocks.domains or self.clocks.is_pacing(d):
                raise ValueError("%r: the clock %r on %s is not a signal domain "
                                 "of the clock tree" % (name, d, pin))
            setattr(fn, pin, d)
        return co

    def __getitem__(self, name):
        return self._names[name]

    def connect(self, src, out, dst, inp):
        """Wire output *out* of *src* to input *inp* of *dst*.

        *src* and *dst* are instances or names. One wire per input.
        """
        src, dst = self._fn(src), self._fn(dst)
        if out not in src.outputs:
            raise ValueError("%s has no output %r" % (src, out))
        if inp not in dst.inputs:
            raise ValueError("%s has no input %r" % (dst, inp))
        for w in self.wires:
            if w.dst is dst and w.inp == inp:
                raise ValueError("input %s.%s is already driven by %s.%s"
                                 % (dst.name, inp, w.src.name, w.out))
        self._check_types(src, out, dst, inp)
        if self._pacing(src) and not self._pacing(dst):
            raise ValueError(
                "wire %s.%s -> %s.%s: %s fires with the update clock %s "
                "between the blocks of the run and feeds parameters, not "
                "signals; it cannot drive a function of the tick program "
                "(Specs 10.3.6)" % (src.name, out, dst.name, inp, src.name,
                                    src.domain))
        w = Wire(src, out, dst, inp)
        self.wires.append(w)
        self.net(src, out)
        return w

    def drive_clock(self, fn, out):
        """Let output *out* of *fn* give the frequency of the reference
        clock in Hz (Specs 15.1): the duration of master tick k is
        1/(f(k) * R), with f(k) the value computed in tick k and R the
        master ratio of the tree, the master tick frequency over the
        reference frequency. A tree made with
        ``ClockTree(None)``, the driven clock symbol, takes its nominal
        frequency from the value of the signal now, its initial output,
        and the sample periods of the clocked functions follow: call it
        after adding the functions. A tree made with a number keeps that
        number as the nominal. One source; a function of the tick
        program, not a pacing one."""
        fn = self._fn(fn)
        if out not in fn.outputs:
            raise ValueError("%s has no output %r" % (fn, out))
        if self._pacing(fn):
            raise ValueError("%s fires with an update clock between the "
                             "blocks and cannot drive the reference clock"
                             % fn.name)
        if fn.dtype(out).kind not in "fiu":
            raise TypeError("%s.%s (%s) is not a number: it cannot be a "
                            "frequency" % (fn.name, out, fn.dtype(out)))
        self.clock_source = (fn, out)
        self.net(fn, out)
        if self.clocks.f_ref is None:
            fn.prepare(1)                 # a source that draws its samples
            fn.output()
            value = float(getattr(fn, out))
            if not value > 0.0:
                raise ValueError("%s.%s gives %g at the start: the frequency of "
                                 "the reference clock must be positive"
                                 % (fn.name, out, value))
            self.clocks.f_ref = value
            for f in self.functions:
                if f.kind == "clocked" and f.domain is not None:
                    f.Ts = 1.0 / self.clocks.frequency(f.domain)
        return self

    def drive_error(self, domain, fn, out):
        """Let output *out* of *fn* give the timing error of *domain*, in
        seconds (Specs 18.13): the edge of tick k lies at its nominal
        instant plus e(k), so a positive value is a LATE edge.

        The error is noise on the edges of a clock. It does NOT change
        the schedule and it does not change the duration of a tick: the
        grid stays nominal (Specs 18.2, 18.4). Only a block that asks
        for it reads it, through ``uses_clock_error``.

        One source per domain. The source is a function of the tick
        program, not a pacing one, and the domain is a signal domain:
        an update clock paces the run loop (Specs 10.3.6) and its edges
        carry no signal.

        The value of the tick is used, so the source must fire at least
        as often as the domain it serves. A slower source leaves the
        error at the value of its last firing.

        The model holds while |e| < T/2, with T the period of the
        domain (Specs 18.3). The value is NOT clipped to that bound: a
        run counts the ticks that leave it and names the domain in its
        report (Specs 18.3.1, ``RunResult.clock_errors``).

        A DOMAIN-WIDE NOISE PARAMETER, with the engine generating the
        error itself, was considered and REJECTED (Anton, 2026-11-27,
        Specs 18.13.2): the noise model would sit hidden inside the
        clock, where a source and a shaping filter in the diagram can
        make any profile.
        """
        if domain not in self.clocks.domains:
            raise ValueError("unknown clock domain %r" % (domain,))
        if self.clocks.is_pacing(domain):
            raise ValueError(
                "clock domain %r is an update clock: it paces the run loop "
                "and has no timing error (Specs 10.3.6)" % (domain,))
        fn = self._fn(fn)
        if out not in fn.outputs:
            raise ValueError("%s has no output %r" % (fn, out))
        if self._pacing(fn):
            raise ValueError("%s fires with an update clock between the "
                             "blocks and cannot drive a timing error"
                             % fn.name)
        if fn.dtype(out).kind not in "fiu":
            raise TypeError("%s.%s (%s) is not a number: it cannot be a "
                            "timing error" % (fn.name, out, fn.dtype(out)))
        self.clock_errors[domain] = (fn, out)
        self.net(fn, out)
        return self

    def error_source(self, domain):
        """``(function, output)`` that gives the timing error of *domain*,
        or None."""
        return self.clock_errors.get(domain)

    def store(self, fn, out):
        """Record output *out* of *fn* during the run (Specs 6.3)."""
        fn = self._fn(fn)
        if out not in fn.outputs:
            raise ValueError("%s has no output %r" % (fn, out))
        if (fn, out) not in self.stored:
            self.stored.append((fn, out))
        self.net(fn, out)

    def read_error(self, fn):
        """The clock domain whose timing ERROR applies to the reads of
        *fn*, or None.

        A clocked function reads its inputs at t + e of its own domain
        (Specs 18.7), so the answer is its domain where that domain has
        an error source. Two exclusions, both self-reference: the
        function that drives the error, and any function that FEEDS it.
        A signal cannot be read with the error it defines, and a noise
        source shaped by a filter in the same domain is a diagram that
        must run (Specs 18.13.2).

        This is the one place that answers the question. The schedule
        orders the error source before every function this returns a
        domain for, the net resolution asks it which signals need a
        slope, and the program asks it which error to put in a read.
        """
        if fn.kind != "clocked":
            return None
        src = self.clock_errors.get(fn.domain)
        if src is None or fn is src[0]:
            return None
        return None if fn in self.feeders_of(src[0]) else fn.domain

    def feeders_of(self, fn):
        """Every function that feeds *fn*, directly or through others."""
        seen, stack = set(), [fn]
        while stack:
            for src in self.sources_of(stack.pop()):
                if id(src) not in seen:
                    seen.add(id(src))
                    stack.append(src)
        return [f for f in self.functions if id(f) in seen]

    def net(self, fn, out):
        """The net driven by output *out* of *fn*, made on first use
        (Specs 18.12). Set its ``name`` and its ``label`` on it; its
        other properties are derived from this output and are resolved
        before the run."""
        fn = self._fn(fn)
        if out not in fn.outputs:
            raise ValueError("%s has no output %r" % (fn, out))
        key = (fn, out)
        if key not in self.nets:
            self.nets[key] = Net(fn, out)
        return self.nets[key]

    # ---- helpers --------------------------------------------------------

    def _pacing(self, fn):
        return fn.kind == "clocked" and (
            (fn.domain is None and getattr(fn, "pacing", False))
            or (fn.domain is not None and self.clocks.is_pacing(fn.domain)))

    def _fn(self, ref):
        if isinstance(ref, str):
            try:
                return self._names[ref]
            except KeyError:
                raise ValueError("unknown function %r" % ref) from None
        if ref not in self.functions:
            raise ValueError("%r was not added to the system" % (ref,))
        return ref

    def _check_types(self, src, out, dst, inp):
        t_out, t_in = src.dtype(out), dst.dtype(inp)
        if t_out == t_in:
            return
        if not self.implicit_casts:
            raise TypeError(
                "wire %s.%s (%s) -> %s.%s (%s): implicit casts are off; "
                "insert a cast block"
                % (src.name, out, t_out, dst.name, inp, t_in))
        if not np.can_cast(t_out, t_in, casting="safe"):
            raise TypeError(
                "wire %s.%s (%s) -> %s.%s (%s) may lose values; "
                "insert a cast block"
                % (src.name, out, t_out, dst.name, inp, t_in))

    def wires_from(self, fn):
        return [w for w in self.wires if w.src is fn]

    def wires_into(self, fn):
        return [w for w in self.wires if w.dst is fn]

    def sources_of(self, fn):
        """Functions whose outputs feed *fn*."""
        seen, out = set(), []
        for w in self.wires_into(fn):
            if id(w.src) not in seen:
                seen.add(id(w.src))
                out.append(w.src)
        return out
