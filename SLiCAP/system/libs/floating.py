"""The ``float`` library of the system-level simulator: the function
classes that compute in floating-point arithmetic (SystemExtensionSpecs.md
2.9).

Every function is a class (SystemExtensionDesign.md 12.2). There are two
kinds. ``Algebraic`` functions can never have a state and have no clock.
``Clocked`` functions can have a state and belong to a clock domain. A
clocked function reads its sample time from ``self.Ts``, set by the
``System`` from the clock domain. No block has the sample time as a
parameter.

A filter section (``Bilin``, ``Biquad``, ``FIR``) stores its z-domain
transfer function in the attribute ``ztransfer``, a rational in ``ini.z``
built from its own coefficients (SystemExtensionDesign.md 5).

The names of the classes in a diagram are ``float.<Class>`` (Specs 2.10).
A script imports the classes from ``SLiCAP.SLiCAPsystem``.
"""

from math import atan2, sqrt, pi, sin

import numpy as np

from SLiCAP.SLiCAPmath import _ztransfer
from SLiCAP.system import Algebraic, Clocked
from SLiCAP.system.design import FilterResult, filter_pins

__all__ = ["Add2", "Add3", "Add4", "Mul2", "Gain", "Clip", "Comparator", "Switch", "Router", "Mul", "Div", "Mag",
           "Atan", "SinSum", "Constant", "Signal", "WAVEFORMS", "Delay", "Mux", "Demux", "Bilin",
           "Biquad", "FIR", "Downsample", "Upsample", "CordicIQ", "CordicMag",
           "NCO", "PhaseDetector", "Filter", "FilterUpdate"]


# ---------------------------------------------------------------------------
# Algebraic functions
# ---------------------------------------------------------------------------
#
# Every function has its arithmetic as kernels, plain functions on plain
# values (SystemExtensionSpecs.md 2.8); the base class runs them. The
# tick program copies the kernels and calls them on local variables; with
# numba it compiles them (Specs 4.7).

def add2_out(a, b):
    return a + b


def add3_out(a, b, c):
    return a + b + c


def add4_out(a, b, c, d):
    return a + b + c + d


def gain_out(x, k):
    return k * x


def clip_out(x, lo, hi):
    if x > hi:
        return hi
    if x < lo:
        return lo
    return x


def comparator_out(a, b):
    return a >= b


def switch_out(a, b, c):
    if c:
        return a
    return b


def router_out(x, c):
    if c:
        return x, 0.0
    return 0.0, x


def mul2_out(a, b):
    return a * b


# The two-input algebraic family with pins x, y and z (Anton, 2026-12-03):
# a product, a quotient, a magnitude, a phase and a sine of a sum. Plain
# arithmetic on floats; the math functions reach the tick program through
# the kernel's globals (program.KernelSource).
def mul_out(x, y):
    return x * y


def div_out(x, y):
    # IEEE semantics for a zero divisor: numba's default error model would
    # raise ZeroDivisionError and stop the run
    if y == 0.0:
        if x == 0.0:
            return np.nan
        return np.inf if x > 0.0 else -np.inf
    return x / y


def mag_out(x, y):
    return sqrt(x * x + y * y)


def atan_out(x, y):
    return atan2(x, y)


def sinsum_out(x, y):
    return sin(x + y)


def add2_slope(a, b, da, db):
    return da + db


def add3_slope(a, b, c, da, db, dc):
    return da + db + dc


def add4_slope(a, b, c, d, da, db, dc, dd):
    return da + db + dc + dd


def gain_slope(x, dx, k):
    return k * dx


class Add2(Algebraic):
    """y = a + b."""
    inputs = ("a", "b")
    outputs = ("y",)
    kernels = (add2_out,)
    passes_slope = True                 # linear: the sum of the slopes
    slope_kernel = add2_slope


class Add3(Algebraic):
    """y = a + b + c."""
    inputs = ("a", "b", "c")
    outputs = ("y",)
    kernels = (add3_out,)
    passes_slope = True
    slope_kernel = add3_slope


class Add4(Algebraic):
    """y = a + b + c + d."""
    inputs = ("a", "b", "c", "d")
    outputs = ("y",)
    kernels = (add4_out,)
    passes_slope = True
    slope_kernel = add4_slope


class Mul2(Algebraic):
    """y = a b: the product of two signals (Specs 18.15).

    The one block that multiplies two SIGNALS; ``Gain`` multiplies a
    signal by a constant. Its uses are a mixer that is not a CORDIC, an
    AGC, a modulator and a squarer. It PASSES NO SLOPE: the product
    rule would give one, and it is not written until a diagram needs it.
    """
    inputs = ("a", "b")
    outputs = ("y",)
    kernels = (mul2_out,)


class Mul(Algebraic):
    """z = x y.

    The product of two signals with the pins x, y, z: the same arithmetic as ``Mul2`` (pins a, b, y); this one belongs to
    the x-y-z family ``Mul``, ``Div``, ``Mag``, ``Atan``, ``SinSum``.
    Passes no slope.
    """
    inputs = ("x", "y")
    outputs = ("z",)
    kernels = (mul_out,)


class Div(Algebraic):
    """z = x / y.

    The quotient of two signals. A zero divisor gives +/-inf, or nan for 0/0, as numpy does: the run
    goes on and the trace shows where it happened. Passes no slope.
    """
    inputs = ("x", "y")
    outputs = ("z",)
    kernels = (div_out,)


class Mag(Algebraic):
    """z = sqrt(x^2 + y^2).

    The magnitude of the vector (x, y): the algebraic counterpart of ``CordicMag``: exact, no clock, no
    latency. Passes no slope.
    """
    inputs = ("x", "y")
    outputs = ("z",)
    kernels = (mag_out,)


class Atan(Algebraic):
    """z = atan(x / y) in rad, as atan2(x, y).

    The four-quadrant angle: it equals atan(x / y) for y > 0, continues through
    y <= 0 without a division by zero, and is 0 for x = y = 0. The
    range is (-pi, pi]. Passes no slope.
    """
    inputs = ("x", "y")
    outputs = ("z",)
    kernels = (atan_out,)


class SinSum(Algebraic):
    """z = sin(x + y), x and y in rad.

    A sine of a phase sum, for a modulator or a mixer written out in
    phases. Passes no slope.
    """
    inputs = ("x", "y")
    outputs = ("z",)
    kernels = (sinsum_out,)


class Gain(Algebraic):
    """y = k x. With k = 0 or 1 it opens or closes a loop
    (SystemExtensionDesign.md 3: a switch block was REJECTED).

    :param k: gain
    """
    inputs = ("x",)
    outputs = ("y",)
    kernels = (gain_out,)
    passes_slope = True                 # linear: k times the input's slope
    slope_kernel = gain_slope

    def __init__(self, k):
        super().__init__()
        self.k = float(k)
        self.params = (self.k,)


class Clip(Algebraic):
    """y = x limited to [lo, hi].

    :param lo: lower limit
    :param hi: upper limit
    """
    inputs = ("x",)
    outputs = ("y",)
    kernels = (clip_out,)

    def __init__(self, lo, hi):
        super().__init__()
        self.lo, self.hi = float(lo), float(hi)
        if self.lo > self.hi:
            raise ValueError("Clip: lo must not exceed hi")
        self.params = (self.lo, self.hi)

    def range_of(self, port):
        """The limits of the clip (Specs 18.12.2)."""
        return (self.lo, self.hi)


class Comparator(Algebraic):
    """y = True when a >= b, else False. The output is a bool signal.

    It decides at the tick where it fires. A crossing between two ticks
    takes effect at the first tick after it (Specs 16.2).
    """
    inputs = ("a", "b")
    outputs = ("y",)
    types = {"y": np.bool_}
    kernels = (comparator_out,)

    def __init__(self):
        super().__init__()
        self.params = ()


class Switch(Algebraic):
    """y = a when the bool control c is True, y = b when it is False.

    A multiplexer with two data inputs and a control input. The symbol
    shows c apart from a and b.
    """
    inputs = ("a", "b", "c")
    outputs = ("y",)
    types = {"c": np.bool_}
    gap_before = ("c",)                 # the symbol: extra space above c
    kernels = (switch_out,)

    def __init__(self):
        super().__init__()
        self.params = ()


class Router(Algebraic):
    """a = x and b = 0 when the bool control c is True, a = 0 and b = x
    when it is False.

    The reverse of ``Switch``: one input, two outputs. The output that is
    not selected is 0. The symbol shows c apart from x.
    """
    inputs = ("x", "c")
    outputs = ("a", "b")
    types = {"c": np.bool_}
    gap_before = ("c",)                 # the symbol: extra space above c
    kernels = (router_out,)

    def __init__(self):
        super().__init__()
        self.params = ()


# ---------------------------------------------------------------------------
# Sources

# ---------------------------------------------------------------------------

def constant_out(value):
    return value


# the waveform codes of the Signal kernel and the slots of its parameter
# array p: [offset, delay, amplitude, frequency, phase (rad), duty, slope,
# f_start, f_end, duration]
_SIGNAL_CODES = {"step": 0, "ramp": 1, "sine": 2, "square": 3, "triangle": 4,
                 "chirp": 5, "noise": 6, "pwl": 7}


def signal_out(tm, e, state, code, p, samples, pwl_t, pwl_y):
    """The value of the waveform *code* at the time *tm* of the tick plus
    the timing error *e* of its clock (Specs 15.2: a source lives in
    physical time; 18.7: the edge of the tick lies at tm + e, and a
    source evaluates its formula there EXACTLY, so its output needs no
    interpolation and carries no slope), ``offset`` before the delay.
    Noise is the sample at the index in *state*, which does not depend
    on the instant, pwl the interpolation of its points."""
    t = tm + e - p[1]
    if code == 6:
        return p[0] + samples[int(state[0])]
    if t < 0.0:
        return p[0]
    if code == 0:
        return p[0] + p[2]
    if code == 1:
        return p[0] + p[6] * t
    if code == 2:
        return p[0] + p[2] * sin(2.0 * pi * p[3] * t + p[4])
    if code == 3:
        cyc = (p[3] * t + p[4] / (2.0 * pi)) % 1.0
        return p[0] + (p[2] if cyc < p[5] else -p[2])
    if code == 4:
        cyc = (p[3] * t + p[4] / (2.0 * pi)) % 1.0
        if cyc < 0.25:
            tri = 4.0 * cyc
        elif cyc < 0.75:
            tri = 2.0 - 4.0 * cyc
        else:
            tri = 4.0 * cyc - 4.0
        return p[0] + p[2] * tri
    if code == 5:
        T = p[9]
        k = (p[8] - p[7]) / T
        ts = t if t < T else T
        phase = 2.0 * pi * (p[7] * ts + 0.5 * k * ts * ts)
        if t > T:
            phase += 2.0 * pi * p[8] * (t - T)
        return p[0] + p[2] * sin(phase + p[4])
    return p[0] + np.interp(t, pwl_t, pwl_y)


