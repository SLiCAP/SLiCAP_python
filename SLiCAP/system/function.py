"""Function base classes of the system-level simulator.

A *function* is the Python unit behind a lowest-level block of a system
diagram (SystemExtensionSpecs.md section 2). Two kinds exist, decided by
the base class:

``Algebraic``
    Can never have a state. It has ``output()`` only, all its outputs
    are direct (they depend on the inputs of the same tick), and it has
    no clock. It fires at every tick where a function feeding it fires.

``Clocked``
    Can have a state. It has a clock domain and the methods
    ``output()``, ``update()``, ``read_state()`` and ``load_state()``.
    Whether an instance has a state and which outputs are direct follows
    from its parameters and is set in the constructor (``self.order``,
    ``self.direct``).

Declaration pattern (SystemExtensionSpecs.md 2.8): the arithmetic is
written ONCE, as kernels, plain functions on plain values. The class
names them and nothing else::

    def biquad_out(x, state, b, a):
        return b[0] * x + state[0]

    def biquad_upd(x, y, state, b, a):
        state[0] = state[1] + b[1] * x - a[1] * y
        state[1] = b[2] * x - a[2] * y

    class Biquad(Clocked):
        inputs  = ("x",)              # class data: the pins of the symbol
        outputs = ("y",)
        kernels = (biquad_out, biquad_upd)

        def __init__(self, b, a):
            super().__init__(order=2)
            self.b, self.a = np.array(b), np.array(a)
            self.params = (self.b, self.a)
            if b[0] != 0:
                self.direct = {"y"}   # feedthrough
            else:
                self.direct = set()

``inputs``, ``outputs`` and ``kernels`` are class attributes because the
GUI reads the pins before any instance exists and the engine copies
the kernels into the tick program. Everything else is set in
``__init__``.

The base class provides ``output()`` and ``update()``: they read the
input attributes, call the kernel with the state and the parameters,
and write the output attributes. A call by hand and the tick program
therefore run the same code. (Methods written per class next to the
kernels were REPLACED by this on 2026-11-16: two copies of one
arithmetic, and a subclass could inherit kernels that did not match
its methods.)

Kernel signatures, inputs and outputs in the order of the class data:

- algebraic: ``k_out(in_1, ..., in_m, *params)``;
- clocked: ``k_out(in_1, ..., in_m, state, *params)`` and
  ``k_upd(in_1, ..., in_m, out_1, ..., out_k, state, *params)``.

Two optional leading arguments come before the inputs, in this order,
each present when the class asks for it: the physical time of the tick
``tm`` with ``uses_time`` (Specs 15.2), and the timing error of the
function's own clock ``e`` with ``uses_clock_error`` (Specs 18.13).

``k_out`` returns the output value, or a tuple when there are several
outputs. ``k_upd`` changes ``state`` in place. ``params`` is a tuple of
floats, ints, bools or numpy arrays; the sample time ``Ts`` is one of
them where the kernel needs it, so a class that needs it builds
``params`` as a property (``Ts`` is set when the function is added to
a system). A kernel uses only plain arithmetic, numpy arrays and
module-level helper functions of the same kind, so that numba compiles
it.

A function whose arithmetic cannot be a kernel has ``kernels = None``
and writes ``output()`` and ``update()`` itself. The tick program then
drives it by its methods and runs in plain Python (Specs 4.7).

Two hooks connect a function to the run as a whole, both optional:
``limit()`` returns the number of firings the function can still
deliver (a recorded signal), and ``prepare(firings)`` receives the
number of firings of the coming run (a noise source draws its samples
then). Sources of both kinds are an array and an index in the state,
so they are kernels (Specs 6.1, 6.2).

Port values are instance attributes named after the ports. ``output()``
reads the input attributes and writes the output attributes. The engine
copies output values to the connected inputs after ``output()`` ran.

Data types: the optional class attribute ``types`` maps a port name to
a numpy dtype. A port without an entry is ``numpy.float64``. The
engine wraps integer-typed outputs to their width when ``output()``
returns (SystemExtensionSpecs.md 5.3).
"""

import numpy as np


