==========================
A phase-locked loop
==========================

.. image:: ../API/img/colorCode.svg

A phase-locked loop at system level is four blocks: an oscillator, a phase
detector, a loop filter and a gain. This page describes those blocks, how
the loop closes, and what the model shows and does not show.

The blocks
==========

**NCO** is the oscillator. The frequency is ``f_c + kF x``, with the
deviation ``kF x`` limited to ``[df_min, df_max]``. Its output ``phi`` is
the phase in rad, wrapped to [-pi, pi), and ``fdev`` is the limited
deviation in Hz. Both come from the state: the set point read at a tick
changes the phase of the next tick, so there is no feedthrough from ``x``
and a loop closes through it.

Its second input ``ph`` is a phase in rad, added AFTER the integrator. It
does not accumulate. Use it for the phase noise of the oscillator, from a
noise source or from filtered noise, and for phase modulation. The pin is
optional: left open in a diagram it is zero, and the block runs as it does
without the pin. It is a feedthrough: it reaches the output of its own tick, so a
loop cannot close through ``ph``.

Its parameter ``x0`` is the set point before the start of the run. The first
deviation is then ``kF x0``, limited to ``[df_min, df_max]``, and the phase
starts at 0. The default 0 starts the NCO at its centre frequency, so the
first sample of ``fdev`` is 0 whatever the set point at that tick.

**PhaseDetector** compares two phases. Its output is ``gain`` times the
difference in cycles, clipped to the linear range ``cycles``. It saturates
with a SIGN: at the positive limit when the signal on ``p`` has the shorter
period, at the negative limit when the one on ``m`` has. That is what makes
it a phase-frequency detector, and it is why a loop with it acquires lock
from any offset.

**Filter** is the loop filter. It runs a design made with
``sl.createIIR()`` in ``lib/``, so the loop filter of the diagram is the
filter that was designed. See :doc:`filters`.

**Gain**, **Add2** and **Mul2** are the arithmetic around them.

Where the detector belongs
==========================

Add the phase detector to the REFERENCE domain, not to the master clock.

The real detector sees the reference once per edge. Reference noise above
half the reference frequency therefore folds down into the loop. A block
that read the phase difference every master tick would not fold it, and a
noise study would then be wrong.

Closing the loop
================

The loop runs from ``phi`` of the NCO into the detector, through the loop
filter and the gain, and back into ``x`` of the NCO. Every edge of that
cycle is a tick apart except the algebraic ones, and the NCO's ``x`` has no
feedthrough, so the cycle is not algebraic and the schedule accepts it.

A loop through ``ph`` is refused, and that is correct: the phase input
reaches the output of its own tick, so a cycle through it has no delay.

What the detector counts
========================

The detector unwraps the difference of the two phases and keeps the wrap
count as its state. Three consequences are worth knowing.

The count starts at zero. The difference WITHIN one cycle is measured from
the first tick, and whole cycles are counted from there. A real detector
cannot know how many cycles its inputs started apart either.

The count is CLAMPED one cycle beyond the linear range, so nothing in the
model grows without bound. An excursion deeper than that forgets the cycles
beyond it. The output then stays at its limit until the stored count has
unwound, so it leaves saturation that many cycles early, and at equal
phases it reads the forgotten cycles as an offset. In a closed loop that is
a lock a whole number of cycles away, which is the same phase.

The input phases must not change by more than half a cycle per tick. That
is the Nyquist limit of a phase signal: beyond it the direction of a wrap
is not recoverable.

A frequency divider is not a block
==================================

There is no block that divides a phase. The phase of a clock divided by N
is not ``phi`` divided by N, because ``phi`` is wrapped: scaling it would
scale the wrap as well. The frequency plan of the loop is therefore part of
the clock tree and of the NCO's centre frequency, not of a divider block.

Phase noise into the loop
=========================

Two inputs carry noise into a PLL model.

- ``ph`` of the NCO is the phase noise of the oscillator. Wire a noise
  source, or a noise source through a filter for a shaped spectrum.
- ``te`` of the reference clock is the jitter of the reference. See
  :doc:`clocks`.

Both are signals of the diagram, so their spectra are drawn where they can
be read.

Measuring the result
====================

Store the phase error of the loop, or the phase of the oscillator, and
derive the TIE, the RMS jitter and the phase-noise spectrum from it. The
expressions are on the :doc:`clocks` page.

What this model shows
=====================

Loop dynamics, settling, the direction of acquisition, and the transfer of
reference and oscillator phase noise, which is the clean-up a PLL is built
for.

What it does not show
=====================

The ripple at the reference rate and the reference spurs that come from it.
The discrete cycle slip. The dead zone of the detector. Any asymmetry
between the two directions.

Those belong to the implementation level, where a detector works on edge
times. That level is not built. Do not look for these effects in a
system-level result.
