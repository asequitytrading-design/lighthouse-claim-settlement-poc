"""US3 (ADR-030): scorer files in the ScorerStore, references in scorer / scorer_version."""

import io
import logging
from types import SimpleNamespace

import pytest

from lighthouse_poc.api.errors import CATALOG
from lighthouse_poc.config import PROJECT_ROOT, PlatformConfig, load_profile
from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform.migrations import SchemaMigrator
from lighthouse_poc.platform.naming import PlatformNames
from lighthouse_poc.platform.scorer_repository import ScorerFileChanged, ScorerNotFound, ScorerRepository
from lighthouse_poc.platform.scorer_store import (
    LocalScorerStore,
    NoScorerStore,
    S3ScorerStore,
    ScorerFileExists,
    ScorerFileMissing,
    ScorerStoreUnavailable,
    VolumeScorerStore,
    build_scorer_store,
    scorer_key,
)

LOG = logging.getLogger("test_scorer_store")
KEY = scorer_key("agenticplatform", "claim_intake_triage", "polite", 1)


class FakeS3:
    """put_object / get_object with the error shape of botocore's ClientError."""

    def __init__(self):
        self.objects, self.fail = {}, None

    def _error(self, code):
        error = RuntimeError(code)
        error.response = {"Error": {"Code": code}}
        return error

    def put_object(self, Bucket, Key, Body, ContentType, IfNoneMatch):
        if self.fail:
            raise self._error(self.fail)
        if (Bucket, Key) in self.objects:
            raise self._error("PreconditionFailed")
        self.objects[(Bucket, Key)] = Body

    def get_object(self, Bucket, Key):
        if self.fail:
            raise self._error(self.fail)
        if (Bucket, Key) not in self.objects:
            raise self._error("NoSuchKey")
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}


class FakeFiles:
    def __init__(self):
        self.files, self.directories, self.fail = {}, [], None

    def create_directory(self, path):
        self.directories.append(path)

    def upload(self, path, contents, overwrite=None):
        from databricks.sdk.errors import AlreadyExists

        if self.fail:
            raise self.fail
        assert overwrite is False
        if path in self.files:
            raise AlreadyExists("exists")
        self.files[path] = contents.read()

    def download(self, path):
        from databricks.sdk.errors import NotFound

        if self.fail:
            raise self.fail
        if path not in self.files:
            raise NotFound("none")
        return SimpleNamespace(contents=io.BytesIO(self.files[path]))


@pytest.fixture(params=["local", "s3", "uc_volume"])
def store(request, tmp_path):
    return {
        "local": lambda: LocalScorerStore(tmp_path),
        "s3": lambda: S3ScorerStore("s3://bucket/lh/", FakeS3()),
        "uc_volume": lambda: VolumeScorerStore("/Volumes/cat/sch/files", FakeFiles()),
    }[request.param]()


# -------------------------------------------------------------------- stores
def test_every_store_writes_once_and_reads_back(store):
    store.create(KEY, b"one")
    with pytest.raises(ScorerFileExists):
        store.create(KEY, b"two")
    assert store.read(KEY) == b"one"
    with pytest.raises(ScorerFileMissing):
        store.read(scorer_key("agenticplatform", "claim_intake_triage", "polite", 2))


@pytest.mark.parametrize(
    "key",
    [
        "../x",
        "/etc/passwd",
        "a/b/scorers/../../x/v1.yaml",
        "a/b/scorers/Upper/v1.yaml",
        "a/b/scorers/x/v0.yaml",
        "a/b/scorers/x/v1.yaml\n",
    ],
)
def test_no_key_leaves_the_root(store, key):
    for call in (lambda: store.read(key), lambda: store.create(key, b"x")):
        with pytest.raises(ValueError):
            call()


def test_a_vendor_failure_is_one_typed_error(tmp_path):
    from databricks.sdk.errors import PermissionDenied

    s3, files = FakeS3(), FakeFiles()
    s3.fail, files.fail = "AccessDenied", PermissionDenied("no WRITE VOLUME")
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    for broken in (
        S3ScorerStore("s3://bucket", s3),
        VolumeScorerStore("/Volumes/c/s/v", files),
        LocalScorerStore(blocked),
        NoScorerStore(),
    ):
        for method, args in ((broken.create, (KEY, b"x")), (broken.read, (KEY,))):
            with pytest.raises(ScorerStoreUnavailable):
                method(*args)


def test_local_store_leaves_no_temporary_files(tmp_path):
    store = LocalScorerStore(tmp_path)
    store.create(KEY, b"one")
    with pytest.raises(ScorerFileExists):
        store.create(KEY, b"two")
    assert [p.name for p in tmp_path.rglob("*") if p.is_file()] == ["v1.yaml"]


def test_the_profile_chooses_the_store():
    local = build_scorer_store(load_profile("local-postgres", env={}).platform)
    assert isinstance(local, LocalScorerStore) and local.root == PROJECT_ROOT / ".lighthouse" / "scorers"
    assert build_scorer_store(PlatformConfig(catalog="c")).kind == "none"
    s3 = build_scorer_store(PlatformConfig(catalog="c", scorer_store="s3", scorer_root="s3://bucket/p/q"))
    assert (s3.bucket, s3.prefix) == ("bucket", "p/q")
    for kind, root in (
        ("ftp", "x"),
        ("local", None),
        ("s3", "/tmp"),
        ("uc_volume", "/Volumes/only/two"),
        ("uc_volume", "/Volumes/a/b/c/../d"),
    ):
        with pytest.raises(ConfigurationError):
            build_scorer_store(PlatformConfig(catalog="c", scorer_store=kind, scorer_root=root))