class Function:
    """Common part of ``Algebraic`` and ``Clocked``. Not used directly."""

    inputs = ()
    outputs = ()
    types = {}
    kind = None
    kernels = None
    params = ()
    #: The inputs that need NOT be driven (Specs 2.2.1). An unwired
    #: input keeps its present value, 0.0 unless the class sets another,
    #: so an input is optional only where the model says what that value
    #: means: the phase input of the ``NCO`` adds nothing at zero
    #: (Specs 17.7.2).
    #: The netlister of a diagram reports every other input that nothing
    #: drives. The block OWNS the meaning of an absent signal, so it
    #: declares the exemption here and the netlister reads it; a list in
    #: the netlister was REJECTED for that reason (2026-12-01).
    optional_inputs = ()
    #: True for a function that lives in physical time (a signal source):
    #: its kernels take the time of the tick, ``tm`` in seconds, as their
    #: first argument, and a method reads ``self.time`` (Specs 15.2: the
    #: duration of a tick may vary, so time is not the tick count)
    uses_time = False
    #: The outputs whose SLOPE this function's model defines (Specs
    #: 18.12.5): an analytic source, whose model is a formula in t, and an
    #: analog-model filter in its state-space form, whose model is a
    #: differential equation. A function that computes a number per tick
    #: declares none. An instance may narrow or widen it in __init__ where
    #: the realisation decides, as ``Filter`` does.
    slope_outputs = ()
    #: Which INPUTS a direct output depends on within the tick:
    #: ``{output: (input, ...)}``. Empty, the default, means every input
    #: of the function, which is what a one-input block and an algebraic
    #: block need. A block whose output is direct from ONE of its inputs
    #: declares that here, so that a loop may still close through the
    #: others: the ``NCO`` adds its phase input to the output of the tick
    #: while a loop closes through its set point (Specs 17.7.2).
    direct_from = {}
    #: True for an algebraic function that is linear in its inputs and
    #: passes a slope on: a gain gives k times its input's slope, a sum
    #: the sum of the slopes (Specs 18.12.4).
    passes_slope = False
    #: True for a function whose UPDATE kernel needs the timing error of
    #: the domain that drives each INPUT (Specs 18.5, 18.7.2): an
    #: analog-model filter, which integrates over the interval and is the
    #: only block that can account for a step arriving inside it. The
    #: errors follow the inputs in the update kernel::
    #:
    #:     k_upd(tm?, e?, in_1, ..., in_m, e_1, ..., e_m, out_1, ...,
    #:           state, *params)
    #:
    #: The OUTPUT kernel does not get them: the correction is an integral
    #: over the interval, and the output of the tick does not contain one.
    #: Not to be confused with ``uses_clock_error``, the error of the
    #: function's OWN clock, which an analog-model filter ignores because
    #: it has no clock in reality (Specs 18.5).
    uses_input_error = False
    #: The kernel pair ``(k_out, k_upd)`` for a program in which NO
    #: timing error reaches any input of this function: the same
    #: arithmetic as ``kernels``, without the correction of
    #: ``uses_input_error``, and whose update does NOT take the errors.
    #: The program chooses it per block (``Program.takes_input_error``),
    #: so a diagram without a timing error runs the program of a version
    #: that never had the pin. None, the default, means the function has
    #: one pair and always takes the errors.
    #:
    #: Measured 2026-11-28 (13.10.c): the correction of an analog-model
    #: filter costs 36 ns per tick, because numba compiles each kernel on
    #: its own and does not inline it, and an error of 0.0 cannot fold it
    #: away, since x * 0.0 is not 0.0 for every x. A SECOND kernel is the
    #: price of that; inlining every kernel was MEASURED and REJECTED as
    #: the fix (103 ns against 82 ns, still above the version without the
    #: correction).
    kernels_no_input_error = None
    #: The kernel that gives the SLOPE of the outputs, in seconds^-1 times
    #: the output's unit, for a function that declares ``slope_outputs`` or
    #: ``passes_slope`` (Specs 18.7.1). Its arguments are those of the
    #: output kernel with the SLOPES OF THE INPUTS inserted after the
    #: inputs::
    #:
    #:     k_slope(tm?, e?, in_1, ..., in_m, d_1, ..., d_m, state?, *params)
    #:
    #: It returns the slope of the output, or a tuple for several outputs,
    #: and it must not change the state. The engine calls it only for a
    #: signal that a reader needs the slope of (Specs 18.12.5), so a
    #: diagram without a timing error never runs it.
    slope_kernel = None
    #: True for a function that needs the timing error of its OWN clock
    #: (Specs 18.13): its kernels take ``e`` in seconds, after ``tm``
    #: and before the inputs, and a method reads ``self.clock_error``.
    #: The edge of this tick lies at its nominal instant plus ``e``, so
    #: a positive value means a LATE edge. It is 0.0 when no signal
    #: drives the error of the function's domain
    #: (``System.drive_error``), and only a clocked function may ask for
    #: it: an algebraic function has no clock.
    uses_clock_error = False

    def __init__(self):
        self.name = None
        self.time = 0.0
        self.clock_error = 0.0
        for port in tuple(self.inputs) + tuple(self.outputs):
            if not hasattr(self, port):
                setattr(self, port, 0.0)

    def output(self):
        """Compute the outputs from the inputs and the state by the
        output kernel. No side effect on the state.

        A class without kernels overrides this.
        """
        if self.kernels is None:
            raise NotImplementedError(
                "%s has no kernels and no output() method"
                % type(self).__name__)
        values = self.kernels[0](*self._time_arg(), *self._error_arg(),
                                 *self._kernel_inputs(), *self.params)
        if len(self.outputs) == 1:
            values = (values,)
        for name, value in zip(self.outputs, values):
            setattr(self, name, value)

    def _kernel_inputs(self):
        """The input values, plus the state for a clocked function."""
        return [getattr(self, name) for name in self.inputs]

    def range_of(self, port):
        """The range of output *port* as (lo, hi), where this function's
        model knows it, else None (Specs 18.12.2).

        The base gives the range of an integer or boolean type. A block
        that limits its output overrides it, as ``Clip`` does. A gain of
        an unbounded input has no range, and None is the answer, not an
        invented pair.
        """
        dt = self.dtype(port)
        if dt.kind in "iu":
            info = np.iinfo(dt)
            return (int(info.min), int(info.max))
        if dt.kind == "b":
            return (False, True)
        return None

    def _time_arg(self):
        """``[self.time]`` for a function in physical time, else []."""
        return [float(self.time)] if self.uses_time else []

    def _error_arg(self):
        """``[self.clock_error]`` for a function that reads the timing
        error of its own clock (Specs 18.13), else []."""
        return [float(self.clock_error)] if self.uses_clock_error else []

    def _input_error_arg(self):
        """The timing errors of the domains driving the inputs, for a
        function whose update kernel needs them (Specs 18.7.2), else [].
        Outside a program they are zero: nothing else knows the wiring."""
        if not self.uses_input_error:
            return []
        return [float(getattr(self, "input_error", 0.0))] * len(self.inputs)

    def limit(self):
        """Number of firings this function can still deliver, or None
        when there is no limit. The engine shortens a run to the
        smallest limit before it starts (Specs 6.2). A source with
        recorded data overrides this."""
        return None

    #: The index of the realization of this run, 0 for a single run. The
    #: engine sets it from ``System.realization`` before ``prepare()``. A
    #: source that draws random samples makes its own sequence for each
    #: realization.
    realization = 0

    def prepare(self, firings):
        """Called by the engine before a run with the number of times
        this function fires in that run. A source that draws its samples
        in advance overrides this; the default does nothing."""
        return None

    def dtype(self, port):
        """numpy dtype of *port*; float64 when not declared."""
        return np.dtype(self.types.get(port, np.float64))

    def __repr__(self):
        return "%s(%s)" % (type(self).__name__, self.name or "")