def signal_upd(tm, e, y, state, code, p, samples, pwl_t, pwl_y):
    state[0] += 1.0


class Constant(Algebraic):
    """y = value: a held value, not a sampled one (Specs 6.1.3).

    The one block without inputs and without a clock. Its output is
    set when the block is made, so every reader sees it from the first
    tick, and it never fires: an algebraic block fires when a source
    fires, and a constant has none. A clocked constant writing the same
    value at every tick of a domain was the first form and was REPLACED
    (Anton, 2026-11-17: "the constant has a clock input, which is not
    necessary"). A fixed set point that must change during the run is a
    ``Signal``.

    :param value: the output value
    """
    inputs = ()
    outputs = ("y",)
    kernels = (constant_out,)

    def __init__(self, value):
        self.value = float(value)
        self.y = self.value              # held from the start, resume included
        super().__init__()
        self.params = (self.value,)


# One signal source for every waveform (Anton, 2026-11-16: "we make a
# signal source and the signal can be a sine, a chirp, a square wave, a
# triangle, noise, or pwl from a file"). Separate Step, Ramp, WhiteNoise
# and Samples classes were REPLACED by this the same day. The waveform
# is evaluated in the kernel at the time of the tick (Specs 15.2, step
# 12.1, 2026-11-20): with a driven reference clock the times of the
# ticks are not known before the run. The samples made in advance, "an
# array and an index" (2026-11-16), were REPLACED by that; noise keeps
# its sample array, drawn in advance by the seed, and pwl its points.
#
# Every waveform has ``offset`` and ``delay``: before ``delay`` the
# output is ``offset``. The table gives the other parameters with their
# defaults; None marks a required one.

WAVEFORMS = {
    "step":     {"amplitude": 1.0},
    "ramp":     {"slope": None},
    "sine":     {"amplitude": 1.0, "frequency": None, "phase": 0.0},
    "square":   {"amplitude": 1.0, "frequency": None, "phase": 0.0,
                 "duty": 0.5},
    "triangle": {"amplitude": 1.0, "frequency": None, "phase": 0.0},
    "chirp":    {"amplitude": 1.0, "f_start": None, "f_end": None,
                 "duration": None, "phase": 0.0},
    "noise":    {"sigma": None, "density": None, "distribution": "gaussian",
                 "seed": 0},
    "pwl":      {"points": None, "path": None, "column": 1},
}

_DISTRIBUTIONS = ("gaussian", "uniform")


class Signal(Clocked):
    """A signal source: one sample per tick of its domain, output ``y``.

    :param waveform: one of ``WAVEFORMS``: "step", "ramp", "sine",
                     "square", "triangle", "chirp", "noise", "pwl"
    :param offset: value added to every waveform; the output before
                   *delay* (default 0)
    :param delay: time [s] at which the waveform starts (default 0)
    :param parameters: the parameters of the waveform, see below

    Time t is the physical time of the tick (Specs 15.2): the tick
    count times the master tick with a nominal clock, the accumulated
    tick durations with a driven one; t' = t - delay.

    - step: ``offset`` before, ``offset + amplitude`` from t' = 0 on.
    - ramp: ``offset + slope t'``.
    - sine: ``amplitude sin(2 pi frequency t' + phase)``, phase in
      degrees.
    - square: ``+amplitude`` for the first ``duty`` part of every period,
      ``-amplitude`` for the rest; ``phase`` in degrees shifts it.
    - triangle: between ``-amplitude`` and ``+amplitude``, starting at
      zero and rising; ``phase`` in degrees shifts it.
    - chirp: a sine whose frequency rises linearly from ``f_start`` to
      ``f_end`` in ``duration`` seconds and stays at ``f_end`` after.
    - noise: white, always; a shaped spectrum is a filter behind it
      (Specs 6.1.1). The level is ``sigma``, the RMS per sample, or
      ``density``, the one-sided spectral density in V^2/Hz, converted
      with the sample rate: sigma^2 = density f_s / 2. ``distribution``
      is "gaussian" or "uniform" (same RMS, width sigma sqrt(12)).
      ``seed``: the same seed gives the same sequence in every run; two
      sources need two seeds. In run ``r`` of ``runSpectrum(averages=K)`` the sequence
      is another one, independent of the others, derived from the seed
      and r. Run 0 has the sequence of a single run.
    - pwl: piecewise linear through ``points``, a sequence of (t, y)
      pairs, or through a text file ``path`` read with ``numpy.loadtxt``
      (time in column 0, value in ``column``, default 1).
      Before the first point the output is the first value, after the
      last point the last value. The run is shortened to the last point
      (``limit()``, Specs 6.2).

    The noise samples are made by ``prepare()``, called by the engine
    with the number of firings of the run. By hand: set ``Ts`` and
    call ``prepare(n)`` first. The state is the index of the next
    sample; a continuation after ``load_state()`` makes the sequence
    again from the start and goes on at the index. The other waveforms
    are formulas of the time (``signal_out``).
    """
    inputs = ()
    outputs = ("y",)
    kernels = (signal_out, signal_upd)
    # the source evaluates its formula at the edge of its own tick, tm + e
    # (Anton, 2026-11-28; Specs 18.7). So it needs no interpolation and
    # CARRIES NO SLOPE: its output is a sample taken at a jittered
    # instant, and a reader takes that number as it is. Carrying a slope
    # instead, with the reader correcting by e y', was the first build and
    # was REPLACED: it is the linearisation of what the source can do
    # exactly, and within one domain the two would correct twice.
    uses_clock_error = True
    uses_time = True

    def __init__(self, waveform, offset=0.0, delay=0.0, **parameters):
        super().__init__(order=1)
        if waveform not in WAVEFORMS:
            raise ValueError("Signal: waveform must be one of %s"
                             % ", ".join(WAVEFORMS))
        table = WAVEFORMS[waveform]
        unknown = sorted(set(parameters) - set(table))
        if unknown:
            raise ValueError("Signal %s: unknown parameter%s %s"
                             % (waveform, "s" if len(unknown) > 1 else "",
                                ", ".join(unknown)))
        self.waveform = waveform
        self.offset, self.delay = float(offset), float(delay)
        self.parameters = dict(table)
        self.parameters.update(parameters)
        self._check()
        self.samples = np.zeros(1)
        self._pwl = None
        if waveform == "pwl":
            self._pwl = self._pwl_points()
        self._code = _SIGNAL_CODES[waveform]
        self._p = self._parameter_array()
        self._pwl_t = (np.asarray(self._pwl[0], dtype=float) if self._pwl
                       else np.zeros(1))
        self._pwl_y = (np.asarray(self._pwl[1], dtype=float) if self._pwl
                       else np.zeros(1))

    def _parameter_array(self):
        """The parameters as the kernel reads them (see ``signal_out``)."""
        p, out = self.parameters, np.zeros(10)
        out[0], out[1] = self.offset, self.delay
        for i, key in enumerate(("amplitude", "frequency", "phase", "duty",
                                 "slope", "f_start", "f_end", "duration"), 2):
            if p.get(key) is not None:
                out[i] = float(p[key])
        out[4] = np.radians(out[4])                       # phase in degrees
        return out

    def _check(self):
        p = self.parameters
        if self.waveform == "noise":
            if (p["sigma"] is None) == (p["density"] is None):
                raise ValueError("Signal noise: give sigma or density, "
                                 "not both")
            if p["distribution"] not in _DISTRIBUTIONS:
                raise ValueError("Signal noise: distribution must be one "
                                 "of %s" % ", ".join(_DISTRIBUTIONS))
            return
        if self.waveform == "pwl":
            if (p["points"] is None) == (p["path"] is None):
                raise ValueError("Signal pwl: give points or path, not both")
            return
        missing = sorted(k for k, v in p.items() if v is None)
        if missing:
            raise ValueError("Signal %s: missing parameter%s %s"
                             % (self.waveform,
                                "s" if len(missing) > 1 else "",
                                ", ".join(missing)))
        if self.waveform == "square" and not 0.0 < p["duty"] < 1.0:
            raise ValueError("Signal square: duty must be between 0 and 1")
        if self.waveform == "chirp" and p["duration"] <= 0.0:
            raise ValueError("Signal chirp: duration must be positive")

    def _pwl_points(self):
        p = self.parameters
        if p["path"] is not None:
            data = np.loadtxt(p["path"], ndmin=2)
            tp, yp = data[:, 0], data[:, int(p["column"])]
        else:
            pts = np.array([[float(a), float(b)] for a, b in p["points"]],
                           ndmin=2)
            if pts.size == 0:
                raise ValueError("Signal pwl: at least one point")
            tp, yp = pts[:, 0], pts[:, 1]
        if np.any(np.diff(tp) < 0):
            raise ValueError("Signal pwl: times must not decrease")
        return tp, yp

    @property
    def params(self):
        return (self._code, self._p, self.samples, self._pwl_t, self._pwl_y)

    @property
    def index(self):
        """Number of samples played so far."""
        return int(self.state[0])

    def _Ts(self):
        if self.Ts is None:
            raise ValueError("%s: the sample time is not set; add the "
                             "function to a system first" % (self,))
        return float(self.Ts)

    def rms(self):
        """Noise only: the RMS value per sample, from ``sigma`` or from
        ``density`` and the sample time of the domain."""
        p = self.parameters
        if p["sigma"] is not None:
            return float(p["sigma"])
        return sqrt(float(p["density"]) / (2.0 * self._Ts()))

    def limit(self):
        """pwl: firings up to and including the last point; else None."""
        if self._pwl is None:
            return None
        t_last = self._pwl[0][-1] + self.delay
        n = int(np.floor(t_last / self._Ts() + 1e-9)) + 1
        return max(n - self.index, 0)

    def prepare(self, firings):
        """Noise: draw the samples from the first tick of the run up to
        the index plus *firings*, by the seed. The other waveforms are
        formulas of the time and need nothing."""
        if self.waveform != "noise":
            return
        n = max(1, self.index + int(firings))
        p = self.parameters
        # realization 0 is the sequence of the seed itself, so a single run
        # is as it always was. Realization r is the r-th child of the
        # seed: independent of the seed's own sequence and of the other
        # children.
        entropy = np.random.SeedSequence(
            int(p["seed"]),
            spawn_key=(self.realization,) if self.realization else ())
        rng = np.random.default_rng(entropy)
        rms = self.rms()
        if p["distribution"] == "gaussian":
            self.samples = rms * rng.standard_normal(n)
        else:
            half = rms * sqrt(3.0)
            self.samples = rng.uniform(-half, half, n)


