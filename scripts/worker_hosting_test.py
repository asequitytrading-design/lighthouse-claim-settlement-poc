"""Hosting test of the background-job worker on a Databricks workspace (ADR-048), run from a laptop.

Runs the worker's self-test (``scripts/worker.py probe``) once as a job on the workspace, beside its Lakebase, and
writes a report that is safe to paste into an e-mail: hosts, user names, workspace and organization IDs are masked.

  python scripts/worker_hosting_test.py --host <Lakebase DIRECT host> --lakebase-instance <instance or project>

Before it: the operational store is migrated and the identity running this test (the signed-in user of the Databricks
CLI profile) has a Lakebase role with use of ``lighthouse_ops`` (``lighthouse platform ops upgrade`` and
``ops grant``, docs/deployment-runbook.md). The test never starts, stops or resizes Lakebase or the app.

Steps (each reported as OK, FAILED or SKIPPED; a failed step never hides the next ones' result):
  1. workspace and identity          5. the probe as a one-time job (serverless, or --cluster-id)
  2. the host is the direct host     6. the probe from this laptop for comparison (--compare-local)
  3. Lakebase endpoint state         7. clean-up of the uploaded code
  4. the operational store from here (revision, queue tables)
The report goes to the screen and to --out (default worker-hosting-report.txt).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

MARK = "WORKER_PROBE_REPORT "  # printed by lighthouse_worker.probe
FOLDER = ".lighthouse-worker-hosting-test"
DEPENDENCIES = [
    "pyyaml>=6",
    "pydantic>=2",
    "sqlalchemy>=2",
    "alembic>=1.13,<2",
    "pgqueuer>=2.3,<3",
    "psycopg[binary]>=3.2,<4",
]
UPLOAD = ("src", "config", "scripts/worker.py")


# ---------------------------------------------------------------------------------------------------- masking
class Masker:
    """Replaces every identifying value with a placeholder before anything is printed or written."""

    PATTERNS = (
        (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "<user>"),
        (
            re.compile(
                r"\b[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.(?:databricks\.com|azuredatabricks\.net|gcp\.databricks\.com|databricksapps\.com)\b",
                re.I,
            ),
            "<host>",
        ),
        (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<id>"),
        (re.compile(r"\b\d{10,}\b"), "<number>"),
        (re.compile(r"/Users/[^/\s]+/"), "/Users/<user>/"),
    )

    def __init__(self, *secrets: str):
        self.secrets = sorted({s for s in secrets if s and len(s) >= 4}, key=len, reverse=True)

    def __call__(self, text: object) -> str:
        out = str(text)
        for pattern, placeholder in self.PATTERNS:  # first: an e-mail is masked whole, never only its name part
            out = pattern.sub(placeholder, out)
        for secret in self.secrets:
            out = out.replace(secret, "<masked>")
        return out


def find_probe_report(logs: str) -> dict | None:
    """The probe's one-line report in a job's output, or None."""
    for line in reversed(logs.splitlines()):
        if MARK in line:
            try:
                return json.loads(line.split(MARK, 1)[1])
            except json.JSONDecodeError:
                return None
    return None


def error_lines(text: str, limit: int = 25) -> list[str]:
    """The lines of a log that say what went wrong: exception names and messages, never the whole log."""
    keep = [
        line.strip()
        for line in text.splitlines()
        if re.search(r"(Error|Exception|Traceback|refused|denied|FATAL)", line)
    ]
    return keep[-limit:]


# ---------------------------------------------------------------------------------------------------- the test
class HostingTest:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.steps: list[dict] = []
        self.facts: dict[str, object] = {"started_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")}
        self.mask = Masker(args.host)
        self.w = None
        self.user = ""
        self.root = ""

    def step(self, name: str, status: str, detail: object = "") -> None:
        entry = {"step": name, "status": status, "detail": self.mask(detail)}
        self.steps.append(entry)
        print(f"[{status}] {name}: {entry['detail']}", flush=True)

    def run(self) -> int:
        for name, action in (
            ("1 workspace", self.workspace),
            ("2 direct host", self.direct_host),
            ("3 lakebase", self.lakebase),
            ("4 store from here", self.store_from_here),
            ("5 probe as a job", self.probe_job),
            ("6 probe from here", self.probe_here),
            ("7 clean-up", self.clean_up),
        ):
            try:
                action(name)
            except Exception as exc:  # report and go on: the report is the point
                self.step(name, "FAILED", f"{type(exc).__name__}: {exc}")
                self.facts.setdefault("tracebacks", []).append(self.mask("".join(traceback.format_exc()[-1500:])))
        return self.report()

    # 1
    def workspace(self, name: str) -> None:
        if self.args.profile:
            os.environ["DATABRICKS_CONFIG_PROFILE"] = self.args.profile
        from databricks.sdk import WorkspaceClient

        self.w = WorkspaceClient()
        me = self.w.current_user.me()
        self.user = me.user_name or ""
        self.mask = Masker(self.args.host, self.user, self.w.config.host or "", me.id or "")
        host = (self.w.config.host or "").lower()
        cloud = "azure" if "azuredatabricks" in host else "gcp" if "gcp." in host else "aws"
        self.facts["cloud"] = cloud
        self.facts["identity"] = "service principal" if "@" not in self.user else "user"
        self.root = f"/Workspace/Users/{self.user}/{FOLDER}"
        self.step(name, "OK", f"signed in ({self.facts['identity']}, {cloud})")

    # 2
    def direct_host(self, name: str) -> None:
        from lighthouse_poc.platform.ops_store import pooled_host

        if pooled_host(self.args.host):
            self.step(name, "FAILED", "the host ends in -pooler: give the endpoint's direct host (NOTIFY needs it)")
            raise SystemExit(self.report())
        self.step(name, "OK", "not a pooled host")

    # 3
    def lakebase(self, name: str) -> None:
        name_ = self.args.lakebase_instance
        try:  # autoscaling project (Lakebase Postgres)
            branches = self.w.api_client.do("GET", f"/api/2.0/postgres/projects/{name_}/branches").get("branches", [])
            states = []
            for branch in branches:
                for ep in self.w.api_client.do("GET", f"/api/2.0/postgres/{branch['name']}/endpoints").get(
                    "endpoints", []
                ):
                    st, spec = ep.get("status", {}), ep.get("spec", {})
                    states.append(
                        {
                            "state": st.get("current_state"),
                            "disabled": bool(spec.get("disabled") or st.get("disabled")),
                            "min_cu": spec.get("autoscaling_limit_min_cu"),
                            "max_cu": spec.get("autoscaling_limit_max_cu"),
                            "suspend": spec.get("suspend_timeout_duration"),
                        }
                    )
            self.facts["lakebase"] = {"kind": "autoscaling project", "endpoints": states}
            self.step(name, "OK", f"autoscaling project, endpoints {states}")
            return
        except Exception as exc:
            first = f"{type(exc).__name__}"
        instance = self.w.database.get_database_instance(name_)  # provisioned instance
        info = {
            "kind": "provisioned instance",
            "state": getattr(instance.state, "value", instance.state),
            "capacity": instance.capacity,
            "pg_version": instance.pg_version,
        }
        self.facts["lakebase"] = info
        self.step(name, "OK", f"provisioned instance {info} (not an autoscaling project: {first})")

    def _env(self) -> dict[str, str]:
        return {
            "LIGHTHOUSE_OPS_STORE": "lakebase",
            "LIGHTHOUSE_LAKEBASE_INSTANCE": self.args.lakebase_instance,
            "LIGHTHOUSE_OPS_PGHOST": self.args.host,
            "LIGHTHOUSE_OPS_PGDATABASE": self.args.database,
            "LIGHTHOUSE_OPS_PGUSER": self.user,
        }

    def _profile(self):
        os.environ.update(self._env())
        from lighthouse_poc.config import load_profile

        return load_profile(self.args.app_profile)

    # 4
    def store_from_here(self, name: str) -> None:
        from lighthouse_poc.platform.ops_store import ops_status

        started = time.monotonic()
        status = ops_status(self._profile().ops_store, logging.getLogger("hosting-test"))
        self.facts["store"] = {
            "status": status.status,
            "current": list(status.current),
            "head": list(status.head),
            "queue_tables": status.queue_ready,
            "check_seconds": round(time.monotonic() - started, 1),
        }
        self.step(name, "OK" if status.usable else "FAILED", status.detail)

    # 5
    def _upload(self) -> None:
        from databricks.sdk.service.workspace import ImportFormat

        files = []
        for top in UPLOAD:
            path = PROJECT / top
            items = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()]
            files += [p for p in items if "__pycache__" not in p.parts and not p.name.endswith((".pyc", ".local.yaml"))]
        for folder in sorted({str(p.parent.relative_to(PROJECT)) for p in files}):
            self.w.workspace.mkdirs(f"{self.root}/{folder}")
        for p in files:
            with p.open("rb") as fh:
                self.w.workspace.upload(
                    f"{self.root}/{p.relative_to(PROJECT).as_posix()}", fh, format=ImportFormat.AUTO, overwrite=True
                )
        self.facts["uploaded_files"] = len(files)

    def probe_job(self, name: str) -> None:
        from databricks.sdk.service import compute, jobs

        self._upload()
        params = sum((["--env", f"{k}={v}"] for k, v in self._env().items()), [])
        params += [
            "probe",
            "--profile",
            self.args.app_profile,
            "--spaced",
            str(self.args.spaced),
            "--burst",
            str(self.args.burst),
        ]
        task = jobs.SubmitTask(
            task_key="probe",
            spark_python_task=jobs.SparkPythonTask(python_file=f"{self.root}/scripts/worker.py", parameters=params),
        )
        kwargs: dict = {}
        if self.args.cluster_id:
            task.existing_cluster_id = self.args.cluster_id
            task.libraries = [compute.Library(pypi=compute.PythonPyPiLibrary(package=d)) for d in DEPENDENCIES]
            self.facts["compute"] = "existing cluster"
        else:
            task.environment_key = "worker"
            kwargs["environments"] = [
                jobs.JobEnvironment(
                    environment_key="worker",
                    spec=compute.Environment(
                        environment_version=self.args.environment_version, dependencies=DEPENDENCIES
                    ),
                )
            ]
            self.facts["compute"] = f"serverless (environment {self.args.environment_version})"
        submitted = time.monotonic()
        run = self.w.jobs.submit(
            run_name="lighthouse-worker-hosting-test", tasks=[task], timeout_seconds=self.args.timeout, **kwargs
        ).result(timeout=timedelta(seconds=self.args.timeout + 300))
        self.facts["job_wall_seconds"] = round(time.monotonic() - submitted, 1)
        child = run.tasks[0]
        self.facts["job"] = {
            "result": getattr(run.state.result_state, "value", None),
            "message": self.mask(run.state.state_message or ""),
            "setup_seconds": round((child.setup_duration or 0) / 1000, 1),
            "execution_seconds": round((child.execution_duration or 0) / 1000, 1),
            "queue_seconds": round((getattr(child, "queue_duration", 0) or 0) / 1000, 1),
        }
        output = self.w.jobs.get_run_output(child.run_id)
        logs = "\n".join(x for x in (output.logs, output.error, output.error_trace) if x)
        report = find_probe_report(logs)
        self.facts["probe_on_workspace"] = report
        if report is None:
            self.facts["job_errors"] = [self.mask(line) for line in error_lines(logs)]
            self.step(name, "FAILED", f"no probe report; job {self.facts['job']['result']}")
            return
        ok = report.get("succeeded") == report.get("jobs")
        self.step(name, "OK" if ok else "FAILED", report)

    # 6
    def probe_here(self, name: str) -> None:
        if not self.args.compare_local:
            self.step(name, "SKIPPED", "add --compare-local to measure from this machine too")
            return
        from lighthouse_worker.probe import run_probe

        logging.getLogger("lighthouse_poc").setLevel(logging.WARNING)
        report = asyncio.run(
            run_probe(
                self._profile(),
                burst=min(self.args.burst, 20),
                spaced=min(self.args.spaced, 3),
                logger=logging.getLogger("hosting-test"),
            )
        )
        self.facts["probe_from_laptop"] = report
        self.step(name, "OK", report)

    # 7
    def clean_up(self, name: str) -> None:
        if self.args.keep or not self.facts.get("uploaded_files"):
            self.step(name, "SKIPPED", "nothing uploaded" if not self.facts.get("uploaded_files") else "--keep")
            return
        self.w.workspace.delete(self.root, recursive=True)
        self.step(name, "OK", "uploaded code deleted")

    # ------------------------------------------------------------------------------------------------ report
    def report(self) -> int:
        self.facts["finished_utc"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
        self.facts["settings"] = {
            "spaced": self.args.spaced,
            "burst": self.args.burst,
            "app_profile": self.args.app_profile,
        }
        body = {"steps": self.steps, "facts": self.facts}
        text = (
            "===== WORKER HOSTING TEST: paste everything between the lines =====\n"
            + self.mask(json.dumps(body, indent=2, default=str))
            + "\n===== END OF WORKER HOSTING TEST =====\n"
        )
        Path(self.args.out).write_text(text)
        print("\n" + text)
        print(f"(also written to {self.args.out})")
        return 0 if all(s["status"] != "FAILED" for s in self.steps) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", required=True, help="Lakebase endpoint's DIRECT host (not the -pooler one)")
    parser.add_argument("--lakebase-instance", required=True, help="Lakebase instance or autoscaling project name")
    parser.add_argument(
        "--database", default="databricks_postgres", help="Postgres database (default databricks_postgres)"
    )
    parser.add_argument("--profile", help="Databricks CLI profile (default: DATABRICKS_CONFIG_PROFILE or DEFAULT)")
    parser.add_argument(
        "--app-profile", default="databricks-serving", help="Lighthouse profile (default databricks-serving)"
    )
    parser.add_argument("--spaced", type=int, default=5, help="jobs sent one at a time to an idle worker (wake-up)")
    parser.add_argument("--burst", type=int, default=60, help="jobs sent at once (throughput)")
    parser.add_argument("--cluster-id", help="run on this existing cluster instead of serverless compute")
    parser.add_argument("--environment-version", default="5", help="serverless environment version (default 5)")
    parser.add_argument("--timeout", type=int, default=1800, help="seconds the job may run (default 1800)")
    parser.add_argument("--compare-local", action="store_true", help="also run the probe from this machine")
    parser.add_argument("--keep", action="store_true", help="keep the uploaded code in the workspace")
    parser.add_argument(
        "--out", default="worker-hosting-report.txt", help="report file (default worker-hosting-report.txt)"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    return HostingTest(args).run()


if __name__ == "__main__":
    sys.exit(main())
