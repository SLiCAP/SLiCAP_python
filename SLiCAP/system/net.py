"""The net: the object of one signal path (SystemExtensionSpecs.md 18.12).

A net is the conductor between ONE output and the inputs that output
drives. It holds the two properties the user sets, ``name`` and
``label``, and the properties the engine DERIVES from the driving
output: the data type, the range, the update rate, and whether the
signal carries a slope.

The name ``Signal`` for this class was considered and REJECTED
(2026-11-28). The library already has a ``Signal``, the analytic source
block, so a second one would collide in a run script. Specs 18.12.8
also argues that the object is the conductor and not the value that
travels, which is what lets ONE name serve the system tool and the two
circuit dialects.

The object is a BUILD-TIME and RESULT-TIME object (Specs 18.12.6). The
tick program copies values between blocks with no object in the loop,
and nothing here is read per tick.

What a producer declares, and what follows from the wires:

``slope_outputs``
    The outputs whose SLOPE the function's model defines: an analytic
    source, whose model is a formula in t, and an analog-model filter in
    its state-space form, whose model is a differential equation.
``passes_slope``
    An algebraic function that is linear in its inputs and passes a
    slope on: a gain gives k times its input's slope, a sum the sum of
    the slopes (Specs 18.12.4).

The slope exists ONLY WHERE A READER NEEDS IT (Specs 18.12.5): a
clocked function whose clock has a timing error reads at t + e. The
need is resolved BACKWARDS from those readers, through the algebraic
functions that pass the slope on. With no timing error wired anywhere,
no net carries a slope and the tick program is the present one.
"""


class Net:
    """One signal path: the output that drives it and its properties.

    :param src: the function that drives the net
    :param out: the name of its output port
    """

    __slots__ = ("src", "out", "_name", "label", "dtype", "range", "rate",
                 "slope")

    def __init__(self, src, out):
        self.src = src
        self.out = out
        self._name = None       # user
        self.label = None       # user, for plotting
        self.dtype = None       # derived, from the driving port
        self.range = None       # derived, (lo, hi) or None where unknown
        self.rate = ()          # derived, the domains it updates in
        self.slope = False      # derived, see the module docstring

    @property
    def name(self):
        """The name the user gave the net, or None."""
        return self._name

    @name.setter
    def name(self, value):
        if value is None:
            self._name = None
            return
        text = str(value).strip()
        if not text or any(c.isspace() for c in text) or set(text) & set("/\\"):
            raise ValueError(
                "net name %r: a name is one word without a path separator; "
                "it is the key of the net's trace and of its file" % (value,))
        self._name = text

    @property
    def key(self):
        """The key of the net's trace: its name, or the driving output
        (Specs 18.12.1)."""
        return self._name or "%s.%s" % (self.src.name, self.out)

    def __repr__(self):
        return "<net %s>" % self.key


def _rate(fn, feed):
    """The domains in which the output of *fn* updates: its own domain, or
    the union of the rates of its inputs for an algebraic function, which
    has no domain of its own (Specs 2.7, 18.12.2)."""
    if fn.kind == "clocked":
        return (fn.domain,) if fn.domain is not None else ()
    rates = set()
    for net in feed:
        rates.update(net.rate)
    return tuple(sorted(rates))


def resolve(system, order):
    """Resolve the derived properties of every net of *system*, once,
    before the run (Specs 18.12.3). *order* is the dependency order of
    the functions, so that an algebraic function is resolved after the
    functions that feed it.

    Returns the dict of nets, keyed by (function, output).
    """
    nets = system.nets
    inputs = {}                                   # function -> input nets
    for w in system.wires:
        inputs.setdefault(w.dst, []).append(system.net(w.src, w.out))

    # forwards: the data type, the range, the rate, and whether the
    # producer's model can give a slope at all
    gives = {}
    for fn in order:
        feed = inputs.get(fn, [])
        for out in fn.outputs:
            net = nets.get((fn, out))
            if net is None:
                continue
            net.dtype = fn.dtype(out)
            net.range = fn.range_of(out)
            net.rate = _rate(fn, feed)
            gives[net] = (out in fn.slope_outputs
                          or (fn.passes_slope
                              and any(gives.get(n) for n in feed)))

    # backwards: a clocked function whose clock has a timing error reads
    # at t + e and needs the slope of its inputs; an algebraic function
    # that passes a slope on hands the need to its own inputs
    needed = set()
    for fn in reversed(order):
        if fn.kind == "clocked":
            reads = system.read_error(fn) is not None
        else:
            reads = fn.passes_slope and any(
                nets.get((fn, out)) in needed for out in fn.outputs)
        if reads:
            needed.update(inputs.get(fn, []))

    for net in nets.values():
        net.slope = bool(gives.get(net)) and net in needed
    return nets
