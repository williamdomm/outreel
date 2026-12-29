"""Slow work (renders, model calls, website reads) in background threads.

Jobs live in memory: they are gone when the server stops, and everything they produce is in
files or in the lead store. One job runs per key (a video or a lead), so two clicks never
write the same files.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import StrEnum

from outreel_llm import LLMError
from outreel_studio.webpage import FetchError

logger = logging.getLogger(__name__)

MAX_JOBS = 200
"""Finished jobs beyond this are forgotten, oldest first."""

WORKERS = 2
"""Jobs that run at once; a render uses several threads of its own."""

_STEP = re.compile(r"(\d+)/(\d+) ")
_LOGGERS = ("outreel_studio", "outreel_agent", "outreel_llm")
_current: ContextVar[Job | None] = ContextVar("outreel_web_job", default=None)

EXPECTED = (ValueError, LookupError, RuntimeError, OSError, LLMError, FetchError)
"""Errors whose message is written for the operator; any other is a bug and is logged."""


class JobStatus(StrEnum):
    """Where a job is."""

    WAITING = "waiting"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class BusyError(RuntimeError):
    """Another job for the same video or lead has not finished."""


@dataclass
class Job:
    """One piece of background work.

    Attributes:
        key: What it works on, e.g. ``"video:bottle"``.
        title: What it does, as an interface text.
        back: Page to show when it is finished.
        id: Random id, used in URLs.
        status: Where it is.
        step: Current step, 0 before the first.
        steps: Number of steps, 0 when unknown.
        notes: Warnings and results for the operator.
        error: Why it failed.
        result: What it returned.
        started: When it began to run, on the monotonic clock.
    """

    key: str
    title: str
    back: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: JobStatus = JobStatus.WAITING
    step: int = 0
    steps: int = 0
    notes: list[str] = field(default_factory=list)
    error: str | None = None
    result: object = None
    started: float | None = None

    @property
    def seconds(self) -> int:
        """Whole seconds since the job began to run; 0 while it waits."""
        return int(time.monotonic() - self.started) if self.started is not None else 0

    @property
    def active(self) -> bool:
        """Whether the job has not finished."""
        return self.status in (JobStatus.WAITING, JobStatus.RUNNING)


class JobLogHandler(logging.Handler):
    """Turns the log records of a job's thread into its progress and notes.

    The renderer logs ``"2/4 Product clips…"`` as it goes; warnings are what the command line
    would show on stderr.
    """

    def emit(self, record: logging.LogRecord) -> None:
        """Handles one record; records outside a job are ignored."""
        job = _current.get()
        if job is None:
            return
        message = record.getMessage()
        step = _STEP.match(message)
        if step is not None and record.name == "outreel_studio.render":
            job.step, job.steps = int(step[1]), int(step[2])
        elif record.levelno >= logging.WARNING:
            job.notes.append(message)


class JobRunner:
    """Runs jobs and remembers them for the pages that show them."""

    def __init__(self) -> None:
        """Starts the worker pool and listens to the packages' logs."""
        self._pool = ThreadPoolExecutor(WORKERS, thread_name_prefix="outreel-job")
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._lock = threading.Lock()
        self._handler = JobLogHandler(logging.INFO)
        for name in _LOGGERS:
            logging.getLogger(name).addHandler(self._handler)

    def close(self) -> None:
        """Waits for running jobs, drops waiting ones and stops listening to the logs."""
        self._pool.shutdown(cancel_futures=True)
        for name in _LOGGERS:
            logging.getLogger(name).removeHandler(self._handler)

    def start(self, key: str, title: str, back: str, work: Callable[[Job], object]) -> Job:
        """Queues a job.

        Args:
            key: What it works on.
            title: What it does, as an interface text.
            back: Page to show when it is finished.
            work: The work; it gets the job and may set its progress and notes.

        Raises:
            BusyError: A job with this key has not finished.
        """
        job = Job(key, title, back)
        with self._lock:
            if any(other.key == key and other.active for other in self._jobs.values()):
                raise BusyError("Something is still running here. Wait until it is finished.")
            self._jobs[job.id] = job
            for old in [j.id for j in self._jobs.values() if not j.active][:-MAX_JOBS]:
                del self._jobs[old]
        self._pool.submit(self._run, job, work)
        return job

    def _run(self, job: Job, work: Callable[[Job], object]) -> None:
        token = _current.set(job)
        job.started = time.monotonic()
        job.status = JobStatus.RUNNING
        try:
            job.result = work(job)
        except EXPECTED as exc:
            logger.info("Job %s failed: %s", job.title, exc)
            job.error = str(exc)
            job.status = JobStatus.FAILED
        except Exception:
            logger.exception("Job %s failed", job.title)
            job.error = "Unexpected error; the terminal shows the details."
            job.status = JobStatus.FAILED
        else:
            job.status = JobStatus.DONE
        finally:
            _current.reset(token)

    def get(self, job_id: str) -> Job | None:
        """Returns a job by id, or ``None``."""
        with self._lock:
            return self._jobs.get(job_id)

    def latest(self, key: str) -> Job | None:
        """Returns the newest job for a key, or ``None``."""
        with self._lock:
            return next((job for job in reversed(self._jobs.values()) if job.key == key), None)

    def busy(self, key: str) -> bool:
        """Whether a job for this key has not finished."""
        job = self.latest(key)
        return job is not None and job.active