class Algebraic(Function):
    """A function that can never have a state.

    No clock, no ``update()``. All outputs are direct.
    """

    kind = "algebraic"
    order = 0

    @property
    def direct(self):
        return set(self.outputs)


class Clocked(Function):
    """A function that can have a state, in one clock domain.

    :param order: length of the state vector. Zero for an instance
                  without state (for example a CORDIC without register
                  stages).

    The constructor of a subclass sets ``self.direct``, the set of
    output names with feedthrough. The default is the empty set: all
    outputs computed from the state only.

    The default state is ``self.state``, a float64 vector of length
    *order*. ``read_state()`` and ``load_state()`` work on it. A
    subclass with another state layout overrides both.

    ``self.Ts`` is the sample time of the function's clock domain in
    seconds. The ``System`` sets it when the function is added with its
    domain; a constructor cannot use it. A block therefore never has
    the sample time as a parameter: it comes from the clock wire.
    """

    kind = "clocked"
    #: For a rate converter (Specs 19), the kernel of its input part,
    #: ``k_in(in..., state, *params)``. At each tick of the input clock
    #: ``ci`` it takes the inputs into the state. The function itself is
    #: the output part, on the output clock ``co``, its domain (Specs 2.7,
    #: 19.5). None for every other function, which has the one clock pin
    #: ``cp``.
    input_kernel = None

    def __init__(self, order=0):
        super().__init__()
        self.order = int(order)
        self.direct = set()
        self.state = np.zeros(self.order)
        self.domain = None
        self.Ts = None

    def _kernel_inputs(self):
        return [getattr(self, name) for name in self.inputs] + [self.state]

    def update(self):
        """Move the state to the next cycle of the domain by the update
        kernel. Reads the current inputs, the outputs and the state.

        A class without kernels overrides this; one without state
        leaves it as it is.
        """
        if self.kernels is None:
            return None
        outs = [getattr(self, name) for name in self.outputs]
        self.kernels[1](*self._time_arg(), *self._error_arg(),
                        *[getattr(self, name) for name in self.inputs],
                        *self._input_error_arg(),
                        *outs, self.state, *self.params)

    def start(self):
        """Called by the engine at the start of a run from tick 0, after
        the pass of the pacing functions and before the first block
        (Specs 20.5). A continuation does not call it. A function whose
        state at the start is not zero overrides this; the default does
        nothing."""
        return None

    def read_state(self):
        """The state vector, a copy."""
        return np.array(self.state, copy=True)

    def load_state(self, vector):
        """Set the state vector."""
        vector = np.asarray(vector, dtype=float).ravel()
        if vector.size != self.order:
            raise ValueError(
                "%s: state vector of length %d, expected %d"
                % (self, vector.size, self.order))
        self.state = np.array(vector, copy=True)


