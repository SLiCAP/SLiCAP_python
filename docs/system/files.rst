=====================
Files of a system run
=====================

.. image:: ../API/img/colorCode.svg

A system diagram ``sch/<stem>.system_sch`` is simulated by Python files that
SLiCAP writes into the project. This page lists them: where each file is,
what writes it and when it is written again.

The run script
==============

``<project root>/<stem>.py``

The run script describes the system of the diagram: its functions, their
connections, its clocks and its parameters. Two things write it:

- ``sl.makeCircuit("sch/<stem>.system_sch")`` in an instruction file;
- :menuselection:`File --> Export run script…` on the system sheet.

Each of them writes the file again. Do not edit it by hand: the next
``makeCircuit()`` replaces it. For the same reason an instruction file in the
project root cannot have this name. The instruction editor refuses to save
it under that name.

``sl.runSystem("<stem>", ...)`` imports the run script. Python then keeps its
compiled form (bytecode) in ``<project root>/__pycache__/<stem>.cpython-3XX.pyc``,
as for any imported module. Python renews it when the run script changes.

Filter designs
==============

``lib/<name>.py`` and its symbol ``lib/<name>.system_sym``

The filter design dialog writes a filter design as a Python file in ``lib/``.
A run executes the design files of the diagram. It does not import them, so
Python keeps no compiled form of them.

The tick program
================

``results/<stem>.tick.py``

At every run SLiCAP generates the program that computes one tick of the
system. It writes the source of that program to this file, for reading. The
run itself does not read the file: it compiles the program from memory. Every
run writes the file again.

The machine code
================

When numba is installed and every function of the system has kernels, the run
compiles the tick program to machine code (``runSystem(..., jit="auto")``,
the default). That machine code exists only in memory. It is not stored on
disk, so every run compiles it again, and the compile time is part of every
run. With ``jit=False`` the tick program runs as plain Python.

The results
===========

The results folder is ``results/`` of the project (``ini.results_path``). A run
writes:

- ``<stem>.signals.npz``: the stored signals of the run. Every run overwrites
  it.
- ``<stem>.state.npz``: the state at the end of the run. ``runSystem(...,
  resume=True)`` continues from it.
- ``<signal>.chunkNNN.npz``: the parts of a stored signal longer than 10
  million samples. The run keeps the last part in memory and writes the
  earlier parts to these files.
- ``time.chunkNNN.npz``: the same for the physical time of the samples. The
  run records the time only at the master ticks where a stored signal has a
  sample.

The run length
==============

``t_end`` and ``ticks`` of ``runSystem`` take a number, or a text: a number
in SLiCAP notation or an expression in the parameters of the run. The
parameters are those of the sheet's parameter table with ``params=`` of the
run on top. A stepped run evaluates the text once per step value::

    R1 = sl.runSystem("sweep", t_end="T_run", store=["out"])

The run dialog accepts the same text in its run-length field.

Stepping several parameters
===========================

``step=`` of ``runSystem`` takes the step dictionary of the NGspice
instructions. The methods ``lin``, ``log`` and ``list`` step one parameter.
The method ``array`` steps several parameters at once. It takes one list of
values per run, in the order of ``params``::

    R1 = sl.runSystem("sweep", t_end="T_run", store=["out"],
                      step={"method": "array", "params": ["r", "D_s"],
                            "values": [[1, 1], [2, 1], [1, -1], [2, -1]]})

This run has four runs. The label of a trace of one run carries the run
number, because there is no single step value to show. The dataset of the
run holds the values of every stepped parameter per run, so an expression
can use them. A goal function that reduces each run to one value then
needs an x expression, such as ``"x": "D_s*r"``. All runs together give
one trace.

Averages of a noise run
=======================

``sl.runSpectrum()`` runs a system several times and gives the mean
spectral density of the runs::

    SP1 = sl.runSpectrum("pll", ["out"], t_end="T_run", averages=16,
                         start="1m")
    TR1 = SP1.record.traces

The sequence of every noise source is another one in each run. The runs are
the sample functions of which a spectral density is the mean. Each run is
transformed as ``sl.makeSpectrum()`` does it, and its squared density is
added to a running sum. The result is a frequency-domain dataset, as
``sl.makeSpectrum()`` gives it. Its bin width is one over the length of one
run. The scatter of the floor drops by one over the square root of the
number of averages.

Only the first run is kept. ``SP1.record`` is its result, as
``sl.runSystem()`` returns it, and ``results/<stem>.signals.npz`` holds its
signals. Use it to check that the settling lies before ``start``. The first
run has the noise sequences of a single run.

``store=`` names signals to keep in that record without transforming them.
``density="amplitude"`` gives the amplitude density. An amplitude spectrum,
which is complex, has no average over runs. The transformed signals lie in
one clock domain.

``step=`` gives one averaged spectrum per step value, with the same noise
sequences at every value. The record holds the first run of every value.

The instruction takes as long as all its runs together. Its memory does not
grow with the number of averages. A run whose records would need more than
half of the available memory is refused before it starts. Then take a
shorter run, fewer stored signals or fewer step values. Closing the plot
windows that show data of previous runs frees memory too.

In the GUI the instruction is :menuselection:`Instruction --> Create / edit
averaged spectrum`.

The parameters in the traces
============================

The dataset of a run, ``R1.dataset()``, carries the parameter values of the
run, so the expressions of ``sl.make_traces`` can use them::

    T1 = sl.make_traces(R1.dataset("CN1"), [{"y": "out", "x": "f_dev - f_p"}])

A parameter with the same value in every run of a stepped run is one value.
A parameter whose value differs between the runs, the stepped one and every
parameter computed from it, has one value per run. A signal of the same name
wins over a parameter.

``sl.makeDataset(..., params=...)`` makes its parameter definitions usable
in the same way, and a filter made by ``sl.makeFilter()`` gives its
parameter values and its ``Ts`` as ``NAME.key``, for example ``FLT1.f_c``.

A stepped run (``runSystem(..., step=...)``) writes the state of each run
under the stem ``<stem>_s0``, ``<stem>_s1``, and so on. The signals of all
its runs are in the one file ``<stem>.signals.npz``.

While a run is going, the file ``<stem>.stop`` in the results folder asks it
to stop. The run checks for this file, removes it and ends after the current
block of ticks. Its state and signals are written as at a normal end.
