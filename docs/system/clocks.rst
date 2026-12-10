=========================
Clocks and timing error
=========================

.. image:: ../API/img/colorCode.svg

A system runs on a clock tree. This page describes that tree, the timing
error of a clock, and how the quality of a clock is measured from a run.

The nominal grid
================

The reference clock ``CLK`` has one input for its frequency, ``f``. The
signal on it is the frequency in Hz, read every tick. The pin must be
driven. A fixed frequency is a constant block ``CONST`` (prefix ``K``)
with the frequency as its value.

The clock carries no parameter. One place gives the frequency, and that
place is a block in the diagram.

The sheet shows the clock labels before a run when a constant drives
``f``. With any other driver the frequency is known only once the run
starts, and the labels then show the values of the most recent run.

Every clock node ``CLKNODE`` multiplies its parent by ``m`` and divides it
by ``d``, and has a ``phase`` in master ticks. A block is clocked by the
node its clock pin is wired to, and that node is its clock domain.

The master tick is the smallest step the tree needs. Every sample of a run
sits at an integer master tick. The grid is therefore exactly periodic,
which is what makes a spectrum of a stored signal possible.

The grid stays nominal. A timing error does not move it.

The timing error of a clock
===========================

Every clock symbol has an input ``te``, on its left side under the clock
input. The signal on it is the timing error of that clock's domain, in
seconds. A positive value is a LATE edge. Leave the pin open and the
domain has no error: a run is then exactly what it was before the pin
existed.

The error is noise on the edges. It changes neither the schedule nor the
duration of a tick. Drift is not an error but a change of the period: it
belongs on the frequency input ``f`` of the reference clock, which sets
the period every tick.

The pin needs a domain. Wire it to a clock that no block is clocked by and
the netlist says so.

The model holds while every error stays inside half a period of its own
domain: ``|e| < T/2``. Within that bound every nominal period holds one
edge. Outside it a read reaches past the neighbouring sample, and the
number it gives means nothing.

The run counts what it cannot cover. A run report names every domain whose
error left the bound, with the number of ticks and the largest value
reached::

    WARNING: the timing error of clock domain ref left its bound |e| < T/2
    on 72 ticks, up to |e| = 1.72 T

The error itself is used as the signal gives it. It is never clipped: a
clipped error is not the error the diagram specifies, and its RMS is
lower than the value asked for. A count in the report is the sign to make
the source smaller, or the clock faster.

Making a jitter profile
=======================

White jitter is one noise source. Set its ``sigma`` in seconds, the RMS of
one sample:

.. code-block:: text

    SIGNAL (noise, sigma = 2p)  -->  te of CN1

Shaped jitter is that source followed by a filter. The shape is then drawn
in the diagram, where it can be read, and not hidden inside the clock. A
source and a filter in the same domain as the reader are allowed: the
error source fires before the blocks that read with it.

One source per domain. Two domains with the same profile need two sources,
with two seeds, because two clocks do not share their noise.

What a block does with it
=========================

A clocked block reads its inputs at its own instant, the nominal tick plus
the error of its own domain. Two kinds of block do so exactly.

- An analytic source evaluates its waveform at that instant. A sine source
  on a jittering clock gives ``sin(w (t + e))``, not an approximation.
- A block whose input carries a SLOPE reads the value plus the slope times
  the error. The signal then carries two numbers, the value and its rate.

A signal carries a slope only where a reader needs one. The producers that
have a slope are the analog-model filter, whose model is a differential
equation, and the NCO's phase output. A gain and a sum pass a slope on. A
block that computes a number per tick drives a signal without one.

The slope is resolved before the run, backwards from the readers. With no
``te`` wired anywhere, no signal carries a slope.

The net dialog of a wire shows what was resolved for it: the data type,
the update rate, whether it carries a slope, and its range. Those four are
derived and cannot be edited. The name and the label of a net are yours.

The quality of a clock
======================

The time interval error, the TIE, is each edge minus its nominal instant.
At system level the phase of an oscillator is in the diagram, so the TIE
is that phase error scaled by the carrier:

.. math::

    \mathrm{TIE} = -\frac{\varphi_{\mathrm{err}}}{2 \pi f}