@pytest.mark.skipif(
    (PROJECT_ROOT / "RELEASE_NOTES.md").exists(), reason="repository only: the client package has no .gitignore"
)
def test_scorer_files_stay_out_of_git():
    assert ".lighthouse/" in (PROJECT_ROOT / ".gitignore").read_text().split()


# ---------------------------------------------------------------- repository
class Rows:
    """scorer / scorer_version and their named queries."""

    def __init__(self):
        self.tables, self.broken = {"scorer": [], "scorer_version": []}, False

    def scorer(self, scorer_id):
        return lambda: [r for r in self.tables["scorer"] if r["scorer_id"] == scorer_id]

    def scorer_versions(self, scorer_id):
        return lambda: sorted(
            (r for r in self.tables["scorer_version"] if r["scorer_id"] == scorer_id), key=lambda r: -r["version"]
        )

    def scorers(self, org_id, use_case_id):
        def run():
            out = []
            for s in self.tables["scorer"]:
                if (s["org_id"], s["use_case_id"]) == (org_id, use_case_id):
                    versions = self.scorer_versions(s["scorer_id"])()
                    out.append(
                        {
                            **s,
                            "latest_version": versions[0]["version"],
                            "latest_status": versions[0]["status"],
                            "approved_version": max(
                                (v["version"] for v in versions if v["status"] == "approved"), default=None
                            ),
                        }
                    )
            return out

        return run

    def update_scorer_version(self, scorer_id, version, status, changes):
        def run():
            for r in self.tables["scorer_version"]:
                if (r["scorer_id"], r["version"], r["status"]) == (scorer_id, version, status):
                    r.update(changes)

        return run

    def insert_row(self, table, row):
        def run():
            if self.broken:
                raise RuntimeError("database down")
            self.tables[table].append(dict(row))

        return run


@pytest.fixture
def repo(tmp_path):
    rows, run = Rows(), lambda statement: statement()
    repository = ScorerRepository(LocalScorerStore(tmp_path), run, run, lambda: rows, LOG)
    repository.rows, repository.root = rows, tmp_path
    return repository


def _save(repo, content="a", kind="judge", org="agenticplatform", name="polite", **kw):
    return repo.save(org, "intake", name, kind, content, **kw)


def test_each_save_is_a_new_draft_and_old_versions_stay(repo):
    assert [_save(repo, c).version for c in ("one", "two")] == [1, 2]
    assert repo.load("agenticplatform", "intake", "polite", 1) == "one"
    assert {v.status for v in repo.versions("agenticplatform", "intake", "polite")} == {"draft"}
    assert len(repo.rows.tables["scorer"]) == 1


def test_two_people_saving_at_once_get_different_versions(repo):
    LocalScorerStore(repo.root).create(
        scorer_key("agenticplatform", "intake", "polite", 1), b"theirs, not recorded yet"
    )
    assert _save(repo, "mine").version == 2


def test_a_failed_row_never_records_a_version(repo):
    repo.rows.broken = True
    with pytest.raises(RuntimeError):
        _save(repo, "lost")
    repo.rows.broken = False
    assert repo.versions("agenticplatform", "intake", "polite") == []
    assert _save(repo, "kept").version == 2 and repo.load("agenticplatform", "intake", "polite", 2) == "kept"


def test_a_changed_or_missing_file_is_never_used(repo):
    saved = _save(repo, "original")
    (repo.root / saved.storage_key).write_text("tampered")
    with pytest.raises(ScorerFileChanged):
        repo.load("agenticplatform", "intake", "polite", 1)
    (repo.root / saved.storage_key).unlink()
    with pytest.raises(ScorerFileMissing):
        repo.load("agenticplatform", "intake", "polite", 1)


def test_organizations_do_not_share_scorers(repo):
    _save(repo, "ours")
    with pytest.raises(ScorerNotFound):
        repo.load("group-benefits", "intake", "polite", 1)
    assert _save(repo, "theirs", org="group-benefits").version == 1


@pytest.mark.parametrize(
    "change", [{"kind": "python"}, {"content": " "}, {"content": "x" * 70_000}, {"name": "../x"}, {"kind": "rubric"}]
)
def test_refused_before_anything_is_recorded(repo, change):
    _save(repo, "first")
    with pytest.raises(ValueError):
        _save(repo, **change)
    assert len(repo.rows.tables["scorer_version"]) == 1


def test_a_bad_name_is_refused_before_any_query(tmp_path):
    def never(_):
        raise AssertionError("queried")

    repo = ScorerRepository(LocalScorerStore(tmp_path), never, never, Rows, LOG)
    for call in (
        lambda: repo.versions("agenticplatform", "intake", "a:b"),
        lambda: repo.list("agenticplatform", "x:y"),
        lambda: repo.save("agenticplatform", "intake", "a' OR 1=1", "judge", "x"),
    ):
        with pytest.raises(ValueError):
            call()


# ------------------------------------------------------- notices and migration
@pytest.mark.parametrize(
    "error, code",
    [
        (ScorerStoreUnavailable("S3 write failed (AccessDenied)"), "scorer_store_unavailable"),
        (ScorerFileChanged("k"), "scorer_file_damaged"),
        (ScorerFileMissing("k"), "scorer_file_damaged"),
        (ScorerNotFound("k"), "scorer_not_found"),
    ],
)
def test_failures_have_a_notice(error, code):
    assert CATALOG.classify(error).code == code


def test_revision_0013_creates_the_scorer_tables():
    full = SchemaMigrator(PlatformNames("workspace", "dev_"), LOG).offline_sql(target="0013_scorer_versions")
    for table in ("scorer", "scorer_version"):
        assert f"CREATE TABLE IF NOT EXISTS workspace.dev_ai_marketplace.{table} (" in full
