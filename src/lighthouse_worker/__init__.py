"""The background-job worker (spec-async-jobs Q3, ADR-048): runs the jobs that the API and other callers enqueue.

It meets the API only through ``lighthouse_poc.jobs`` (import contracts ``worker-never-imports-api`` and
``api-and-worker-only-through-jobs``). Modes (QD-8): ``service`` (``python -m lighthouse_worker``), ``embedded`` (a
thread of the API's process, ``main.build_embedded``) and PgQueuer's runner (``pgq run lighthouse_worker.main:factory``).
"""