# ---------------------------------------------------------------------------
# Delay and filter sections
# ---------------------------------------------------------------------------

def _shift_in(state, start, d, value):
    """Shift register of length d at state[start:start+d]: value in."""
    for i in range(start + d - 1, start, -1):
        state[i] = state[i - 1]
    state[start] = value


def delay_out(x, state, d):
    if d == 0:
        return x
    return state[d - 1]


def delay_upd(x, y, state, d):
    if d > 0:
        _shift_in(state, 0, d, x)


def bilin_out(x, state, b, a):
    return b[0] * x + state[0]


def bilin_upd(x, y, state, b, a):
    state[0] = b[1] * x - a[1] * y


def biquad_out(x, state, b, a):
    return b[0] * x + state[0]


def biquad_upd(x, y, state, b, a):
    state[0] = state[1] + b[1] * x - a[1] * y
    state[1] = b[2] * x - a[2] * y


def fir_out(x, state, taps):
    y = taps[0] * x
    for i in range(state.shape[0]):
        y += taps[i + 1] * state[i]
    return y


def fir_upd(x, y, state, taps):
    n = state.shape[0]
    if n > 0:
        _shift_in(state, 0, n, x)


def _normalise(b, a, nb, na, name):
    b = [float(v) for v in b]
    a = [float(v) for v in a]
    if len(b) != nb or len(a) != na:
        raise ValueError("%s: expected %d numerator and %d denominator "
                         "coefficients" % (name, nb, na))
    if a[0] == 0.0:
        raise ValueError("%s: a0 must be nonzero" % name)
    return [v / a[0] for v in b], [v / a[0] for v in a]


class Delay(Clocked):
    """Delay of d cycles of its domain, a shift register.

    :param d: number of stages (>= 0). With d = 0 the output is the
              input of the same tick, a direct output, and it holds
              until the next tick of the domain: a sample and hold.
    """
    inputs = ("x",)
    outputs = ("y",)
    kernels = (delay_out, delay_upd)

    def __init__(self, d):
        d = int(d)
        if d < 0:
            raise ValueError("Delay: d must be >= 0")
        super().__init__(order=d)
        self.direct = {"y"} if d == 0 else set()
        self.params = (d,)


def _mux_kernels(n):
    """The kernels of an n-input multiplexer. The number of inputs is the
    number of arguments of a kernel, so the kernels are written as source
    text for this n and compiled here. They carry that text in
    ``kernel_source``, which the tick program copies (``KernelSource``).
    The state is the position of the selected input."""
    ins = ", ".join("x%d" % i for i in range(n))
    out = ["def mux%d_out(%s, state):" % (n, ins),
           "    i = int(state[0])"]
    for i in range(n - 1):
        out += ["    if i == %d:" % i, "        return x%d" % i]
    out += ["    return x%d" % (n - 1), ""]
    upd = ["def mux%d_upd(%s, y, state):" % (n, ins),
           "    if state[0] + 1.0 >= %d.0:" % n,
           "        state[0] = 0.0",
           "    else:",
           "        state[0] = state[0] + 1.0", ""]
    kernels = []
    for lines, name in ((out, "mux%d_out" % n), (upd, "mux%d_upd" % n)):
        text = "\n".join(lines)
        namespace = {}
        exec(compile(text, "<mux%d>" % n, "exec"), namespace)
        fn = namespace[name]
        fn.__module__ = __name__
        fn.kernel_source = text
        kernels.append(fn)
    return tuple(kernels)


class Mux(Clocked):
    """Clocked multiplexer with n data inputs ``x0 ... x(n-1)``.

    At each tick of its clock it passes the selected input to the output
    and selects the next one, cyclically. Between two ticks the output
    holds (Specs 2.7). The output is direct.

    :param n: number of data inputs (>= 2). The pins depend on n.
    :param start: the input passed at the first tick (0 ... n-1).

    State: [position of the selected input].
    """
    inputs = ("x0", "x1")               # for n = 2; an instance has its own
    outputs = ("y",)
    #: the constructor parameter that fixes the pins, and the pins for a
    #: value of it. The symbol is generated for one value (Specs 2.7.2).
    size_param = "n"

    @staticmethod
    def inputs_for(n):
        return tuple("x%d" % i for i in range(int(n)))

    def __init__(self, n=2, start=0):
        n, start = int(n), int(start)
        if n < 2:
            raise ValueError("Mux: n must be >= 2")
        if not 0 <= start < n:
            raise ValueError("Mux: start must be in 0 ... %d" % (n - 1))
        super().__init__(order=1)
        self.n = n
        self.inputs = self.inputs_for(n)
        self.kernels = _mux_kernels(n)
        self.params = ()
        self.direct = {"y"}
        self.state[0] = float(start)


def _demux_kernels(n):
    """The kernels of an n-output demultiplexer, written as source text
    for this n like the kernels of ``Mux``. The state is the position of
    the selected output, followed by the n held output values."""
    outs = ", ".join("y%d" % i for i in range(n))
    sel = ["    i = int(state[0])",
           "    return (" + ", ".join(
               "x if i == %d else state[%d]" % (k, k + 1) for k in range(n)) + ")"]
    out = ["def demux%d_out(x, state):" % n] + sel + [""]
    upd = ["def demux%d_upd(x, %s, state):" % (n, outs),
           "    i = int(state[0])",
           "    state[i + 1] = x",
           "    if state[0] + 1.0 >= %d.0:" % n,
           "        state[0] = 0.0",
           "    else:",
           "        state[0] = state[0] + 1.0", ""]
    kernels = []
    for lines, name in ((out, "demux%d_out" % n), (upd, "demux%d_upd" % n)):
        text = "\n".join(lines)
        namespace = {}
        exec(compile(text, "<demux%d>" % n, "exec"), namespace)
        fn = namespace[name]
        fn.__module__ = __name__
        fn.kernel_source = text
        kernels.append(fn)
    return tuple(kernels)


class Demux(Clocked):
    """Clocked demultiplexer with n outputs ``y0 ... y(n-1)``.

    At each tick of its clock it samples the input into the selected
    output and selects the next output, cyclically. Every other output
    holds its value (Specs 2.7.5). The outputs are direct. Before its
    first sample an output is 0.

    :param n: number of outputs (>= 2). The pins depend on n.
    :param start: the output that takes the first sample (0 ... n-1).

    State: [position of the selected output, held value of every output].
    """
    inputs = ("x",)
    outputs = ("y0", "y1")              # for n = 2; an instance has its own
    #: the constructor parameter that fixes the pins, and the outputs for
    #: a value of it. The symbol is generated for one value.
    size_param = "n"

    @staticmethod
    def outputs_for(n):
        return tuple("y%d" % i for i in range(int(n)))

    def __init__(self, n=2, start=0):
        n, start = int(n), int(start)
        if n < 2:
            raise ValueError("Demux: n must be >= 2")
        if not 0 <= start < n:
            raise ValueError("Demux: start must be in 0 ... %d" % (n - 1))
        super().__init__(order=n + 1)
        self.n = n
        self.outputs = self.outputs_for(n)
        self.kernels = _demux_kernels(n)
        self.params = ()
        self.direct = set(self.outputs)
        self.state[0] = float(start)


class Bilin(Clocked):
    """First-order section, transposed direct form 2 (floating point).

    H(z) = (b0 + b1 z^-1) / (1 + a1 z^-1), coefficients normalised by
    a0 at creation. ``ztransfer`` holds H(z) in ``ini.z``. The output
    is direct when b0 is nonzero.

    :param b: [b0, b1]
    :param a: [a0, a1]
    """
    inputs = ("x",)
    outputs = ("y",)
    kernels = (bilin_out, bilin_upd)

    def __init__(self, b, a):
        super().__init__(order=1)
        b, a = _normalise(b, a, 2, 2, "Bilin")
        self.b, self.a = np.array(b), np.array(a)
        self.params = (self.b, self.a)
        self.direct = {"y"} if b[0] != 0.0 else set()
        self.ztransfer = _ztransfer(b, a)


class Biquad(Clocked):
    """Second-order section, transposed direct form 2 (floating point).

    H(z) = (b0 + b1 z^-1 + b2 z^-2) / (1 + a1 z^-1 + a2 z^-2),
    coefficients normalised by a0 at creation. Transposed direct form 2
    is the floating-point choice: two state values, no mantissa
    swamping. (Direct form 1 is the fixed-point choice and comes with
    the fixed-point library.) ``ztransfer`` holds H(z) in ``ini.z``.
    The output is direct when b0 is nonzero.

    :param b: [b0, b1, b2]
    :param a: [a0, a1, a2]
    """
    inputs = ("x",)
    outputs = ("y",)
    kernels = (biquad_out, biquad_upd)

    def __init__(self, b, a):
        super().__init__(order=2)
        b, a = _normalise(b, a, 3, 3, "Biquad")
        self.b, self.a = np.array(b), np.array(a)
        self.params = (self.b, self.a)
        self.direct = {"y"} if b[0] != 0.0 else set()
        self.ztransfer = _ztransfer(b, a)


class FIR(Clocked):
    """Finite impulse response filter.

    y[n] = sum_k taps[k] x[n-k]. The state holds the last len(taps)-1
    inputs. The output is direct when taps[0] is nonzero. ``ztransfer``
    holds H(z), a polynomial in 1/z.

    :param taps: the impulse response, at least one tap
    """
    inputs = ("x",)
    outputs = ("y",)
    kernels = (fir_out, fir_upd)

    def __init__(self, taps):
        taps = np.array([float(v) for v in taps])
        if taps.size < 1:
            raise ValueError("FIR: at least one tap")
        super().__init__(order=taps.size - 1)
        self.taps = taps
        self.params = (self.taps,)
        self.direct = {"y"} if taps[0] != 0.0 else set()
        self.ztransfer = _ztransfer(list(taps), [1.0])


