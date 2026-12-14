"""A worker: a process that executes system runs (PARALLEL.md section 7).

Started by :mod:`SLiCAP.system.pool`.
It reads jobs from its standard input and writes one answer per job to its
standard output. A job holds a system that the parent has built. The worker
loads no project, runs no design script and writes no settings file.

When the parent closes the input, or ends, the worker ends at once, also in
the middle of a run. It then removes the folders of its runs that the parent
has not collected: a parent that was terminated cannot do that itself.
"""
import os
import pickle
import queue
import shutil
import struct
import sys
import threading
import traceback

# every message is its length in 8 bytes, followed by a pickle
_LENGTH = struct.Struct("<Q")


def write_message(stream, data):
    """Write the bytes *data* as one message."""
    stream.write(_LENGTH.pack(len(data)))
    stream.write(data)
    stream.flush()


def read_message(stream):
    """The bytes of the next message, or None when the stream has ended."""
    header = stream.read(_LENGTH.size)
    if len(header) < _LENGTH.size:
        return None
    size = _LENGTH.unpack(header)[0]
    data = stream.read(size)
    if len(data) < size:
        return None
    return data


#: the folders of the runs this worker has made
_folders = []


def run_task(system, ticks, options, task):
    """Make one run. *task* is None for a run of ``runSystem()``, the answer
    is then its ``RunResult``.

    A task is one run of a set of independent runs (PARALLEL.md section 16),
    a dictionary:

    - ``realization``: the index of the run among the averages.
    - ``asked``: ``{"block.output": name asked for}``, the names of the traces.
    - ``reduce``: the reducer, ``reduce(system, result, asked)``. It makes
      the data that the caller combines, so that the full record need not
      travel.
    - ``keep``: whether the record is kept. A record that is not kept leaves
      only its numbers, as in a serial run.

    The answer is then ``(RunResult, reduced data)``."""
    from SLiCAP.system.engine import run
    if task is None:
        return run(system, ticks, **options)
    system.realization = task["realization"]
    result = run(system, ticks, **options)
    asked = task["asked"]
    result.traces = {asked.get(k, k): v for k, v in result.traces.items()}
    reduced = task["reduce"](system, result, asked)
    if not task["keep"]:
        result.traces, result.time = {}, None
    return result, reduced


def _execute(job):
    """The answer to one job: ``(status, value, text)``."""
    try:
        os.chdir(job["cwd"])
        # added at the end: they may not replace a module of Python
        sys.path.extend(p for p in job["path"] if p not in sys.path)
        blob, ticks, options, task = pickle.loads(job["system"])
        system = pickle.loads(blob)
        _folders.append(options["results"])
        os.makedirs(options["results"], exist_ok=True)
    except Exception as exc:
        # the parent runs this one itself
        return "load_failed", "%s: %s" % (type(exc).__name__, exc), ""
    try:
        return "ok", run_task(system, ticks, options, task), ""
    except Exception as exc:
        return "error", exc, traceback.format_exc()


def main():
    jobs_in = sys.stdin.buffer
    # the answers go to the original standard output. Everything that is
    # printed during a run goes to the standard error instead, so that it
    # cannot damage an answer
    answers = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    jobs = queue.Queue()

    def listen():
        while True:
            data = read_message(jobs_in)
            if data is None:
                for folder in _folders:
                    shutil.rmtree(folder, ignore_errors=True)
                os._exit(0)
            jobs.put(data)

    threading.Thread(target=listen, daemon=True).start()
    while True:
        answer = _execute(pickle.loads(jobs.get()))
        try:
            data = pickle.dumps(answer, -1)
        except Exception:
            status, value, text = answer
            data = pickle.dumps((status, RuntimeError(
                "%s: %s" % (type(value).__name__, value)), text), -1)
        sys.stdout.flush()
        write_message(answers, data)
