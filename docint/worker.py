"""Worker pool. Each worker is a process: parsers of untrusted files can crash or hang without taking the API down."""
import multiprocessing as mp
import os
import signal
import sys
import time
import traceback

from . import db, jobs
from .config import settings
from .errors import PermanentError
from .pipeline import run_job


def work_one(worker):
    """Process one job; False if the queue is empty."""
    job = jobs.claim(worker)
    if not job:
        return False
    if job["attempts"] > settings.max_attempts:              # it repeatedly killed its worker
        jobs.fail(job, "worker_crash", "Processing crashed or timed out repeatedly.", permanent=True)
        return True
    try:
        run_job(job)
    except PermanentError as e:
        jobs.fail(job, e.code, str(e), permanent=True)
    except Exception as e:
        traceback.print_exc()
        jobs.fail(job, "processing_error", f"{type(e).__name__}: {e}")
    return True


def loop(worker):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGALRM, signal.SIG_DFL)            # default action kills even a hung C library
    parent, idle = os.getppid(), 0.05
    while os.getppid() == parent:
        signal.alarm(settings.job_timeout_s)
        busy = work_one(worker)
        signal.alarm(0)
        idle = 0.05 if busy else min(idle * 1.5, 0.7)
        if not busy:
            time.sleep(idle)


def main(n=None):
    db.init()
    n = n or settings.workers
    ctx, procs, stop = mp.get_context("spawn"), {}, []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    signal.signal(signal.SIGINT, lambda *_: stop.append(1))
    seq = 0
    print(f"docint worker: {n} processes", flush=True)
    while not stop:
        for name, p in list(procs.items()):
            if not p.is_alive():
                print(f"worker {name} exited ({p.exitcode}); restarting", file=sys.stderr, flush=True)
                jobs.release(name)
                del procs[name]
        while len(procs) < n:
            seq += 1
            name = f"{os.uname().nodename}-{os.getpid()}-{seq}"
            procs[name] = ctx.Process(target=loop, args=(name,), daemon=True)
            procs[name].start()
        time.sleep(0.3)
    for name, p in procs.items():
        p.terminate()
        p.join(5)
        jobs.release(name)


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