# ---------------------------------------------------------------------------
# Rate converters (Specs 19)
# ---------------------------------------------------------------------------
#
# A rate converter has two parts, each on its own clock (Anton,
# 2026-12-04: "Two parts of a block can operate at a different tick, its
# a matter of architecture"). The input part takes the input at each tick
# of the input clock ci, by the kernel input_kernel. The output part
# gives the output at each tick of the output clock co, the domain of the
# function (Specs 2.7), by the kernel pair kernels. When both clocks tick
# at the same master tick, the input part comes first. Any ratio of the
# two clocks is allowed.
#
# The output part takes no input. Its kernels get the input x by the
# kernel convention (Specs 2.8) and ignore it.
#
# REPLACED the same day: an integer ratio (Anton: "Yes my algorithm!"),
# the pins cp and cs (Anton: "It should be ci and co for input and
# output"), and converters on one clock, which found the windows from the
# periods and the first ticks of both clocks (Anton: "That's why I wanted
# two clocks and not one"). The alternatives are in Specs 19.6.

def downsample_in(x, state):
    state[0] += x
    state[1] += 1.0


def downsample_out(x, state):
    if state[1] > 0.0:
        return state[0] / state[1]
    return state[2]


def downsample_upd(x, y, state):
    state[0] = 0.0
    state[1] = 0.0
    state[2] = y


def upsample_in(x, state):
    state[0] = x


def upsample_out(x, state):
    return state[0]


def upsample_upd(x, y, state):
    state[0] = 0.0


class Downsample(Clocked):
    """Downsampler: the mean of the inputs per tick of the output clock.

    Specs 19.2. The input clock ci is on the input side, the output
    clock co on the output side. At each tick of ci the input part adds
    the input to a register and 1 to a count. At each tick of co the
    output part gives the register divided by the count and sets both
    to zero. When both clocks tick at once, the input part comes first.
    When ci did not tick since the previous tick of co, the count is
    zero and the output keeps its value. Any ratio of the two clocks is
    allowed.

    With an integer ratio N every mean holds N inputs, and the mean has
    a zero at every multiple of the frequency of co below the frequency
    of ci. With another ratio the count varies, and these zeros are not
    exact.

    State: [register, count, output].
    """
    inputs = ("x",)
    outputs = ("y",)
    kernels = (downsample_out, downsample_upd)
    input_kernel = staticmethod(downsample_in)

    def __init__(self):
        super().__init__(order=3)
        self.direct = {"y"}


class Upsample(Clocked):
    """Upsampler: each input once at the output clock, zeros between.

    Specs 19.3. The input clock ci is on the input side, the output
    clock co on the output side. At each tick of ci the input part sets
    a register to the input. At each tick of co the output part gives
    the register and sets it to zero. When both clocks tick at once, the
    input part comes first. Any ratio of the two clocks is allowed. With
    a ratio that is not an integer, the number of zeros between two
    inputs varies.

    The gain is 1, and there is no interpolation. With an integer ratio
    the output has images at the multiples of the frequency of ci, which
    a filter clocked by co removes.

    State: [register].
    """
    inputs = ("x",)
    outputs = ("y",)
    kernels = (upsample_out, upsample_upd)
    input_kernel = staticmethod(upsample_in)

    def __init__(self):
        super().__init__(order=1)
        self.direct = {"y"}


# ---------------------------------------------------------------------------
# CORDIC and NCO
# ---------------------------------------------------------------------------
#
# The CORDIC is in the product: a fixed-point one and later one built
# from shift registers and adders follow. Replacing it by cos and sin
# for speed was REJECTED (Anton, 2026-11-16).

# The pipeline is a ring of d slots: a sample stays in its slot and is
# advanced in place by the n iterations of its stage, the slot of stage j
# is (head + j) mod d, and a new sample takes the slot the finished one
# leaves. The stage loop is written out in the kernel: a helper called
# per stage cost as much as the iterations under numba (NCO + CordicIQ at
# 1 GHz, compiled: n = 1, d = 24 went from 280 to 199 ns per tick, n = 24,
# d = 1 from 129 to 110; the old batch block with 24 registers took 163;
# 2026-11-19). Moving the samples one slot per tick instead of the ring
# was the first form and was REPLACED the same day.

def cordic_iq_out(x, phi, state, theta, pow2, k, n, d):
    slot = int(state[5 * d]) + d - 1
    if slot >= d:
        slot -= d
    s = 5 * slot
    sign = state[s + 4]
    return state[s] * k * sign, state[s + 1] * k * sign


def cordic_iq_upd(x, phi, I, Q, state, theta, pow2, k, n, d):
    head = int(state[5 * d]) - 1
    if head < 0:
        head = d - 1
    state[5 * d] = head
    phi = (phi + pi) % (2.0 * pi) - pi
    sign = 1.0
    if phi > pi / 2:
        phi -= pi
        sign = -1.0
    elif phi < -pi / 2:
        phi += pi
        sign = -1.0
    s = 5 * head
    state[s + 3], state[s + 4] = phi, sign
    y = 0.0
    angle = 0.0
    # the stages inline, not through a helper: a call per stage cost as
    # much as the iterations (2026-11-19)
    for j in range(d):
        if j > 0:
            slot = head + j
            if slot >= d:
                slot -= d
            s = 5 * slot
            x, y, angle, phi = state[s], state[s + 1], state[s + 2], state[s + 3]
        i = j * n
        for m in range(n):
            p2 = pow2[i]
            if angle < phi:
                angle += theta[i]
                x, y = x - y * p2, x * p2 + y
            else:
                angle -= theta[i]
                x, y = x + y * p2, -x * p2 + y
            i += 1
        state[s], state[s + 1], state[s + 2] = x, y, angle


def cordic_mag_out(x, y, state, theta, pow2, k, n, d):
    slot = int(state[2 * d]) + d - 1
    if slot >= d:
        slot -= d
    return state[2 * slot] * k


def cordic_mag_upd(x, y, A, state, theta, pow2, k, n, d):
    head = int(state[2 * d]) - 1
    if head < 0:
        head = d - 1
    state[2 * d] = head
    s = 2 * head
    if x < 0.0:
        x = -x
    for j in range(d):
        if j > 0:
            slot = head + j
            if slot >= d:
                slot -= d
            s = 2 * slot
            x, y = state[s], state[s + 1]
        i = j * n
        for m in range(n):
            p2 = pow2[i]
            dx, dy = x * p2, y * p2
            if y >= 0.0:
                x += dy
                y -= dx
            else:
                x -= dy
                y += dx
            i += 1
        state[s], state[s + 1] = x, y


class _CordicBlock(Clocked):
    """Common part: a pipeline of d stages, each stage n iterations per
    tick, n * d iterations per sample, the output d ticks after the
    input; a ring of d slots and a head index as the state. The
    parameters are the tables of the n * d rotations, the gain, n and d. One model for different implementations, as fast as
    the iterations allow (Anton, 2026-11-19): n = 1, d = 24 is the
    pipelined hardware, n = 24, d = 1 the batch. All iterations in the
    tick of the input followed by d registers (n the total, d >= 0)
    was the first form and was REPLACED the same day."""

    _per_stage = 5

    def __init__(self, n, d):
        n, d = int(n), int(d)
        if n < 1:
            raise ValueError("%s: n, the iterations per tick, must be >= 1"
                             % type(self).__name__)
        if d < 1:
            raise ValueError("%s: d, the number of ticks, must be >= 1"
                             % type(self).__name__)
        super().__init__(order=d * self._per_stage + 1)      # the slots and the head
        self.n, self.d = n, d
        total = n * d
        self.theta = np.array([atan2(1.0, 2.0**i) for i in range(total)])
        self.pow2 = np.array([2.0**-i for i in range(total)])
        k = 1.0
        for i in range(total):
            k *= 1.0 / sqrt(1.0 + 2.0**(-2 * i))
        self.k = k
        self.params = (self.theta, self.pow2, self.k, n, d)


class CordicIQ(_CordicBlock):
    """CORDIC I/Q modulator in rotational mode, as a pipeline.

    I = x cos(phi), Q = x sin(phi), no limit on x and phi.

    :param n: iterations per tick (per stage)
    :param d: number of ticks (stages): n * d iterations per sample,
              the outputs d ticks after the inputs
    """
    inputs = ("x", "phi")
    outputs = ("I", "Q")
    kernels = (cordic_iq_out, cordic_iq_upd)
    _per_stage = 5


class CordicMag(_CordicBlock):
    """CORDIC magnitude detector in vectoring mode, as a pipeline.

    A = sqrt(x^2 + y^2).

    :param n: iterations per tick (per stage)
    :param d: number of ticks (stages), as for ``CordicIQ``
    """
    inputs = ("x", "y")
    outputs = ("A",)
    kernels = (cordic_mag_out, cordic_mag_upd)
    _per_stage = 2


def nco_out(x, ph, state, Ts, f_c, kF, df_min, df_max, ph_prev):
    """The phase of the integrator with the input phase *ph* added AFTER
    it (Specs 17.7.2), wrapped into [-pi, pi), and the deviation.

    With ``ph`` zero the result is the integrator's phase itself, bit for
    bit: the wrap of the sum is reached only where the sum leaves the
    interval.
    """
    phi = state[0]
    if ph != 0.0:
        phi += ph
        if phi >= pi or phi < -pi:
            phi = (phi + pi) % (2.0 * pi) - pi
    return phi, state[1]


def nco_slope(x, ph, dx, dph, state, Ts, f_c, kF, df_min, df_max, ph_prev):
    """The SLOPE of the phase output in rad/s (Specs 18.7.1, 13.4.c): the
    frequency of the interval that led to this tick, plus the rate of the
    input phase over that same interval.

    The NCO's model gives its phase WITHIN the tick: the frequency does
    not change there, so the integrator's phase is linear, and the input
    phase is linear too because it is read as foh. Both terms are the
    slope over the interval that LED to the tick, which is the causal
    placement of Specs 15.7: the interval ahead is not known yet.
    """
    rate = 2.0 * pi * (f_c + state[1])
    if Ts > 0.0:
        rate += (ph - ph_prev[0]) / Ts
    return rate


def nco_upd(x, ph, phi, fdev, state, Ts, f_c, kF, df_min, df_max, ph_prev):
    f = kF * x
    if f > df_max:
        f = df_max
    elif f < df_min:
        f = df_min
    p = state[0] + 2.0 * pi * Ts * (f_c + f)
    if p >= pi:
        p -= 2.0 * pi
    elif p < -pi:
        p += 2.0 * pi
    state[0] = p
    state[1] = f
    ph_prev[0] = ph


