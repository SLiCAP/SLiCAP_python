=============
Parallel runs
=============

.. image:: ../API/img/colorCode.svg

SLiCAP can execute several system runs at the same time, each in a process of
its own. A project script does not change for this.

The setting
===========

The number of runs that may be made at the same time is set in the file
``SLiCAP.ini`` of the project:

.. code-block:: ini

   [parallel]
   runslots = 1

With 1 parallel processing is off. This is the default. The runs are then made
one after the other, each at its own ``runSystem()`` line. A script can also
set the number itself, with ``sl.ini.run_slots = 8``.

More run slots are not always faster. The processor cores share their power and
their memory, and some processors have fast and slow cores. Measure a project
with a few values. Every process takes about 0.5 GB of memory, besides the
signals of its run.

What happens
============

#. ``sl.runSystem()`` builds the system, gives each run to a worker process and
   returns at once.
#. The script waits at its first use of a result, for example at
   ``R1.dataset("CK1")``.
#. The report of a run is printed when the script has received its result.
   Its times are computing times. Runs of different lines overlap, so their
   times add up to more than the time you wait.
#. The files in the ``results`` folder are written in the order of the
   ``runSystem()`` lines. They are the same as after serial runs.
#. A script that ends waits for all its runs.

The results are identical to those of serial runs.

A stepped run gives each step value to a worker. Of the waiting runs the
longest one starts first. A run that does not fit in memory next to the running
ones waits.

A run with ``resume=True`` is made in the script's own process. It first waits
for the runs before it.

Averages of a noise run
=======================

With ``runslots`` larger than 1, ``sl.runSpectrum()`` gives its averages to the
workers. The averages are independent runs, so they can run at the same time.
The call returns when all averages have finished.

1. The system is built once for every step value. Every average is a copy of it.
2. The first average is made in the script's own process. It measures the time
   of a run.
3. The other averages go to the workers if the estimated time with workers is
   shorter than the time of making them in the script's own process. The
   estimate counts the start of a worker: the import of SLiCAP and the
   compiling of the run. Short runs therefore stay in the script's process.
4. A worker makes the spectrum of its average. Only the spectrum travels back.
5. The spectra are added in the order of the serial run. The result is
   identical to that of a serial run.

6. The compiled program is kept in the folder ``SLiCAP/cache`` in your home
   folder. A worker, and a later run of the same system, loads it and does not
   compile. The 20 newest programs are kept.

The script does not change. The message *runs given to workers* in the output
shows that workers were used.

Errors and stopping
===================

An error in the building of a system is raised at the ``runSystem()`` line. An
error during a simulation is raised at the first line that uses the result. The
message names the ``runSystem()`` line. A run that fails makes the script fail,
also when no line uses its result.

A stop request, the file ``results/<stem>.stop``, stops all runs that have not
finished.

Rules for a script
==================

#. Read the results of a run through the result object, not from the files in
   the ``results`` folder. The files may not have been written yet.
#. Do not change a variable that a run script reads from your script after
   ``runSystem()``. The run uses the system as it was built.

A report after the project
==========================

A command that reads the output of a project, such as ``pdflatex``, can be put
in a parent script. ``sl.runProject()`` runs a project script in a process of
its own. It returns when the script and all its runs have finished. It raises
an error when one of them failed.

.. code-block:: python

   import subprocess
   import SLiCAP as sl

   sl.runProject("project.py")
   subprocess.run(["pdflatex", "report"], cwd="tex", check=True)

Filter designs
==============

A design script in ``lib/`` is executed once for all runs of a script. It is
executed again when it has changed, or when a file in the ``sch``, ``lib``,
``csv`` or ``cir`` folder or a Python file of the project has changed. While it
runs for a system analysis it writes no HTML pages.
