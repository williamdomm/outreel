"""Background work: progress, remarks, failures, one job per video."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator

import pytest
from apps.web.tests.conftest import Browser

from outreel_web.jobs import BusyError, Job, JobRunner, JobStatus


@pytest.fixture
def jobs() -> Iterator[JobRunner]:
    runner = JobRunner()
    logging.getLogger("outreel_studio").setLevel(logging.INFO)
    yield runner
    logging.getLogger("outreel_studio").setLevel(logging.NOTSET)
    runner.close()


def test_progress_and_remarks_come_from_the_logs(jobs: JobRunner) -> None:
    def work(job: Job) -> str:
        logging.getLogger("outreel_studio.render").info("2/4 Product clips…")
        logging.getLogger("outreel_studio.render").warning("small photo")
        return "result"

    job = jobs.start("video:a", "Making the video", "/", work)
    jobs.close()
    assert (job.step, job.steps, job.notes, job.result) == (2, 4, ["small photo"], "result")
    assert job.status is JobStatus.DONE
    assert jobs.latest("video:a") is job
    assert jobs.latest("video:b") is None


def test_one_job_per_key(jobs: JobRunner) -> None:
    release = threading.Event()
    job = jobs.start("a", "t", "/", lambda job: release.wait(5))
    with pytest.raises(BusyError):
        jobs.start("a", "t", "/", lambda job: None)
    other = jobs.start("b", "t", "/", lambda job: None)
    release.set()
    jobs.close()
    assert not job.active
    assert not other.active


def test_a_bug_is_logged_and_not_shown(jobs: JobRunner, caplog: pytest.LogCaptureFixture) -> None:
    def work(job: Job) -> None:
        raise TypeError("internal detail")

    job = jobs.start("a", "t", "/", work)
    jobs.close()
    assert job.status is JobStatus.FAILED
    assert "internal detail" not in (job.error or "")
    assert "internal detail" in caplog.text


def test_waiting_and_running_time_are_told_apart(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    runner = browser.services.jobs
    first = [
        runner.start(f"k{n}", "Making the video", "/", lambda job: release.wait(5)) for n in "ab"
    ]
    last = runner.start("c", "Making the video", "/", lambda job: None)
    try:
        assert "Waiting for other work" in browser.get(f"/jobs/{last.id}").text
        while first[0].started is None:
            time.sleep(0.01)
        first[0].started -= 61
        page = browser.get(f"/jobs/{first[0].id}").text
        assert "61 s so far" in page
        assert "Waiting for other work" not in page
    finally:
        release.set()