class NCO(Clocked):
    """Numerically controlled oscillator: an integrator accumulating
    phase. The sine generation is a separate ``CordicIQ`` block behind
    it, with x = amplitude and phi = this phase (the CORDIC inside the
    NCO of the reference example was taken apart, Anton, 2026-11-16).

    Input ``x``: set point. The frequency is f_c + k_F x, with the
    deviation k_F x limited to [df_min, df_max]. Outputs ``phi`` (rad,
    in [-pi, pi)) and ``fdev`` (Hz, the limited deviation), both from
    the state: the set point read at a tick changes the phase and the
    deviation of the next tick. No feedthrough from ``x``, so a loop may
    close through the NCO.

    Input ``ph``: a phase in rad, ADDED AFTER THE INTEGRATOR (Specs
    17.7.2). It does not accumulate, and it is a feedthrough: it reaches
    the output of its own tick. Its uses are the phase noise of an
    oscillator, from a noise source or from filtered noise, and phase
    modulation. It is OPTIONAL (``optional_inputs``, Specs 2.2.1):
    unwired it is zero, and the block then runs exactly as before it had
    the pin. Between the ticks it is read as foh, linear
    over the interval that led to the tick, so the phase of the model
    stays linear within the tick and ``phi`` CARRIES A SLOPE (Specs
    18.7.1): a reader whose clock has a timing error sees the phase at
    its own instant.

    The limits were called ``fmin`` and ``fmax`` until 2026-11-17 and
    were read as the frequency range of the oscillator, which they are
    not (Anton: "fmin and fmax must be the limits, not the deviation
    limits; if the original NCO meant deviation limits, the names must
    change"). Deviation limits are kept, since with tight limiting the
    values need few digits; the names now say so.

    :param f_c: centre frequency, the frequency at x = 0 [Hz]
    :param kF: frequency sensitivity [Hz per unit of x]
    :param df_min: lower limit of the frequency deviation [Hz]
    :param df_max: upper limit of the frequency deviation [Hz]
    :param x0: the set point before the start of the run (Specs 21.5):
               the first deviation is k_F x0, limited as every
               deviation is; the phase starts at 0. 0 is the zero state

    State: [phase, deviation].
    """
    inputs = ("x", "ph")
    optional_inputs = ("ph",)
    outputs = ("phi", "fdev")
    kernels = (nco_out, nco_upd)
    slope_outputs = ("phi",)
    slope_kernel = nco_slope

    def __init__(self, f_c, kF, df_min, df_max, x0=0.0):
        super().__init__(order=2)
        self.f_c, self.kF = float(f_c), float(kF)
        self.df_min, self.df_max = float(df_min), float(df_max)
        self.x0 = float(x0)
        self.direct = {"phi"}             # the input phase reaches it
        self.direct_from = {"phi": ("ph",)}   # ... and only that input, so a
                                              # loop still closes through x
        # the input phase of the previous tick, for the foh rate of
        # nco_slope. In the params and not in the state: the state is the
        # model's, [phase, deviation], and a resume restores that. One
        # rate is lost over a resume, as the Filter's du is.
        self.ph_prev = np.zeros(1)

    @property
    def params(self):
        Ts = 0.0 if self.Ts is None else float(self.Ts)
        return (Ts, self.f_c, self.kF, self.df_min, self.df_max,
                self.ph_prev)

    def start(self):
        """The deviation of the set point x0 at the start of a run (Specs
        21.5.b), limited as ``nco_upd`` limits it, written into the
        state vector the program holds."""
        if self.x0 == 0.0:
            return
        self.state[1] = min(max(self.kF * self.x0, self.df_min), self.df_max)


def _pd_difference(a, b, state):
    """The difference of two wrapped phases and the wrap count it reaches
    this tick: ``(d, n)`` with *d* in [-pi, pi) and *n* the count AFTER
    this tick, not yet clamped and not yet written to the state.

    Both kernels of the detector call this, so the output of a tick and
    the state that follows it are computed from one piece of
    arithmetic.
    """
    d = a - b
    if d >= pi:
        d -= 2.0 * pi
    elif d < -pi:
        d += 2.0 * pi
    n = state[0]
    step = d - state[1]
    if step > pi:                        # the difference wrapped downwards
        n -= 1.0
    elif step < -pi:
        n += 1.0
    return d, n


def pd_out(a, b, state, gain, rng, n_max):
    d, n = _pd_difference(a, b, state)
    cycles = d / (2.0 * pi) + n
    if cycles > rng:
        cycles = rng
    elif cycles < -rng:
        cycles = -rng
    return gain * cycles


def pd_upd(a, b, y, state, gain, rng, n_max):
    d, n = _pd_difference(a, b, state)
    if n > n_max:                        # clamped where the output saturates
        n = n_max
    elif n < -n_max:
        n = -n_max
    state[0] = n
    state[1] = d


class PhaseDetector(Clocked):
    """Phase detector: y = gain (a - b) / 2 pi, the phase difference in cycles. With a frequency difference y keeps growing, positive when a is faster, up to +/- gain cycles.

    At SYSTEM level (Specs 17.3) the output is
    proportional to the difference of the two input phases and saturates
    with a SIGN, positive when the signal on ``a`` has the shorter
    period and negative when the one on ``b`` has.

    Inputs ``a`` and ``b``: two phases in rad, each wrapped to
    [-pi, pi), as the ``NCO`` gives them. Output ``y``: the gain times
    the difference in CYCLES, clipped to the linear range. The output is
    direct: it is the difference of the phases of its own tick.

    That saturation with a sign is what makes it a phase-FREQUENCY
    detector, and it needs no frequency comparison: the difference of
    the UNWRAPPED phases grows while one input is faster. So the block
    keeps the wrap count of the difference as its state, CLAMPED one
    cycle beyond the linear range, and nothing in it grows without
    bound.

    The count starts at zero, so the difference WITHIN one cycle is
    measured from the first tick and whole cycles are counted FROM
    THERE. A real detector cannot know how many cycles its inputs
    started apart either.

    What the clamp costs: an excursion beyond the clamped count FORGETS
    the cycles beyond it. The output then stays at its limit until the
    stored count has unwound, so it leaves saturation that many cycles
    early, and at equal phases the detector reads the forgotten cycles
    as an offset. In a loop that is a lock a whole number of cycles
    away, which is the same phase; in an open sweep it is visible. The input phases must not change by more than
    half a cycle per tick, or the direction of the wrap is not
    recoverable; that is the Nyquist limit of a phase signal (Specs
    16.7).

    ADD IT TO THE REFERENCE DOMAIN, not to the master clock (Specs
    17.3.7). The real detector sees the reference once per edge, so
    reference noise above half the reference frequency folds down. A
    block reading the difference every master tick would not fold it,
    and a noise study would then be wrong.

    What it does NOT show, so that nobody looks for it in a result
    (Specs 17.3.8): the ripple at the reference rate and the reference
    spurs that come from it, the discrete cycle slip, the dead zone,
    and any asymmetry between the two directions. For those, the
    implementation-level detector on edge times is needed (Specs 17.4),
    which is not built.

    Four blocks, a Gain of -1, an Add2, a Gain and a Clip, nearly do
    this and were REJECTED as the answer (Specs 17.3.6): they hide the
    intent and the unwrap needs the state.

    :param gain: output value per CYCLE of phase difference
    :param cycles: the linear range in cycles; the output limit is
                   *gain* times this

    State: [wrap count, previous difference].
    """
    inputs = ("a", "b")
    outputs = ("y",)
    kernels = (pd_out, pd_upd)

    def __init__(self, gain, cycles):
        super().__init__(order=2)
        self.gain = float(gain)
        self.cycles = float(cycles)
        if self.cycles <= 0.0:
            raise ValueError("PhaseDetector: the linear range must be "
                             "positive, in cycles")
        self.direct = {"y"}
        # one cycle beyond the range: the count then still tracks the
        # direction on the way back, and the output is already at its limit
        self.n_max = float(int(self.cycles) + 2)

    @property
    def params(self):
        return (self.gain, self.cycles, self.n_max)

    @property
    def saturation(self):
        """The output value at saturation, the gain times the range.
        NOT called ``limit``: that name is the engine's hook for the
        firings a function can still deliver (Specs 6.2), and a property
        of this name would shadow it."""
        return self.gain * self.cycles




# ---------------------------------------------------------------------------
# The programmable filter (Specs 10.3.3 to 10.3.6)
# ---------------------------------------------------------------------------
#
# One block in the diagram, two functions for the engine: the Filter in the
# domain of its signal clock cp, and its FilterUpdate in the domain of the
# update clock cu, a pacing domain. The coefficients are arrays the Filter
# holds as parameters and the FilterUpdate writes; the compiled program
# sees them by reference. A filter without parameters has no update: it
# realises its design once, when the program reads its parameters.

# The state-space form of a non-stationary filter (Specs 15.3, 15.4):
# x' = A x + B u, y = C x + D u, the controllable canonical form of the
# block's transfer (scipy.signal.tf2ss), which keeps its meaning under
# any change of the coefficients, a complex pair becoming two real poles
# or a double pole included (Anton, 2026-11-20: "you cannot just change
# this"). Stepped exactly over the actual tick T by the matrix
# exponential of the augmented matrix (Van Loan), computed by scipy in
# ``_discretise``:
#   zoh, the input held:  x[k+1] = Ad x[k] + G0 u[k]
#   foh, the input linear between the samples (the triangle hold):
#                         x[k+1] = Ad x[k] + (G0 - G1) u[k] + G1 u[k+1]
# The term in u[k+1] makes the output at tick k+1 depend on the input
# of that tick, which the Filter declares (direct output), so the state
# kept between the ticks is the part known at the end of the tick,
# x~[k+1] = Ad x[k] + Bd u[k] with Bd = G0 - G1, and x[k] = x~[k] + B2
# u[k] with B2 = G1 (zero for zoh). B2 belongs to the interval that LED
# to tick k, so with a varying tick the state record is the pair (x~,
# B2): ``ss_retime`` computes Ad, Bd and B2n, the weights of the NEXT
# interval, and the update takes B2n over as B2 once that interval is
# stepped. The engine calls the retime when the tick duration changed;
# it reaches scipy through numba's object mode, about thirty ticks of
# simulation per call, nothing for a switched or drifting clock, a
# factor thirty under a jittering one (Anton, 2026-11-20: acceptable, a
# fast kernel later, Specs 14). The modal form with closed-form blocks
# per pole was built first and REPLACED: it needed distinct poles and a
# fixed block structure, which a parameter update can break. foh
# removes the half-tick lag of the staircase for a sampled analog
# input; zoh is the exact one for a held input, a DAC.

