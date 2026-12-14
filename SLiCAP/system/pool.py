"""The workers and the jobs that wait for them (PARALLEL.md section 7).

One pool serves all run instructions of a process. It never runs more jobs
at the same time than it has run slots. Of the waiting jobs it starts the
most expensive one first. A job that would not fit in memory next to the
running ones waits. One job can always run.

The workers are separate Python processes (:mod:`SLiCAP.system.worker`) that
are connected by pipes. Python's ``multiprocessing`` was REJECTED
(2026-12-08): on Windows and macOS it executes a script without an
``if __name__ == "__main__":`` line again in every worker.

The threads of this module only send and receive. They do not touch SLiCAP.
"""
import os
import pickle
import subprocess
import sys
import threading
import time
from pathlib import Path

from .worker import read_message, write_message

#: memory of one worker without the records of its run, in bytes (measured
#: 2026-12-11: 400 MB after compiling)
WORKER_MEMORY = 500e6


class Job:
    """One run for a worker.

    :param message: the job as the worker reads it (a dict)
    :param cost: only sets the order, the most expensive job starts first
    :param memory: memory the run needs beside the worker itself, in bytes
    """

    def __init__(self, message, cost=0.0, memory=0.0):
        self.message = message
        self.cost = float(cost)
        self.memory = float(memory) + WORKER_MEMORY
        self.done = threading.Event()
        self.status = None            # "ok", "error", "load_failed"
        self.value = None             # the RunResult, or the exception
        self.text = ""                # the traceback in the worker
        self.finished = None          # the time of the answer

    def finish(self, status, value, text=""):
        self.status, self.value, self.text = status, value, text
        self.finished = time.time()
        self.message = None
        self.done.set()


#: a worker imports the SLiCAP of this process from its own file. Putting the
#: folder above the package first on the search path was REPLACED
#: (2026-12-11): for an installed SLiCAP that folder is site-packages, where
#: an old pathlib.py then replaced the one of Python, and no worker started
_START = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location("SLiCAP", sys.argv[1])
package = importlib.util.module_from_spec(spec)
sys.modules["SLiCAP"] = package
spec.loader.exec_module(package)
from SLiCAP.system import worker
worker.main()
"""


def _command():
    # -P: the working directory is not searched, a project file there cannot
    # replace a module of Python
    package = Path(__file__).resolve().parents[1] / "__init__.py"
    return [sys.executable, "-P", "-c", _START, str(package)]


def _environment():
    env = dict(os.environ)
    env["SLICAP_WORKER"] = "1"        # SLiCAPconfigure writes no settings
    env["MPLBACKEND"] = "Agg"
    # one run uses one core. The libraries must not start threads of their own
    env["OMP_NUM_THREADS"] = "1"
    env["OPENBLAS_NUM_THREADS"] = "1"
    env["MKL_NUM_THREADS"] = "1"
    return env


class Pool:
    """*slots* workers at most. *memory* is the memory the running jobs
    together may take, in bytes, None for no limit."""

    def __init__(self, slots, memory=None):
        self.slots = max(1, int(slots))
        self.memory = memory
        self._waiting = []
        self._running = []
        self._workers = []            # the processes
        self._condition = threading.Condition()
        self._closed = False

    def submit(self, job, limit=None):
        """Queue *job*. *limit*, if given, is the number of workers that this
        call may start at most (PARALLEL.md 16.r)."""
        with self._condition:
            self._waiting.append(job)
            # the highest cost first; equal costs in the order of submission
            self._waiting.sort(key=lambda j: -j.cost)
            unfinished = len(self._waiting) + len(self._running)
            self._condition.notify_all()
        # a worker is started here, in the calling thread: a script may end
        # right after this call
        while len(self._workers) < min(self.slots, unfinished, limit or self.slots):
            self._start_worker()

    def _start_worker(self):
        process = subprocess.Popen(
            _command(),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=_environment(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self._workers.append(process)
        threading.Thread(target=self._serve, args=(process,),
                         daemon=True).start()

    def _next_job(self):
        with self._condition:
            while True:
                if self._closed:
                    return None
                if self._waiting:
                    job = self._waiting[0]
                    used = sum(j.memory for j in self._running)
                    if (not self._running or self.memory is None
                            or used + job.memory <= self.memory):
                        self._waiting.pop(0)
                        self._running.append(job)
                        return job
                self._condition.wait()

    def _serve(self, process):
        """Give the jobs to one worker, one at a time."""
        while True:
            job = self._next_job()
            if job is None:
                return
            answer = None
            try:
                write_message(process.stdin, pickle.dumps(job.message, -1))
                data = read_message(process.stdout)
                if data is not None:
                    answer = pickle.loads(data)
            except Exception as exc:
                answer = ("error", exc, "")
            with self._condition:
                self._running.remove(job)
                self._condition.notify_all()
            if answer is None:
                job.finish("error", RuntimeError(
                    "the worker process of this run ended unexpectedly (exit "
                    "status %s). Its own messages are printed above. A worker "
                    "that was killed has usually run out of memory."
                    % process.wait()))
                self._replace(process)
                return
            job.finish(*answer)

    def _replace(self, process):
        process.kill()
        with self._condition:
            if self._closed:
                return
            self._workers.remove(process)
            needed = bool(self._waiting)
        if needed:
            self._start_worker()

    def close(self):
        """End the workers. Jobs that have not finished are abandoned."""
        with self._condition:
            self._closed = True
            self._condition.notify_all()
        for process in self._workers:
            process.kill()
        for process in self._workers:
            process.wait()
        self._workers = []
