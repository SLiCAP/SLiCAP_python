#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deferred system runs (PARALLEL.md section 7).

With more than one run slot (``runslots`` in ``SLiCAP.ini``), ``runSystem()``
does not simulate itself. It builds the system, gives it to a worker and
returns a pending result. The script waits at its first use of that result.

The calls are finished in the order in which they were made, so the results
folder holds the same files as after serial execution. A run writes in a
folder of its own; the files are moved to the results folder when its call is
finished.

A script that ends waits for its runs. A failed run makes the script fail,
also when no line reads its result.

With one run slot nothing of this module is used.
"""
import atexit
import os
import pickle
import shutil
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path

import SLiCAP.SLiCAPconfigure as ini
from SLiCAP import SLiCAPsystem as system_module
from SLiCAP.system import engine
from SLiCAP.system.pool import Job, Pool
from SLiCAP.system.worker import run_task

_pool = None
_pending = []             # the calls that are not finished, oldest first
_failed = []              # the failed calls whose error no line has seen
_script_failed = False    # an exception of the script itself
_hooked = False
_watcher = None


def run_slots():
    """The number of run slots, at least 1."""
    try:
        return max(1, int(ini.run_slots))
    except (TypeError, ValueError):
        return 1


class _Run:
    """One run of a call: the system (not run here), its job and the folder
    it writes in."""

    def __init__(self, system, job, folder, payload):
        self.system = system
        self.job = job
        self.folder = folder
        self.payload = payload


class _Call:
    """One ``runSystem()`` call that is not finished."""

    def __init__(self, script, results, stem, step_info, where):
        self.script = script
        self.results = results
        self.stem = stem
        self.step_info = step_info
        self.where = where            # "file, line n" of the runSystem() call
        self.started = time.time()
        self.runs = []
        self.asked = None
        self.error = None
        self.done = False
        self.value = PendingSystemResult(self)

    def run_stem(self, i):
        return self.stem if self.step_info is None else "%s_s%d" % (self.stem, i)

    # ---- finishing ------------------------------------------------------

    def finish(self):
        """Wait for the runs of this call and write its files. An error is
        kept in the call; it is raised where the result is used."""
        results = []
        error = None
        for run in self.runs:
            run.job.done.wait()
            status, value = run.job.status, run.job.value
            if status == "load_failed":
                print("runSystem %s: a worker could not load the system (%s); "
                      "the run is made here" % (Path(self.script).name, value))
                try:
                    blob, ticks, options, task = pickle.loads(run.payload)
                    system = pickle.loads(blob)
                    os.makedirs(run.folder, exist_ok=True)
                    status, value = "ok", run_task(system, ticks, options, task)
                except Exception as exc:
                    status, value = "error", exc
            if status == "error" and error is None:
                error = value
                note = "from runSystem() at %s" % self.where
                if run.job.text:
                    note += "\nin the worker:\n" + run.job.text
                error.add_note(note)
            results.append(value if status == "ok" else None)
        for run, result in zip(self.runs, results):
            self._move_files(run, result)
        self.done = True
        if error is None:
            try:
                self._assemble(results)
            except Exception as exc:
                exc.add_note("from runSystem() at %s" % self.where)
                error = exc
        if error is not None:
            self.error = error
            _failed.append(self)
            self.value.__class__ = _FailedSystemResult

    def _move_files(self, run, result):
        if not os.path.isdir(run.folder):
            return
        for name in os.listdir(run.folder):
            if name.endswith(".stop"):
                continue
            os.replace(os.path.join(run.folder, name),
                       os.path.join(self.results, name))
        if result is not None and result.state_file:
            result.state_file = os.path.join(
                self.results, os.path.basename(result.state_file))
        shutil.rmtree(run.folder, ignore_errors=True)

    def _assemble(self, results):
        for result in results:
            result.traces = {self.asked.get(k, k): v
                             for k, v in result.traces.items()}
        for result in results[1:]:
            system_module._share_ticks(results[0], result)
        kept = [(run.system, result) for run, result in zip(self.runs, results)]
        # the wall clock, from the call to the end of its last run
        runtime = max(run.job.finished for run in self.runs) - self.started
        out = system_module._collect(self.script, kept, [], self.asked,
                                     self.step_info, runtime, 1,
                                     self.results, self.stem)
        value = self.value
        value.__dict__.update(out.__dict__)
        del value.__dict__["_call"]
        value.__class__ = system_module.SystemResult
        print(value.report())


def _finish_up_to(call):
    """Finish the calls in the order they were made, up to *call*."""
    while not call.done:
        oldest = _pending[0]
        oldest.finish()
        _pending.pop(0)


def finish_all():
    """Wait for every pending run. Errors are not raised here: an error is
    raised where its result is used, and at the latest when the script
    ends."""
    while _pending:
        _finish_up_to(_pending[-1])


class PendingSystemResult(system_module.SystemResult):
    """The result of a run that has not finished. The first use of one of its
    attributes waits for it; the object is a ``SystemResult`` from then on."""

    def __init__(self, call):
        self._call = call

    def __getattr__(self, name):
        # only called for an attribute that is not there
        if name.startswith("__") or name == "_call":
            raise AttributeError(name)
        call = self._call
        _finish_up_to(call)
        if call.error is not None:
            _raise(call)
        return getattr(self, name)


class _FailedSystemResult:
    """The result of a failed run: every use raises its error. It is not a
    ``SystemResult``, so that the design data of a script skip it."""

    def __getattr__(self, name):
        if name.startswith("__") or name == "_call":
            raise AttributeError(name)
        _raise(self._call)


def _raise(call):
    if call in _failed:
        _failed.remove(call)          # the script has seen this error
    raise call.error


# ---- submitting -------------------------------------------------------------

def submit(script, build, ticks, t_end, store, jit, results, stem, signals,
           params, step, where):
    """``runSystem()`` with more than one run slot: build every run, give it
    to the workers and return the pending result. Errors of the building are
    raised here, as in a serial run."""
    start_time = time.time()
    stem = stem or Path(script).stem
    results = results if results is not None else ini.results_path
    results = os.path.abspath(results)
    os.makedirs(results, exist_ok=True)
    values, step_info = system_module._step_runs(params, step, False)
    call = _Call(str(script), results, stem, step_info, where)
    call.started = start_time
    pool = _get_pool()
    memory = []
    prepared = []
    for i, run_params in enumerate(values):
        system, asked, n_ticks, by_time = system_module._prepare_run(
            build, run_params, ticks, t_end, store, signals,
            check=len(values) if i == 0 else None, memory=memory)
        system.realization = 0
        # made by whoever runs it: a run that never starts leaves nothing
        folder = os.path.join(results, ".run_" + uuid.uuid4().hex[:12])
        options = {"results": folder, "stem": call.run_stem(i),
                   "start": 0, "jit": jit, "t_end": by_time,
                   "depth": engine.DEPTH_LIMIT}
        prepared.append((system, n_ticks, options, folder))
        call.asked = asked
    for system, n_ticks, options, folder in prepared:
        try:
            payload = pickle.dumps((pickle.dumps(system, -1), n_ticks, options,
                                    None), -1)
            reason = None
        except Exception as exc:
            payload, reason = None, "%s: %s" % (type(exc).__name__, exc)
        job = Job({"system": payload, "cwd": os.getcwd(),
                   "path": list(sys.path)},
                  cost=n_ticks * len(system.functions),
                  memory=memory[0] if memory else 0.0)
        call.runs.append(_Run(system, job, folder, payload))
        if payload is None:
            # a system that cannot be sent to a worker is run here
            print("runSystem %s: the system cannot be sent to a worker (%s); "
                  "the run is made here" % (Path(script).name, reason))
            try:
                os.makedirs(folder, exist_ok=True)
                job.finish("ok", engine.run(system, n_ticks, **options))
            except Exception as exc:
                job.finish("error", exc)
        else:
            # the nets of the system of this process are resolved here: the
            # result reads them, and the run itself is made elsewhere
            engine.resolve_nets(system,
                                engine.Schedule(system).global_order)
            pool.submit(job)
    _pending.append(call)
    _watch()
    print("runSystem %s: %d run%s given to the workers"
          % (Path(script).name, len(values), "" if len(values) == 1 else "s"))
    return call.value


#: the time a worker needs to import SLiCAP, in seconds. An estimate (Linux
#: laptop, 2026-12-11), used only to decide whether workers pay
_IMPORT_SECONDS = 2.0


def run_averages(script, build, ticks, t_end, store, signals, jit, results,
                 stem, params, step, averages, reduce, combine):
    """The runs of ``runSpectrum()`` with more than one run slot
    (PARALLEL.md section 16). It returns the result of the instruction, or
    None when there is only one run: the caller then makes it in this process.

    Every step value has *averages* runs. The system of a step value is built
    once and every run gets a copy of it. A worker makes the run and applies
    *reduce* to its record. *combine* ``(index of the step value, reduced
    data)`` is called here, in the order of the serial run: the result is the
    same as that of a serial run.

    The first run is made in this process, it measures the time of a run.
    The other runs go to the workers if the estimated time with workers is
    shorter than the time of making them here (16.o to 16.s)."""
    start_time = time.time()
    stem = stem or Path(script).stem
    results = os.path.abspath(results if results is not None
                              else ini.results_path)
    os.makedirs(results, exist_ok=True)
    values, step_info = system_module._step_runs(params, step, False)
    if len(values) * averages < 2:
        return None
    # the runs of an earlier call write first
    finish_all()
    memory = []
    systems, asked, lengths, stops = [], None, [], []
    for i, run_params in enumerate(values):
        system, asked, n_ticks, by_time = system_module._prepare_run(
            build, run_params, ticks, t_end, store, signals,
            check=len(values) + 1 if i == 0 else None, averaged=True,
            memory=memory)
        systems.append(system)
        lengths.append(n_ticks)
        stops.append(by_time)
    one_record = memory[0] if memory else 0.0

    def run_stem(i, r):
        base = stem if step_info is None else "%s_s%d" % (stem, i)
        return "%s_a%d" % (base, r)

    def options_of(i, r, folder):
        return {"results": folder, "stem": run_stem(i, r), "start": 0,
                "jit": jit, "t_end": stops[i], "depth": engine.DEPTH_LIMIT}

    def task_of(r):
        return {"realization": r, "asked": asked, "reduce": reduce,
                "keep": r == 0}

    # one copy of every system, made before any run changes it
    tasks = [(i, r) for i in range(len(values)) for r in range(averages)]
    try:
        blobs = [pickle.dumps(system, -1) for system in systems]
    except Exception as exc:
        print("runSpectrum %s: the system cannot be sent to a worker (%s); "
              "the runs are made here" % (Path(script).name,
                                          "%s: %s" % (type(exc).__name__, exc)))
        return None

    done = {}                    # (i, r) -> RunResult

    def run_here(i, r):
        """One run in this process, with its files in the results folder."""
        if r == 0:
            system = systems[i]
            system.realization = 0
        else:
            system = pickle.loads(blobs[i])
        result, reduced = run_task(system, lengths[i],
                                   options_of(i, r, results), task_of(r))
        done[(i, r)] = result
        combine(i, reduced)

    run_here(0, 0)
    first = done[(0, 0)]
    rest = tasks[1:]
    workers = _workers_for(rest, lengths, first, run_slots(), one_record)
    if workers < 2:
        for i, r in rest:
            run_here(i, r)
        return _collect_averages(script, systems, done, tasks, asked,
                                 step_info, averages, results, stem,
                                 start_time, 0)
    pool = _get_pool()
    jobs = {}
    for i, r in rest:
        folder = os.path.join(results, ".run_" + uuid.uuid4().hex[:12])
        if r == 0:
            # the system of this process, whose nets are resolved here: the
            # result reads them
            engine.resolve_nets(systems[i],
                                engine.Schedule(systems[i]).global_order)
        data = pickle.dumps((blobs[i], lengths[i], options_of(i, r, folder),
                             task_of(r)), -1)
        job = Job({"system": data, "cwd": os.getcwd(),
                   "path": list(sys.path)},
                  cost=lengths[i] * len(systems[i].functions),
                  memory=one_record)
        jobs[(i, r)] = (job, folder, data)
        pool.submit(job, limit=workers)
    print("runSpectrum %s: %d runs given to %d workers, 1 run made here"
          % (Path(script).name, len(rest), workers))
    try:
        for i, r in rest:
            job, folder, data = jobs[(i, r)]
            _wait(job, results, stem, [j for j, _f, _d in jobs.values()],
                  [(f, run_stem(a, b)) for (a, b), (_j, f, _d) in jobs.items()])
            status, value = job.status, job.value
            if status == "load_failed":
                print("runSpectrum %s: a worker could not load the system "
                      "(%s); the run is made here" % (Path(script).name, value))
                blob, n, options, task = pickle.loads(data)
                system = pickle.loads(blob)
                os.makedirs(folder, exist_ok=True)
                status, value = "ok", run_task(system, n, options, task)
            if status == "error":
                if job.text:
                    value.add_note("in the worker:\n" + job.text)
                raise value
            result, reduced = value
            _move_folder(folder, results, result)
            done[(i, r)] = result
            combine(i, reduced)
    finally:
        for job, folder, _data in jobs.values():
            if not job.done.is_set():
                _stop_jobs([(folder, None)])
        for job, folder, _data in jobs.values():
            job.done.wait()
            shutil.rmtree(folder, ignore_errors=True)
    return _collect_averages(script, systems, done, tasks, asked, step_info,
                             averages, results, stem, start_time, workers)


def _workers_for(rest, lengths, first, slots, one_record):
    """The number of workers for the runs *rest* (``(step index, average)``
    pairs), given the first run *first* that was made here (16.p to 16.s).

    In words. A worker needs the start time *start*: the import of SLiCAP and
    the compiling of the run. The workers start at the same time, so the
    time with *n* workers is *start* plus the serial time over *n*. The
    workers are used if that is shorter than the serial time. *n* is limited
    by the run slots, by the number of runs and by the memory."""
    pool_memory = None
    available = system_module._available_memory()
    if available is not None:
        pool_memory = available * system_module._MEMORY_SHARE
    n = min(slots, len(rest))
    if pool_memory is not None:
        n = min(n, int(pool_memory // (one_record + 500e6)))
    if n < 2:
        return 1
    first_ticks = lengths[0]
    serial = sum(first.seconds * lengths[i] / first_ticks for i, _r in rest)
    start = first.compile_seconds + _IMPORT_SECONDS
    return n if start + serial / n < serial else 1


def _wait(job, results, stem, jobs, folders):
    """Wait for *job*. A stop file of the instruction stops all runs."""
    while not job.done.wait(0.2):
        path = os.path.join(results, stem + ".stop")
        if os.path.exists(path):
            _stop_jobs([(f, n) for f, n in folders])
            try:
                os.remove(path)
            except OSError:
                pass


def _stop_jobs(folders):
    """A stop request in the folder of each run, ``(folder, run stem)``. A
    run that still waits stops after its first block."""
    for folder, name in folders:
        if name is None:
            continue
        try:
            os.makedirs(folder, exist_ok=True)
            Path(folder, name + ".stop").touch()
        except OSError:
            pass


def _move_folder(folder, results, result):
    """The files of one run from its folder to the results folder."""
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            if name.endswith(".stop"):
                continue
            os.replace(os.path.join(folder, name), os.path.join(results, name))
    if result is not None and result.state_file:
        result.state_file = os.path.join(results,
                                         os.path.basename(result.state_file))
    shutil.rmtree(folder, ignore_errors=True)


def _collect_averages(script, systems, done, tasks, asked, step_info, averages,
                      results, stem, start_time, workers):
    """The result of the instruction from its runs, in the order of the
    serial run."""
    kept, others = [], []
    for i, r in tasks:
        result = done[(i, r)]
        if r == 0:
            if kept:
                system_module._share_ticks(kept[0][1], result)
            kept.append((systems[i], result))
        else:
            others.append(result)
    runtime = time.time() - start_time        # the wall clock
    return system_module._collect(str(script), kept, others, asked, step_info,
                                  runtime, averages, results, stem)


def _get_pool():
    global _pool
    slots = run_slots()
    if _pool is not None and _pool.slots != slots:
        finish_all()
        _pool.close()
        _pool = None
    if _pool is None:
        available = system_module._available_memory()
        memory = (None if available is None
                  else available * system_module._MEMORY_SHARE)
        _pool = Pool(slots, memory)
        _hook()
    return _pool


# ---- stop requests ----------------------------------------------------------

def _watch():
    """A stop request in the results folder stops all pending runs."""
    global _watcher
    if _watcher is not None and _watcher.is_alive():
        return

    def watch():
        while True:
            calls = [c for c in list(_pending) if not c.done]
            if not calls:
                return
            for call in calls:
                path = os.path.join(call.results, call.stem + ".stop")
                if os.path.exists(path):
                    _stop(calls)
                    try:
                        os.remove(path)
                    except OSError:
                        pass
                    break
            time.sleep(0.2)

    _watcher = threading.Thread(target=watch, daemon=True)
    _watcher.start()


def _stop(calls):
    """Every run of *calls* that has not finished gets a stop request in its
    own folder. A run that still waits stops after its first block."""
    for call in calls:
        for i, run in enumerate(call.runs):
            if not run.job.done.is_set():
                try:
                    os.makedirs(run.folder, exist_ok=True)
                    Path(run.folder, call.run_stem(i) + ".stop").touch()
                except OSError:
                    pass


# ---- the end of the script --------------------------------------------------

def _hook():
    global _hooked
    if _hooked:
        return
    _hooked = True
    previous = sys.excepthook

    def excepthook(*args):
        global _script_failed
        _script_failed = True
        previous(*args)

    sys.excepthook = excepthook
    atexit.register(_at_exit)


def _at_exit():
    """A script that ends waits for all its runs. A failed run makes it fail.
    A script that has already failed does not wait."""
    try:
        if _script_failed:
            if _pool is not None:
                _pool.close()
            for call in _pending:
                for run in call.runs:
                    shutil.rmtree(run.folder, ignore_errors=True)
            return
        finish_all()
        if _pool is not None:
            _pool.close()
        if not _failed:
            return
        for call in _failed:
            traceback.print_exception(call.error)
    except BaseException:
        traceback.print_exc()
    # an exception in an exit handler leaves the exit status 0
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(1)