It is one expression on a stored phase, so it is a TRACE, not a pass or a
fail. Store the phase error of the loop as a signal, here ``phi_err``, and
derive it:

.. code-block:: python

    D1  = sl.makeDataset({"CLK": R1.dataset("ref")})
    TR1 = sl.make_traces(D1, [{"y": "-CLK.phi_err/(2*pi*10k)", "label": "TIE"}])

The RMS jitter is a number that a specification can be held against, so it
is a GOAL FUNCTION on that trace:

.. code-block:: python

    J1 = sl.measure(D1, "RMS(-CLK.phi_err/(2*pi*1e4))", units="s")

Over a stepped run a goal function gives one value per run and one trace of
the runs.

The phase-noise spectrum is the spectrum of that trace.
``sl.makeSpectrum()`` turns the signals of a time-domain dataset into
spectra, so every trace expression then applies to them unchanged:

.. code-block:: python

    SP1 = sl.makeSpectrum(R1.dataset("ref"), ["phi_err"], window="hanning",
                          density=True)
    D2  = sl.makeDataset({"CLK": SP1})
    TR2 = sl.make_traces(D2, [{"y": "dB_10(CLK.phi_err)"}])
    J2  = sl.measure(D2, "RMS_NOISE(CLK.phi_err)/(2*pi*1e4)", units="s")

With ``density=True`` the result is a squared density per Hz, the
convention of every noise spectrum in SLiCAP, so ``RMS_NOISE()`` integrates
it back to the RMS. The RMS jitter of the spectrum and the RMS jitter of
the trace are then the same number.

With ``density="amplitude"`` the result is the square root of that density,
in the unit of the signal per square root of Hz. ``dB_20()`` applies to it.
``RMS_NOISE()`` does not, because it integrates a squared density.

With ``density=False`` the result is the single-sided amplitude spectrum,
complex, as NGspice's ``fft`` gives it. ``mag()``, ``phase()`` and
``dB_20()`` apply to it.

The floor of a single run scatters by about 100% per bin.
``sl.runSpectrum()`` runs the system several times and gives the mean of
the squared densities of the runs. The scatter drops by one over the square
root of the number of runs, and the bin width stays as it is.

``window`` and its ``order`` are the names of the NGspice instruction, and
"hanning" is the default in both. ``start`` and ``stop`` leave the settling
out. There is no number of points to give: it follows from the record.
There is no interpolation order either, because a system run is already
equally spaced. A record that is not equally spaced is refused rather than
interpolated.

The value of a carrier
----------------------

A window spreads a carrier over several bins. The height of the peak
therefore depends on the window and on the place of the carrier between two
bins. The integral of the squared density over a band around the carrier
does not. It is the mean square value of the carrier. This holds for
``sl.makeSpectrum()`` and for ``sl.runSpectrum()``.

The band is selected in the expression. The comparison
``abs(frequency - f_c) < df`` is one inside the band and zero outside it.
Here ``f_c`` is the frequency of the carrier and ``df`` is half the width of
the band. For a carrier at 10 kHz and a band of 100 Hz on each side::

    S    = sl.makeDataset({"CLK": SP1})
    P_c  = sl.measure(S, "INT(CLK.out*(abs(frequency - 1e4) < 100))", units="V^2")
    V_c  = sl.measure(S, "RMS_NOISE(CLK.out*(abs(frequency - 1e4) < 100))", units="V")

``P_c`` is the mean square value and ``V_c`` is the rms value. The amplitude
of a sinusoidal carrier is the rms value times the square root of two. An
amplitude density is squared first: ``INT(CLK.out**2*(abs(frequency - 1e4) <
100))``. Write the numbers in an expression as Python numbers, such as
``1e4``. The notation ``10k`` is not read there.

Take at least ten bins on each side of the carrier. The width of a bin is
one over the transformed time. Do not use the rectangular window for this.
Its leakage is wide, and a carrier between two bins then reads too low. The
noise inside the band is part of the result.

What this model does not show
=============================

The clock model is noise on the edges of a nominal grid. It does not model
a clock whose edges move the grid, the duty cycle of a clock, or the
propagation delay of a clock distribution network. For the frequency
itself, wire the input ``f`` of the reference clock.