def check_function(fn):
    """Raise ``TypeError`` when *fn* is not a usable function instance.

    Catches the common mistake of a subclass whose ``__init__`` did not
    call ``super().__init__()``.
    """
    if not isinstance(fn, Function) or type(fn) in (Function, Algebraic,
                                                     Clocked):
        raise TypeError("%r is not an Algebraic or Clocked function" % (fn,))
    if not hasattr(fn, "name"):
        raise TypeError(
            "%s.__init__ did not call super().__init__()"
            % type(fn).__name__)
    unknown = set(fn.slope_outputs) - set(fn.outputs)
    if unknown:
        raise ValueError(
            "%s: slope outputs %s are not outputs" % (fn, sorted(unknown)))
    unknown = set(fn.optional_inputs) - set(fn.inputs)
    if unknown:
        raise ValueError(
            "%s: optional inputs %s are not inputs" % (fn, sorted(unknown)))
    if fn.slope_outputs or fn.passes_slope:
        if fn.kernels is None:
            raise TypeError(
                "%s gives a slope but has no kernels: a slope is a kernel, "
                "not a method (Specs 18.7.1)" % (fn,))
        if fn.slope_kernel is None:
            raise TypeError(
                "%s gives a slope but has no slope_kernel" % (fn,))
        if not callable(fn.slope_kernel):
            raise TypeError("%s: slope_kernel must be a function" % (fn,))
    if fn.kind == "algebraic" and fn.uses_clock_error:
        raise TypeError(
            "%s asks for the timing error of its clock, but an algebraic "
            "function has no clock (Specs 2.4, 18.13)" % (fn,))
    if fn.kind == "clocked":
        unknown = set(fn.direct) - set(fn.outputs)
        if unknown:
            raise ValueError(
                "%s: direct outputs %s are not outputs"
                % (fn, sorted(unknown)))
    for out, ins in (fn.direct_from or {}).items():
        if out not in fn.outputs:
            raise ValueError("%s: direct_from names %r, not an output"
                             % (fn, out))
        unknown = set(ins) - set(fn.inputs)
        if unknown:
            raise ValueError("%s: direct_from[%r] names %s, not inputs"
                             % (fn, out, sorted(unknown)))
    ks = fn.kernels
    if ks is not None:
        need = 2 if fn.kind == "clocked" else 1
        if (not isinstance(ks, tuple) or len(ks) != need
                or not all(callable(k) for k in ks)):
            raise TypeError(
                "%s: kernels must be a tuple of %d function%s"
                % (fn, need, "s" if need > 1 else ""))
        if not isinstance(fn.params, tuple):
            raise TypeError("%s: params must be a tuple" % (fn,))
