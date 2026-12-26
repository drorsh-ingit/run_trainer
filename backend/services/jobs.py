"""Slow AI work that finishes even if the browser goes away.

A phone drops its connection when it locks or the user switches apps. The work runs on its own
thread and its result is kept for a while, so the page can ask for it once it is back.
Jobs live in memory: they assume a single server process and don't survive a restart.

Every stage is logged with the job's id. Logs never include messages or plan content.
"""
import json
import logging
import threading
import time
import uuid
from typing import Callable, Generator

logger = logging.getLogger(__name__)

_KEEP_SECONDS = 3600
_KEEPALIVE_SECONDS = 10

_jobs: dict[str, "Job"] = {}
_lock = threading.Lock()


class JobRunning(Exception):
    """An exclusive job is already running for this plan."""


class Job:
    def __init__(self, kind: str, plan_id: int, user_id: int, exclusive: bool):
        self.id = uuid.uuid4().hex
        self.kind = kind
        self.started_at = time.monotonic()
        self.plan_id = plan_id
        self.user_id = user_id
        self.exclusive = exclusive
        self.done = threading.Event()
        self.finished_at: float | None = None
        self.result: dict | None = None

    def log(self, message: str, *args) -> None:
        logger.info("AI job %s (%s, plan %s) after %.0fs: " + message, self.id[:8], self.kind, self.plan_id,
                    time.monotonic() - self.started_at, *args)


def start(kind: str, plan_id: int, user_id: int, work: Callable[[], dict], exclusive: bool = False) -> Job:
    """Run `work` on a thread. It returns the event to send to the page.

    `work` must not touch the request's database session: that is closed while it runs.
    With `exclusive`, raises JobRunning if the plan already has an exclusive job in progress.
    """
    job = Job(kind, plan_id, user_id, exclusive)
    with _lock:
        cutoff = time.monotonic() - _KEEP_SECONDS
        for old in [j for j in _jobs.values() if j.finished_at and j.finished_at < cutoff]:
            del _jobs[old.id]
        if exclusive and any(j.exclusive and j.plan_id == plan_id and not j.done.is_set() for j in _jobs.values()):
            job.log("refused, the previous change is still running")
            raise JobRunning()
        _jobs[job.id] = job
    job.log("started")

    def run():
        try:
            job.result = work()
        except Exception as e:
            logger.exception("AI job %s failed", job.id[:8])
            job.result = {"type": "error", "message": str(e) or "Something went wrong. Please try again."}
        finally:
            job.finished_at = time.monotonic()
            job.done.set()
            job.log("finished with %r", job.result["type"])

    threading.Thread(target=run, daemon=True).start()
    return job


def get(job_id: str, plan_id: int, user_id: int) -> Job | None:
    job = _jobs.get(job_id)
    return job if job and (job.plan_id, job.user_id) == (plan_id, user_id) else None


def sse(event: dict) -> str:
    return f"data: {json.dumps(event)}\n\n"


def stream(job: Job, status: str) -> Generator[str, None, None]:
    """Send the job's id, then keep the connection warm until its result is ready."""
    try:
        yield sse({"type": "job", "id": job.id})
        yield sse({"type": "status", "message": status})
        while not job.done.wait(timeout=_KEEPALIVE_SECONDS):
            yield ": keepalive\n\n"  # SSE comment, ignored by the page
        yield sse(job.result)
        job.log("result sent")
    except GeneratorExit:
        job.log("the page disconnected; the work continues")
        raise