try:
    from numba import objmode
except ImportError:                        # plain Python: the block does nothing
    import contextlib

    def objmode(**types):
        """numba's objmode without numba: called as numba's is, with the
        types of the variables the block assigns, and a context that does
        nothing. An object with __enter__ and __exit__ was used until
        2026-11-20 and REPLACED: `with objmode():` calls it, so every
        non-stationary filter failed without numba ("'_NoObjMode' object
        is not callable", Anton's Windows test, where numba did not
        import). Linux never took this branch."""
        return contextlib.nullcontext()


def _discretise(T, foh, A, B, Ad, Bd, B2n):
    """Ad, Bd and B2n of the state-space step over the sample period *T*,
    in place: one matrix exponential of the augmented matrix."""
    from scipy.linalg import expm
    n = A.shape[0]
    em = np.zeros((n + 2, n + 2))
    em[:n, :n] = A * T
    em[:n, n] = B * T
    em[n, n + 1] = 1.0
    ms = expm(em)
    Ad[:, :] = ms[:n, :n]
    g0 = ms[:n, n]
    g1 = ms[:n, n + 1]
    if foh:
        Bd[:] = g0 - g1
        B2n[:] = g1
    else:
        Bd[:] = g0
        B2n[:] = 0.0


_discretise.python_only = True            # reached through object mode, not compiled


def ss_out(x, state, A, B, C, D, Ad, Bd, B2, B2n, per, dt_cur, hold, xk,
           u_prev):
    y = D[0] * x
    for i in range(C.shape[0]):
        y += C[i] * (state[i] + B2[i] * x)
    return y


def ss_slope(x, dx, state, A, B, C, D, Ad, Bd, B2, B2n, per, dt_cur, hold,
             xk, u_prev):
    """The DERIVATIVE of the output of the analog model (Specs 18.7.1):

        y' = C (A x + B u) + D u'

    with x the state at the instant of the output, the same combination
    ``ss_out`` uses, u the input and u' its slope. One inner product per
    tick, no new matrix exponential. It does not change the state.
    """
    n = C.shape[0]
    y = D[0] * dx
    for i in range(n):
        row = B[i] * x
        for j in range(n):
            row += A[i, j] * (state[j] + B2[j] * x)
        y += C[i] * row
    return y


def ss_upd(x, y, state, A, B, C, D, Ad, Bd, B2, B2n, per, dt_cur, hold, xk,
           u_prev):
    """The state over one interval, for a program in which no timing
    error reaches the input (Specs 18.7.2, 13.10.c):

        x[k+1] = Phi x[k] + Gamma u[k]

    Phi (``Ad``) is the state transition over the interval, and Gamma
    (``Bd``) the weight of an input taken as constant over it. ``B2``
    holds the weight of the part of the input that the output of the
    tick already used, as in ``ss_out``.

    This is the step of 6.5.0. ``ss_upd_e`` is the same step with the
    correction for a step of the input inside the interval; a program
    whose inputs carry a timing error runs that one. TWO kernels and not
    one, measured 2026-11-28: the correction costs 36 ns per tick,
    because numba compiles each kernel on its own and does not inline
    it, and an error of 0.0 cannot fold the correction away, since
    x * 0.0 is not 0.0 for every x.

    ``u_prev`` is a parameter of the BLOCK, so every kernel of the block
    takes it. This one does not use it: it holds the input of the
    previous tick, which only the correction needs.
    """
    # xk is a scratch array of the block: an allocation per tick inside the
    # compiled loop cost a third of the step (Anton, 2026-11-20)
    n = C.shape[0]
    for i in range(n):
        xk[i] = state[i] + B2[i] * x
    for i in range(n):
        v = Bd[i] * x
        for j in range(n):
            v += Ad[i, j] * xk[j]
        state[i] = v
    for i in range(n):
        B2[i] = B2n[i]                     # the weight of the interval just stepped


def ss_upd_e(x, e_x, y, state, A, B, C, D, Ad, Bd, B2, B2n, per, dt_cur,
             hold, xk, u_prev):
    """The state over one interval, with the step of the input accounted
    for where it lies INSIDE the interval (Specs 18.7.2):

        x[k+1] = Phi x[k] + Gamma u[k] - Phi B du[k] e[k]

    Phi (``Ad``) is the state transition over the interval, Gamma
    (``Bd``) the weight of an input taken as constant over it, du[k] the
    step of the input and e[k] the timing error of the domain that
    drives the input: a positive e[k] means the input was still at
    u[k-1] over the first e[k] of the interval, so the filter is short
    of stimulus by a pulse of height du[k] and width e[k] at the start,
    carried over the whole interval by Phi. The error of the filter's
    OWN clock is not used here: an analog-model filter has no clock in
    reality (Specs 18.5).

    The correction is of the pulse form, and its error is of order
    (|A| e) squared. Stepping exactly, over e[k] and then over
    T - e[k], was considered and REJECTED (Specs 18.7): two matrix
    exponentials per tick, which is the re-discretisation this design
    exists to avoid.

    FOH is NOT corrected (2026-11-28): with foh the input is a ramp
    between the samples, so a jittered sample instant moves the ramp
    and the correction is a different derivation. Specs 18.7.2 covers
    the zoh case, the DAC output, which is what the DAC case is.

    ``ss_upd`` is this step WITHOUT the correction, and a program whose
    inputs carry no timing error runs that one
    (``kernels_no_input_error``, 13.10.c). Keep the two in step: the
    arithmetic here is the arithmetic there plus the pulse.
    """
    # xk is a scratch array of the block: an allocation per tick inside the
    # compiled loop cost a third of the step (Anton, 2026-11-20)
    n = C.shape[0]
    for i in range(n):
        xk[i] = state[i] + B2[i] * x
    pulse = 0.0
    if hold[0] < 0.5:
        pulse = (x - u_prev[0]) * e_x
    u_prev[0] = x
    if pulse != 0.0:
        for i in range(n):
            xk[i] -= B[i] * pulse
    for i in range(n):
        v = Bd[i] * x
        for j in range(n):
            v += Ad[i, j] * xk[j]
        state[i] = v
    for i in range(n):
        B2[i] = B2n[i]                     # the weight of the interval just stepped


def ss_retime(dt, A, B, C, D, Ad, Bd, B2, B2n, per, dt_cur, hold, xk,
              u_prev):
    """Ad, Bd and B2n for the master tick *dt*, the weights of the next
    interval: the sample period is ``per[0] * dt``; ``hold[0]`` 0 for
    zoh, 1 for foh. The step is computed by scipy, reached from the
    compiled program through object mode."""
    dt_cur[0] = dt
    with objmode():
        _discretise(per[0] * dt, hold[0] > 0.5, A, B, Ad, Bd, B2n)


def filter_out(x, state, gain, b, a):
    v = x
    for i in range(b.shape[0]):
        v = b[i, 0] * v + state[2 * i]
    return gain[0] * v


def filter_upd(x, y, state, gain, b, a):
    v = x
    for i in range(b.shape[0]):
        w = b[i, 0] * v + state[2 * i]
        state[2 * i] = state[2 * i + 1] + b[i, 1] * v - a[i, 1] * w
        state[2 * i + 1] = b[i, 2] * v - a[i, 2] * w
        v = w


# ---------------------------------------------------------------------------
# The realisation of a filter design in this library
# ---------------------------------------------------------------------------
#
# The design ends at the poles and zeros of its sections and the gain
# (``FilterResult.sections()``, Specs 2.13). The sample period, the
# discretisation and the coefficients of the blocks are the business of the
# library, here in floating point.

class Realisation:
    """The numeric realisation of a filter design (``FilterResult``) in
    floating point, for one sample period and one set of parameter values:
    ``gain`` (overall gain, not folded into a section), ``sections`` (list
    of ``{"kind": "biquad"|"bilin", "b": [...], "a": [1, ...]}`` or one
    ``{"kind": "fir", "taps": [...]}``), ``structure`` (the poles and zeros
    per section, for the next update of a programmable filter; None for a
    FIR), ``Ts`` and ``values``.

    ``functions()`` gives the section instances for a run script. The
    gain is a separate ``Gain`` block in the diagram. ``ztransfer`` is
    the z-domain transfer of the realisation in ``ini.z``.
    """

    def __init__(self, dataType, Ts, values, gain, sections, structure=None):
        self.dataType = dataType
        self.Ts = float(Ts)
        self.values = dict(values)
        self.gain = float(gain)
        self.sections = sections
        self.structure = structure

    def functions(self):
        """The section instances in cascade order (``Bilin``, ``Biquad``
        or one ``FIR``)."""
        out = []
        for sec in self.sections:
            if sec["kind"] == "biquad":
                out.append(Biquad(sec["b"], sec["a"]))
            elif sec["kind"] == "bilin":
                out.append(Bilin(sec["b"], sec["a"]))
            elif sec["kind"] == "fir":
                out.append(FIR(sec["taps"]))
            else:
                raise ValueError("unknown section kind %r" % sec["kind"])
        return out

    @property
    def ztransfer(self):
        from SLiCAP.SLiCAPmath import sectionsZ
        if self.dataType == "fir":
            return _ztransfer(list(self.sections[0]["taps"]), [1.0])
        return sectionsZ(self.gain, self.sections)

    def __repr__(self):
        return "Realisation(%s, Ts=%g, %d section%s)" % (
            self.dataType, self.Ts, len(self.sections),
            "" if len(self.sections) == 1 else "s")


def realise(design, Ts, values=None, previous=None):
    """The floating-point realisation of the filter *design*
    (``FilterResult``) for the sample period *Ts* and the parameter
    *values*: a ``Realisation``.

    The design gives the sections (``design.sections()``). An IIR section
    is discretised on its own with the method of the design, a FIR filter
    gets the impulse-invariant taps times the window. *previous* is the
    ``structure`` of an earlier realisation: the poles and zeros then keep
    their sections by continuity (Specs 10.3.5).
    """
    from SLiCAP.SLiCAPmath import coeffs2taps, discretiseSections
    sec = design.sections(values, previous)
    if sec.dataType == "fir":
        taps = coeffs2taps(sec.b, sec.a, Ts, design.length) * sec.window
        return Realisation("fir", Ts, sec.values, 1.0,
                           [{"kind": "fir", "taps": [float(v) for v in taps]}])
    return Realisation("iir", Ts, sec.values, sec.gain,
                       discretiseSections(sec.structure, Ts, design.method),
                       sec.structure)


