"""Typed failures of the jobs module; each user-facing one has a rule in ``api/errors.py`` (ADR-023).

A job that ends badly keeps the rule's code in ``job.notice_code`` (``job_failed``, ``job_cancelled``,
``job_access_changed``), so the Activity page (Q5) words it exactly like a failed request.
"""

from __future__ import annotations

from ..exceptions import LighthouseError

NOTICE_FAILED = "job_failed"
NOTICE_CANCELLED = "job_cancelled"
NOTICE_ACCESS_CHANGED = "job_access_changed"
NOTICE_TIMED_OUT = "job_timed_out"  # ran longer than its kind's timeout_seconds (Q3)
NOTICE_INTERRUPTED = "job_interrupted"  # its worker was lost twice: not run a third time (Q3)
NOTICE_FEED_ACCESS_CHANGED = "job_feed_access_changed"  # a live stream ended: the person may no longer see jobs (Q4)
NOTICE_INCOMPLETE = "job_incomplete"  # part of what it records was saved, part not; never retried (Q10)


class JobError(LighthouseError):
    """Base failure of the jobs module."""


class UnknownJobKind(JobError):
    """No handler is registered under this kind (a programming or deployment error, never the person's)."""


class JobKindConflict(JobError):
    """Two handlers were registered under one kind."""


class JobPayloadInvalid(JobError):
    """The request for a job did not match the payload its kind declares."""


class JobNotFound(JobError):
    """No such job, or one the person may not see (another organization's job is not found, QD-5)."""


class JobLimitReached(JobError):
    """The person already has as many jobs of this kind waiting as fair use allows (QD-6)."""


class JobNotCancellable(JobError):
    """The job's kind cannot be cancelled once it runs, or the job has finished already."""


class JobAccessChanged(JobError):
    """The person who asked may no longer do this (suspended, role removed, organization changed), checked again
    before the work starts (QD-5)."""


class JobFailed(JobError):
    """The job's work failed; the notice says what to do."""


class JobCancelled(JobError):
    """The job was cancelled before it finished."""


class JobTimedOut(JobError):
    """The job ran longer than its kind allows and was stopped (``job_timed_out``)."""


class JobInterrupted(JobError):
    """The job's worker was lost twice while running it; it is not run a third time (``job_interrupted``)."""


class JobIncomplete(JobError):
    """The job saved part of what it records and not the rest (``job_incomplete``). Not retried: a second run would
    write the saved part again. A handler raises it after its own work, so the job does not show as succeeded."""

    notice_code = NOTICE_INCOMPLETE
    retryable = False


class DuplicateJob(JobError):
    """Internal: another enqueue of the same request won the race for the dedupe key."""


class JobRequestInvalid(JobError):
    """A jobs request the API cannot read (an unknown status, a page size it does not offer, a negative offset)."""