def ztransfer(design, Ts=None, values=None):
    """The z-domain transfer in ``ini.z`` that this library executes for
    the filter *design*, for the sample period *Ts* and the parameter
    *values* (``design.coefficients()``). Without them: those of the
    evaluation ``makeFilter()`` made, or the filter's own Ts:

    - a stationary IIR filter: its gain times the product of its
      sections (``Realisation.ztransfer``);
    - a FIR filter: the polynomial of its taps;
    - a non-stationary IIR filter: the zoh or foh discretisation of the
      whole transfer, which the run steps in state-space form, as a
      product of first- and second-order factors computed with 50
      digits (``SLiCAPmath._holdZ``).

    A product of factors, not one polynomial: the float coefficients of
    one polynomial lose all accuracy for a filter with many poles close
    to z = 1 (2026-11-24). Use ``z2fourier()`` for the frequency
    response, or ``sweepData()`` for traces.

    :return: the z-transfer, or None with a warning when there is no
             sample period or the values do not match the parameters.
    :rtype: sympy.Expr, NoneType
    """
    Ts = design.period(Ts, "ztransfer")
    given = None if Ts is None else design.checked_values(values, "ztransfer")
    if given is None:
        return None
    if design.dataType == "fir" or design.stationary:
        return realise(design, Ts, given).ztransfer
    from SLiCAP.SLiCAPmath import _holdZ
    b, a = design.coefficients(given)
    return _holdZ(b, a, Ts, design.method or "zoh")


def _matrix_text(m):
    """A vector or matrix as one line per row, numbers to 10 digits."""
    m = np.atleast_2d(np.asarray(m, dtype=float))
    rows = ["  ".join("%.10g" % v for v in row) for row in m]
    return "\n    ".join(["[ " + rows[0]] + ["  " + r for r in rows[1:]]) + " ]" \
        if len(rows) > 1 else "[ " + rows[0] + " ]"


class Filter(Clocked):
    """The filter block of a design (``createIIR()`` or ``createFIR()``):
    the complete filter, all its sections and its gain, with the
    parameter update (Specs 10.3.3).

    :param design: the ``FilterResult``
    :param x0: the input value before the start: the run starts in the
               steady state for an input that has been x0 since the
               infinite past (Specs 20.1); 0 is the zero state

    Pins: ``x`` in, ``y`` out, the signal clock (the domain the block is
    added to). An IIR design runs as a cascade of second-order sections
    in transposed direct form 2, every section the same arithmetic as
    ``Biquad`` (a first-order remainder is a section with zero second
    coefficients); a FIR design runs as ``FIR``. The output is declared
    direct whatever the coefficients: they are not known when the block
    is made and may change. A loop closed through a programmable filter
    therefore needs another state output in the loop.

    A design with parameters (free symbols of the transfer) has an
    ``updater``, a ``FilterUpdate`` with one input per parameter, to be
    added to the domain of the update clock, or without a domain: the
    coefficients are then computed once, before the first block, from
    the values on the parameter pins (constants, Anton, 2026-11-18;
    in the diagram a cu pin without a clock). Without parameters
    ``updater`` is None and the coefficients are realised once, for the
    sample period of the signal clock, before the run starts (Specs
    10.3.4). ``realisation`` holds the last ``Realisation`` loaded.
    """
    inputs = ("x",)
    outputs = ("y",)
    from_design = True          # its symbol comes from a design, not from the class

    def __init__(self, design, x0=0.0):
        if not isinstance(design, FilterResult):
            raise TypeError("Filter: expected a FilterResult, got %r"
                            % type(design).__name__)
        self.design = design
        self.x0 = float(x0)
        self.realisation = None
        self.retime = None
        if design.dataType == "fir":
            super().__init__(order=design.length - 1)
            self.taps = np.zeros(design.length)
            self.kernels = (fir_out, fir_upd)
            self.params = (self.taps,)
        elif not design.stationary:
            # the state-space form (Specs 15.3), stepped exactly over the
            # actual tick, recomputed by ``ss_retime`` when the tick
            # changes; the sections of a stationary filter cannot be
            # recomputed in a kernel (the factorisation needs roots)
            from SLiCAP.SLiCAPmath import _laplaceRational
            _, den = _laplaceRational(design.laplace)
            n = den.degree()
            super().__init__(order=n)
            self.A = np.zeros((n, n))
            self.B = np.zeros(n)
            self.C = np.zeros(n)
            self.D = np.zeros(1)
            self.Ad = np.zeros((n, n))
            self.Bd = np.zeros(n)
            self.B2 = np.zeros(n)                 # the weight of the last step
            self.B2n = np.zeros(n)                # ... of the next one (retime)
            self.per = np.ones(1)
            self.dt_cur = np.zeros(1)
            self.hold = np.array([1.0 if design.method == "foh" else 0.0])
            self.xk = np.zeros(n)                 # scratch of the update kernel
            # the input of the previous tick, to form du of Specs 18.7.2.
            # In the params and not in the state: the state vector is the
            # model's, of order n, and a resume restores that. One du is
            # lost over a resume, as the tick duration dt_cur is.
            self.u_prev = np.zeros(1)
            self.uses_input_error = True
            self.kernels = (ss_out, ss_upd_e)
            # with no timing error on its input the block runs the step
            # without the correction, so a diagram without an e keeps the
            # program and the cost of 6.5.0 (13.10.c, measured 2026-11-28)
            self.kernels_no_input_error = (ss_out, ss_upd)
            # the state-space form holds A, B and C, so the model gives
            # the derivative of the output (Specs 18.12.5). The sections
            # of a stationary realisation hold z coefficients, whose state
            # is not the state of the analog filter, so that form declares
            # no slope.
            self.slope_outputs = ("y",)
            self.slope_kernel = ss_slope
            self.retime = ss_retime
            self.params = (self.A, self.B, self.C, self.D, self.Ad, self.Bd,
                           self.B2, self.B2n, self.per, self.dt_cur, self.hold,
                           self.xk, self.u_prev)
            self._loaded = False
        else:
            from SLiCAP.SLiCAPmath import _laplaceRational
            _, den = _laplaceRational(design.laplace)
            n = (den.degree() + 1) // 2          # sections, two poles each
            super().__init__(order=2 * n)
            self.gain = np.zeros(1)
            self.b = np.zeros((n, 3))
            self.a = np.zeros((n, 3))
            self.kernels = (filter_out, filter_upd)
            self.params = (self.gain, self.b, self.a)
        self.direct = {"y"}
        self.updater = FilterUpdate(self) if filter_pins(design) else None

    @property
    def stationary(self):
        return self.design.stationary or self.design.dataType == "fir"

    def design_period(self):
        """The sample period a stationary filter is realised for: the
        design's own ``Ts``, a property of the filter and of nothing
        else (Anton, 2026-11-20: "it must be an input on this widget").
        Taking the nominal period of the clock instead was built and
        REJECTED the same day."""
        if self.design.Ts is None:
            raise ValueError(
                "%s: the design %s has no sample period; a stationary filter "
                "is designed for its own sample period: Design... in the "
                "block's Properties, \"Sample period\", or Ts= of createIIR "
                "and createFIR" % (self.name, self.design.name or "of the block"))
        return float(self.design.Ts)

    def prepare(self, firings):
        """Before the run: a filter without parameters realises its
        design, for its design period (stationary) or for the nominal
        tick of its clock (non-stationary, ``load_ss``); one with
        parameters must have its updater in the system."""
        if self.updater is None:
            if self.stationary:
                if self.realisation is None:
                    self.load(realise(self.design, self.design_period()))
            elif not self._loaded:
                self.load_ss(*self.design.coefficients({}))
        elif self.updater.name is None:              # never added to the system
            raise ValueError(
                "%s: the design has the parameters %s; add %s.updater to the "
                "system, in the domain of the update clock, or without a "
                "domain to compute the coefficients once"
                % (self.name, ", ".join(filter_pins(self.design)), self.name))

    def load_ss(self, b, a):
        """Non-stationary: the state-space form of the transfer with the
        coefficients *b*, *a* into the arrays the program holds (the
        controllable canonical form, whose state keeps its meaning across
        a parameter update), and Ad, Bd for the current master tick (the
        nominal one before the run)."""
        from scipy.signal import tf2ss
        A, B, C, D = tf2ss(np.asarray(b, dtype=float), np.asarray(a, dtype=float))
        n = self.A.shape[0]
        if A.shape[0] != n:
            raise ValueError("%s: the design has %d poles now, %d before: the "
                             "structure of the filter is fixed at the start of "
                             "the run" % (self.name, A.shape[0], n))
        self.A[:, :] = A
        self.B[:] = B.ravel()
        self.C[:] = C.ravel()
        self.D[0] = float(np.asarray(D).ravel()[0]) if np.asarray(D).size else 0.0
        self._loaded = True
        if self.Ts is not None:
            self.per[0] = float(getattr(self, "period", 1))
            first = self.dt_cur[0] <= 0.0
            dt = self.dt_cur[0] if not first else self.Ts / self.per[0]
            ss_retime(dt, *self.params)
            if first:
                self.B2[:] = self.B2n                 # no step yet: the same weights

    def discrete_model(self):
        """``(Phi, Gamma)`` of the update at the nominal sample period
        (Specs 20.2): s[k+1] = Phi s[k] + Gamma u[k], for the state
        vector as the kernels store it. Needs the coefficients loaded."""
        n = self.order
        if self.design.dataType == "fir":
            # the shift register of fir_upd: the newest input first
            phi = np.zeros((n, n))
            for i in range(1, n):
                phi[i, i - 1] = 1.0
            gamma = np.zeros(n)
            if n:
                gamma[0] = 1.0
            return phi, gamma
        if not self.stationary:
            # ss_upd: s[k+1] = Ad (s[k] + B2 u[k]) + Bd u[k]
            return self.Ad.copy(), self.Ad @ self.B2 + self.Bd
        # the cascade of filter_upd. The input of section i is
        # v_i = c_i . s + d_i u: c_0 = 0 and d_0 = 1, and the input of
        # section i + 1 is b0 v_i + s0 of section i (before the gain)
        phi = np.zeros((n, n))
        gamma = np.zeros(n)
        c = np.zeros(n)
        d = 1.0
        for i in range(self.b.shape[0]):
            b0, b1, b2 = self.b[i]
            a1, a2 = self.a[i, 1], self.a[i, 2]
            r0, r1 = 2 * i, 2 * i + 1
            # w = b0 v + s0;  s0' = s1 + b1 v - a1 w;  s1' = b2 v - a2 w
            phi[r0, :] = (b1 - a1 * b0) * c
            phi[r0, r0] += -a1
            phi[r0, r1] += 1.0
            gamma[r0] = (b1 - a1 * b0) * d
            phi[r1, :] = (b2 - a2 * b0) * c
            phi[r1, r0] += -a2
            gamma[r1] = (b2 - a2 * b0) * d
            c = b0 * c
            c[r0] += 1.0
            d = b0 * d
        return phi, gamma

    def steady_state(self, x0):
        """The state for an input that has been *x0* since the infinite
        past (Specs 20.3): s = (I - Phi)^-1 Gamma x0."""
        phi, gamma = self.discrete_model()
        n = phi.shape[0]
        if x0 == 0.0 or n == 0:
            return np.zeros(n)
        # a pole at DC is an eigenvalue of Phi at 1. The condition number
        # of I - Phi was the first test and was REJECTED (2026-12-05): the
        # controllable canonical form is scaled by powers of the pole
        # frequencies, and its condition number is huge without a pole at DC
        if np.min(np.abs(1.0 - np.linalg.eigvals(phi))) < 1e-12:
            raise ValueError("%s: the filter has a pole at DC and no steady "
                             "state for the constant input x0 = %g"
                             % (self.name, x0))
        return np.linalg.solve(np.eye(n) - phi, gamma * x0)

    def start(self):
        """The steady state for x0 at the start of a run (Specs 20.6),
        written into the state vector the program holds."""
        if self.x0 == 0.0:
            return
        self.state[:] = self.steady_state(self.x0)
        if not self.stationary:
            self.u_prev[0] = self.x0          # the input of the firing before

    def load(self, realisation):
        """Load the coefficients of *realisation* into the arrays the
        program holds."""
        if realisation.dataType == "fir":
            taps = realisation.sections[0]["taps"]
            if len(taps) != self.taps.size:
                raise ValueError("%s: %d taps, expected %d"
                                 % (self.name, len(taps), self.taps.size))
            self.taps[:] = taps
        else:
            secs = realisation.sections
            if len(secs) != self.b.shape[0]:
                raise ValueError(
                    "%s: the realisation has %d sections, the block %d: "
                    "the structure of the filter is fixed at the start of "
                    "the run" % (self.name, len(secs), self.b.shape[0]))
            self.gain[0] = realisation.gain
            self.b[:] = 0.0
            self.a[:] = 0.0
            for i, sec in enumerate(secs):
                self.b[i, :len(sec["b"])] = sec["b"]
                self.a[i, :len(sec["a"])] = sec["a"]
        self.realisation = realisation

    def implementation(self, Ts=None, values=None):
        """The difference equations the run executes for this design, and
        the table of their coefficients, as plain text.

        The text is what a block of this design computes: a stationary IIR
        filter as a cascade of second-order sections in transposed direct
        form 2, a FIR filter as a sum over its taps, and a non-stationary
        filter as the exact step of its state-space form over the clock
        period.

        :param Ts: the clock period of a non-stationary filter. A
                   stationary filter has its own, ``Ts`` or the value of its
                   Ts parameter.
        :param values: ``{name: value}`` for every parameter pin of the
                       block, ``filter_pins()``, the Ts parameter included.
        :return: the text
        :rtype: str
        :raises ValueError: a parameter has no value, or there is no
                            sample period
        """
        given = dict(values or {})
        missing = [n for n in filter_pins(self.design) if n not in given]
        if missing:
            raise ValueError("%s: give a value for %s" % (
                self.design.name or "the filter", ", ".join(missing)))
        params = {n: float(given[n]) for n in self.design.params}
        if self.design.ts_param:
            period = float(given[self.design.ts_param])
        elif self.design.stationary or self.design.dataType == "fir":
            period = self.design.Ts
        else:
            period = Ts
        if period is None or not float(period) > 0.0:
            raise ValueError("%s: a positive sample period is needed" % (
                self.design.name or "the filter"))
        period = float(period)
        head = ["Filter %s, %s, sample period Ts = %.10g s" % (
            self.design.name or "", "FIR" if self.design.dataType == "fir" else "IIR", period)]
        if params:
            head.append("Parameters: " + ", ".join(
                "%s = %.10g" % kv for kv in params.items()))
        if self.design.dataType == "fir":
            return "\n".join(head + self._fir_text(period, params))
        if self.design.stationary:
            return "\n".join(head + self._section_text(period, params))
        return "\n".join(head + self._state_space_text(period, params))

    def _section_text(self, Ts, params):
        real = realise(self.design, Ts, params)
        lines = [
            "",
            "Cascade of %d section%s in transposed direct form 2, then the gain g."
            % (len(real.sections), "" if len(real.sections) == 1 else "s"),
            "The input of section 1 is v_0[k] = x[k]. For section i = 1 ... %d:"
            % len(real.sections),
            "",
            "    v_i[k]    = b_i0 v_(i-1)[k] + s_i1[k]",
            "    s_i1[k+1] = s_i2[k] + b_i1 v_(i-1)[k] - a_i1 v_i[k]",
            "    s_i2[k+1] = b_i2 v_(i-1)[k] - a_i2 v_i[k]",
            "",
            "The output is y[k] = g v_%d[k]." % len(real.sections),
            "A first-order section has b_i2 = 0 and a_i2 = 0.",
            "",
            "    H(z) = g prod_i (b_i0 + b_i1 z^-1 + b_i2 z^-2)"
            " / (1 + a_i1 z^-1 + a_i2 z^-2)",
            "",
            "Coefficients (g = %.10g):" % real.gain,
            "",
            "%-4s %-7s %-16s %-16s %-16s %-16s %-16s"
            % ("i", "kind", "b_i0", "b_i1", "b_i2", "a_i1", "a_i2"),
        ]
        for i, sec in enumerate(real.sections, 1):
            b = list(sec["b"]) + [0.0] * (3 - len(sec["b"]))
            a = list(sec["a"]) + [0.0] * (3 - len(sec["a"]))
            lines.append("%-4d %-7s %-16.10g %-16.10g %-16.10g %-16.10g %-16.10g"
                         % (i, sec["kind"], b[0], b[1], b[2], a[1], a[2]))
        return lines

    def _fir_text(self, Ts, params):
        taps = realise(self.design, Ts, params).sections[0]["taps"]
        lines = ["",
                 "A shift register of the last %d inputs." % (len(taps) - 1),
                 "",
                 "    y[k] = sum_(j=0 ... %d) h_j x[k-j]" % (len(taps) - 1),
                 "",
                 "Taps:",
                 "",
                 "%-6s %-16s" % ("j", "h_j")]
        for j, tap in enumerate(taps):
            lines.append("%-6d %-16.10g" % (j, tap))
        return lines

    def _state_space_text(self, Ts, params):
        flt = Filter(self.design)
        flt.Ts = Ts
        flt.load_ss(*self.design.coefficients(params))
        n = flt.order
        lines = [
            "",
            "Non-stationary: the analog transfer in state-space form",
            "(controllable canonical form), stepped exactly over the clock",
            "period. Ad, Bd and B2 follow the actual tick of the clock.",
            "The table is for the period Ts above.",
            "",
            "    y[k]   = D u[k] + C (s[k] + B2 u[k])",
            "    s[k+1] = Ad (s[k] + B2 u[k]) + Bd u[k]",
            "",
            "    Ad = exp(A Ts), Bd = the weight of an input that is constant over the tick",
            "    (B2 is zero for the method zoh)",
            "",
            "Continuous model:",
            "A = " + _matrix_text(flt.A),
            "B = " + _matrix_text(flt.B),
            "C = " + _matrix_text(flt.C),
            "D = %.10g" % flt.D[0],
            "",
            "Discrete step, %d state%s:" % (n, "" if n == 1 else "s"),
            "Ad = " + _matrix_text(flt.Ad),
            "Bd = " + _matrix_text(flt.Bd),
            "B2 = " + _matrix_text(flt.B2n),
        ]
        return lines


class FilterUpdate(Clocked):
    """The update half of a ``Filter`` with parameters (Specs 10.3.4,
    10.3.6): fires with the update clock, a pacing domain, between the
    blocks of the run. Its inputs are the parameters of the design, in
    alphabetical order. At each firing it realises the design for the
    present input values and the sample period of the filter's signal
    clock, tracking the poles and zeros into the sections of the
    previous realisation, and loads the coefficients into the filter.
    Its state is that structure, so a continuation keeps the tracking.
    No outputs: the coefficients are parameters of the filter, not
    signals. Made by ``Filter``, never directly.
    """
    outputs = ()
    kernels = None
    pacing = True                       # the System requires a pacing domain
    from_design = True

    def __init__(self, flt):
        self.inputs = tuple(filter_pins(flt.design))
        super().__init__(order=0)
        self.filter = flt
        self._structure = None
        self._next = None

    def output(self):
        flt = self.filter
        if flt.Ts is None:
            raise ValueError("%s: add the filter %s to its clock domain "
                             "before the run" % (self.name, flt.name))
        values = {n: float(getattr(self, n)) for n in flt.design.params}
        if not flt.stationary:
            flt.load_ss(*flt.design.coefficients(values))
            return
        ts_name = flt.design.ts_param
        if ts_name:
            Ts = float(getattr(self, ts_name))        # the sample period from its pin
            if Ts <= 0.0:
                raise ValueError("%s: the sample period on pin %s is %g, not "
                                 "positive" % (flt.name, ts_name, Ts))
        else:
            Ts = flt.design_period()
        self._next = realise(flt.design, Ts, values, previous=self._structure)
        flt.load(self._next)

    def update(self):
        if self._next is not None:
            self._structure = self._next.structure

    def read_state(self):
        """The structure as a complex array, one row per section:
        two poles and two zeros, NaN for an absent one."""
        if not self._structure:
            return np.zeros((0, 4), dtype=complex)
        out = np.full((len(self._structure), 4), np.nan, dtype=complex)
        for i, sec in enumerate(self._structure):
            for j, r in enumerate(sec["poles"][:2]):
                out[i, j] = r
            for j, r in enumerate(sec["zeros"][:2]):
                out[i, 2 + j] = r
        return out

    def load_state(self, vector):
        arr = np.asarray(vector, dtype=complex).reshape(-1, 4)
        if arr.shape[0] == 0:
            self._structure = None
            return
        self._structure = [
            {"poles": [complex(r) for r in row[:2] if not np.isnan(r.real)],
             "zeros": [complex(r) for r in row[2:] if not np.isnan(r.real)]}
            for row in arr]


