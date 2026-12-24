"""UM3: bulk onboarding of people by CSV (docs/spec-user-org-management.md). Test people use made-up names at example
domains."""

import csv
import io

import pytest

from lighthouse_poc.access.onboarding import (
    MAX_BYTES,
    MAX_ROWS,
    FileRow,
    ImportRateLimited,
    PeopleFile,
    PeopleFileInvalid,
    RowResult,
    UploadLimiter,
    result_csv,
    safe_cell,
    template_csv,
)
from tests.test_access_enforcement import Person, _app

AP, GB = "/api/access/orgs/agenticplatform/people", "/api/access/orgs/group-benefits/people"
HEAD = "email,display_name,roles\r\n"


def _file(*rows, head=HEAD, prefix=b""):
    return prefix + (head + "".join(f"{r}\r\n" for r in rows)).encode()


def _upload(person, base, data, check=True, name="people.csv"):
    return person.client.post(
        f"{base}/import{'?check=1' if check else ''}",
        files={"file": (name, data, "text/csv")},
        headers={"x-lighthouse-csrf": person.client.cookies.get("lh_csrf")},
    )


def _outcomes(response):
    return {r["row"]: (r["outcome"], r["fault"]) for r in response.json()["rows"]}


def _emails(runtime, org):
    rows, _ = runtime.store.people(org, 100, 0, None, None)
    return {p.email for p, _ in rows}


# ------------------------------------------------------------------- the file
def test_the_template_parses_back_with_no_fault():
    app, runtime, _ = _app()
    admin = Person(app, "ap-admin")
    template = admin.get("/api/access/people/template.csv")
    assert template.status_code == 200 and template.headers["content-type"].startswith("text/csv")
    assert "attachment" in template.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(template.text)))
    assert (
        rows[0] == ["email", "display_name", "roles"]
        and len(rows) == 4
        and all("@example.com" in r[0] for r in rows[1:])
    )
    checked = _upload(admin, AP, template.content)
    assert checked.status_code == 200 and checked.json()["summary"] == {
        "rows": 3,
        "add": 3,
        "update": 0,
        "unchanged": 0,
        "faults": 0,
    }


def test_the_template_needs_a_signed_in_person():
    app, _, _ = _app()
    assert Person(app, "ap-admin").client.__class__(app).get("/api/access/people/template.csv").status_code in (
        401,
        403,
    )


def test_a_byte_order_mark_and_windows_line_ends_are_accepted():
    rows = PeopleFile.parse(
        _file("jane@example.com,Jane Doe,viewer", "sam@example.com,Sam Lee,developer;reviewer", prefix=b"\xef\xbb\xbf")
    )
    assert [(r.number, r.email, r.roles) for r in rows] == [
        (2, "jane@example.com", ("viewer",)),
        (3, "sam@example.com", ("developer", "reviewer")),
    ]


def test_columns_may_come_in_any_order_and_quoted_cells_keep_their_commas():
    rows = PeopleFile.parse(b'roles,email,display_name\nviewer,jane@example.com,"Doe, Jane"\n')
    assert rows == [FileRow(2, "jane@example.com", "Doe, Jane", ("viewer",))]


@pytest.mark.parametrize(
    "data, reason",
    [
        (b"", "empty"),
        (HEAD.encode(), "no_rows"),
        (b"mail,name,roles\nx@example.com,X,viewer\n", "header"),
        (b"email,display_name\nx@example.com,X\n", "header"),
        (b"email,display_name,roles,more\nx@example.com,X,viewer,1\n", "header"),
        (b"email,display_name,roles\nx@example.com,X\n", "columns"),
        (b"email,display_name,roles\n\xff\xfe,X,viewer\n", "not_utf8"),
        (b"email,display_name,roles\nx@example.com,X\x00,viewer\n", "binary"),
        (b'email,display_name,roles\nx@example.com,"X,viewer\n', "malformed"),
    ],
)
def test_a_file_that_does_not_follow_the_template_is_refused_whole(data, reason):
    with pytest.raises(PeopleFileInvalid) as raised:
        PeopleFile.parse(data)
    assert raised.value.reason == reason


def test_the_size_and_row_limits():
    with pytest.raises(PeopleFileInvalid) as big:
        PeopleFile.parse(b"x" * (MAX_BYTES + 1))
    assert big.value.reason == "too_large"
    exactly = _file(*(f"p{i}@example.com,P {i},viewer" for i in range(MAX_ROWS)))
    assert len(PeopleFile.parse(exactly)) == MAX_ROWS
    with pytest.raises(PeopleFileInvalid) as many:
        PeopleFile.parse(_file(*(f"p{i}@example.com,P {i},viewer" for i in range(MAX_ROWS + 1))))
    assert many.value.reason == "too_many_rows"


@pytest.mark.parametrize("cell", ["=1+1", "+1", "-1", "@SUM(A1)", "\tx", "\rx"])
@pytest.mark.parametrize("column", [0, 1, 2])
def test_a_cell_a_spreadsheet_would_run_refuses_the_file(cell, column):
    row = ["jane@example.com", "Jane Doe", "viewer"]
    row[column] = cell
    out = io.StringIO()
    csv.writer(out, lineterminator="\r\n").writerow(row)
    with pytest.raises(PeopleFileInvalid) as raised:
        PeopleFile.parse((HEAD + out.getvalue()).encode())
    assert raised.value.reason == "formula" and "Row 2" in str(raised.value)


def test_results_written_back_escape_what_a_spreadsheet_would_run():
    assert [safe_cell(c) for c in ("=1", "+1", "-1", "@a", "\tx", "\rx", "plain", "")] == [
        "'=1",
        "'+1",
        "'-1",
        "'@a",
        "'\tx",
        "'\rx",
        "plain",
        "",
    ]
    text = result_csv([RowResult(2, "=cmd@example.com", "-Jane", "viewer", "fault", "invalid email")])
    cells = list(csv.reader(io.StringIO(text)))[1]
    assert cells[1:4] == ["'=cmd@example.com", "'-Jane", "viewer"] and cells[4] == "not added"


def test_the_template_text_is_made_of_the_roles_it_is_given():
    rows = list(csv.reader(io.StringIO(template_csv(["viewer"]))))
    assert {r[2] for r in rows[1:]} == {"viewer"}


# ----------------------------------------------------------------- the check
def test_every_kind_of_fault_is_named_on_its_row():
    app, runtime, _ = _app()
    Person(app, "gb-developer")  # a person of Benefits Team
    admin = Person(app, "ap-admin")
    data = _file(
        "good@example.com,Good Person,viewer",  # 2
        "not-an-address,Bad Mail,viewer",  # 3
        "name@example.com,Bad <Name>,viewer",  # 4
        "role@example.com,Role Person,wizard",  # 5
        "plat@example.com,Plat Person,superadmin",  # 6
        "plat2@example.com,Plat Two,viewer;auditor",  # 7
        "gb.developer@corp.example,Other Org,viewer",  # 8
        "good@example.com,Good Again,viewer",  # 9
        "none@example.com,No Role,",
    )  # 10
    out = _outcomes(_upload(admin, AP, data))
    assert out[2] == ("add", None)
    assert out[3] == ("fault", "invalid email") and out[4] == ("fault", "invalid name")
    assert (
        out[5] == ("fault", "unknown role")
        and out[6] == ("fault", "platform role")
        and out[7] == ("fault", "platform role")
    )
    assert out[8] == ("fault", "in another organization") and out[9] == ("fault", "duplicate in file")
    assert out[10] == ("fault", "no role")


def test_a_row_that_would_change_the_uploaders_own_roles_is_a_fault():
    app, runtime, _ = _app()
    admin = Person(app, "ap-admin")
    me = admin.get("/api/me").json()["principal"]["email"]
    out = _outcomes(_upload(admin, AP, _file(f"{me},Me Myself,viewer;developer")))
    assert out[2] == ("fault", "would change your own roles")


def test_the_preview_writes_nothing():
    app, runtime, _ = _app()
    admin = Person(app, "ap-admin")
    before, events = _emails(runtime, "agenticplatform"), len(runtime.store.events)
    checked = _upload(admin, AP, _file("jane@example.com,Jane Doe,viewer", "sam@example.com,Sam Lee,developer"))
    assert checked.json()["checked"] is True and checked.json()["summary"]["add"] == 2
    assert _emails(runtime, "agenticplatform") == before and len(runtime.store.events) == events


def test_a_person_who_may_not_manage_people_gets_no_preview():
    app, _, _ = _app()
    developer = Person(app, "gb-developer")
    assert _upload(developer, GB, _file("jane@example.com,Jane Doe,viewer")).status_code == 403


# ------------------------------------------------------------------ the apply
def test_apply_adds_the_rows_without_a_fault_and_skips_the_rest():
    app, runtime, _ = _app()
    admin = Person(app, "ap-admin")
    data = _file(
        "jane@example.com,Jane Doe,developer;reviewer", "bad,Bad Mail,viewer", "sam@example.com,Sam Lee,viewer"
    )
    done = _upload(admin, AP, data, check=False)
    assert done.status_code == 200 and done.json()["checked"] is False
    assert done.json()["summary"] == {"rows": 3, "add": 2, "update": 0, "unchanged": 0, "faults": 1}
    assert [r["applied"] for r in done.json()["rows"]] == ["added", "not added", "added"]
    people = _emails(runtime, "agenticplatform")
    assert {"jane@example.com", "sam@example.com"} <= people and "bad" not in people
    jane = runtime.store.find_by_email_key("jane@example.com")[0]
    assert jane.status == "invited" and jane.home_org_id == "agenticplatform"
    assert sorted(b.role for b in runtime.store.bindings_for(jane.principal_id)) == ["developer", "reviewer"]
    assert "'" not in done.json()["csv"] and "not added,invalid email" in done.json()["csv"]


def test_the_same_file_twice_gives_unchanged_the_second_time():
    app, runtime, _ = _app()
    admin = Person(app, "ap-admin")
    data = _file("jane@example.com,Jane Doe,developer", "sam@example.com,Sam Lee,viewer")
    assert _upload(admin, AP, data, check=False).json()["summary"]["add"] == 2
    again = _upload(admin, AP, data, check=False)
    assert again.json()["summary"] == {"rows": 2, "add": 0, "update": 0, "unchanged": 2, "faults": 0}
    assert {r["applied"] for r in again.json()["rows"]} == {"unchanged"}


def test_a_person_already_in_the_organization_gets_the_extra_roles():
    app, runtime, _ = _app()
    admin = Person(app, "ap-admin")
    _upload(admin, AP, _file("jane@example.com,Jane Doe,viewer"), check=False)
    more = _upload(admin, AP, _file("jane@example.com,Jane Doe,viewer;reviewer"), check=False)
    assert _outcomes(more)[2] == ("update roles", None) and more.json()["rows"][0]["applied"] == "roles added"
    jane = runtime.store.find_by_email_key("jane@example.com")[0]
    assert sorted(b.role for b in runtime.store.bindings_for(jane.principal_id)) == ["reviewer", "viewer"]


def test_a_file_cannot_reach_another_organization_or_give_a_platform_role():
    app, runtime, _ = _app()
    Person(app, "gb-developer")
    gb_before = _emails(runtime, "group-benefits")
    admin = Person(app, "ap-admin")
    refused = _upload(admin, GB, _file("jane@example.com,Jane Doe,viewer"), check=False)  # another org's path
    assert refused.status_code == 404
    done = _upload(
        admin,
        AP,
        _file("gb.developer@corp.example,Other Org,viewer", "root@example.com,Root Person,superadmin"),
        check=False,
    )
    assert done.json()["summary"]["faults"] == 2 and done.json()["summary"]["add"] == 0
    assert _emails(runtime, "group-benefits") == gb_before
    assert runtime.store.find_by_email_key("root@example.com") == []
    assert [
        b
        for p in runtime.store.find_by_email_key("gb.developer@corp.example")
        for b in runtime.store.bindings_for(p.principal_id)
        if b.scope.type.value == "platform"
    ] == []


def test_a_body_cannot_carry_an_organization():
    app, runtime, _ = _app()
    admin = Person(app, "ap-admin")
    response = admin.client.post(
        f"{AP}/import?check=1&org_id=group-benefits",
        files={"file": ("p.csv", _file("a@example.com,A B,viewer"))},
        headers={"x-lighthouse-csrf": admin.client.cookies.get("lh_csrf")},
    )
    assert response.status_code == 200 and response.json()["rows"][0]["outcome"] == "add"  # the query is ignored
    _upload(admin, AP, _file("a@example.com,A B,viewer"), check=False)
    assert runtime.store.find_by_email_key("a@example.com")[0].home_org_id == "agenticplatform"


def test_import_is_not_taken_for_a_persons_id():
    app, _, _ = _app()
    admin = Person(app, "ap-admin")
    assert admin.post(f"{AP}/import", {"display_name": "X", "roles": ["viewer"]}).status_code in (400, 422)


# ----------------------------------------------------- refusals, audit, limits
def test_a_refused_file_is_a_catalogued_notice_and_adds_nothing():
    app, runtime, _ = _app()
    admin = Person(app, "ap-admin")
    before = _emails(runtime, "agenticplatform")
    refused = _upload(admin, AP, _file("=1+1,Jane Doe,viewer"), check=False)
    assert refused.status_code == 400 and refused.json()["detail"]["code"] == "people_file_invalid"
    assert "Row 2" in refused.json()["detail"]["message"] and "Nothing was added" in refused.json()["detail"]["message"]
    assert _emails(runtime, "agenticplatform") == before
    big = _upload(admin, AP, b"x" * (MAX_BYTES + 1000))
    assert big.status_code == 400 and big.json()["detail"]["code"] == "people_file_invalid"
    assert [e["reason"] for e in runtime.store.events if e["action"] == "person.import" and e["outcome"] == "deny"][
        :2
    ] == ["formula", "too_large"]


def test_the_audit_has_one_event_per_person_and_one_for_the_file_with_counts_only():
    app, runtime, _ = _app()
    admin = Person(app, "ap-admin")
    _upload(
        admin,
        AP,
        _file("jane@example.com,Jane Doe,viewer", "sam@example.com,Sam Lee,viewer", "bad,Bad,viewer"),
        check=False,
    )
    events = runtime.store.events
    assert sum(e["action"] == "person.add" and e["outcome"] == "allow" for e in events) == 2
    file_events = [e for e in events if e["action"] == "person.import"]
    assert len(file_events) == 1 and file_events[0]["reason"] == "rows=3 added=2 updated=0 unchanged=0 faults=1"
    assert "example.com" not in repr(file_events) and file_events[0]["target_id"] is None


def test_logs_carry_counts_never_addresses(caplog):
    app, _, _ = _app()
    admin = Person(app, "ap-admin")
    with caplog.at_level("DEBUG"):
        _upload(admin, AP, _file("jane.private@example.com,Jane Private,viewer"), check=False)
    assert "jane.private" not in caplog.text and "Jane Private" not in caplog.text


def test_ten_uploads_an_hour_for_each_administrator():
    app, _, _ = _app()
    admin = Person(app, "ap-admin")
    data = _file("jane@example.com,Jane Doe,viewer")
    assert all(_upload(admin, AP, data).status_code == 200 for _ in range(10))
    limited = _upload(admin, AP, data)
    assert limited.status_code == 429 and limited.json()["detail"]["code"] == "import_rate_limited"
    assert (
        _upload(Person(app, "platform-admin"), AP, data).status_code != 429
    )  # another administrator has their own count


def test_the_limiter_forgets_after_an_hour():
    now = [0.0]
    limiter = UploadLimiter(limit=2, clock=lambda: now[0])
    limiter.hit("p", "check")
    limiter.hit("p", "check")
    with pytest.raises(ImportRateLimited):
        limiter.hit("p", "check")
    limiter.hit("p", "apply")  # the other kind has its own count
    now[0] = 3601.0
    limiter.hit("p", "check")


def test_an_org_admin_gives_no_role_to_a_superadmin_by_file_or_by_hand():
    """UM-D6: people with a platform role are managed by superadmins; adding roles is managing them too."""
    from tests.test_people import AP, Person, _app

    app, _, _ = _app()
    root = Person(app, "platform-admin")
    root.post(
        "/api/access/platform/people",
        {"email": "second.root@example.com", "display_name": "Second", "role": "superadmin"},
    )
    admin = Person(app, "ap-admin")
    assert (
        admin.post(
            AP, {"email": "second.root@example.com", "display_name": "Second", "roles": ["org_admin"]}
        ).status_code
        == 403
    )
    data = b"email,display_name,roles\r\nsecond.root@example.com,Second,org_admin\r\n"
    preview = admin.client.post(
        f"{AP}/import?check=1",
        files={"file": ("p.csv", data, "text/csv")},
        headers={"x-lighthouse-csrf": admin.client.cookies.get("lh_csrf")},
    )
    assert preview.status_code == 200 and preview.json()["rows"][0]["fault"] == "managed by a superadmin"


# ------------------------------------------------------------------ the API stays responsive (X-86)
@pytest.mark.parametrize("check", [True, False])
def test_a_file_is_read_and_applied_off_the_event_loop(monkeypatch, check):
    """Reading rows and writing people block; on the event loop every other request would wait for them."""
    import asyncio

    from lighthouse_poc.access.onboarding import OnboardingPlan

    on_the_loop = {}

    def watched(name, real):
        def call(*args, **kwargs):
            try:
                asyncio.get_running_loop()
                on_the_loop[name] = True
            except RuntimeError:  # a worker thread: free to block
                on_the_loop[name] = False
            return real(*args, **kwargs)

        return call

    app, runtime, _ = _app()
    admin = Person(app, "ap-admin")
    monkeypatch.setattr(PeopleFile, "parse", watched("parse", PeopleFile.parse))
    step = "check" if check else "apply"
    monkeypatch.setattr(OnboardingPlan, step, watched(step, getattr(OnboardingPlan, step)))
    assert _upload(admin, AP, _file("new.person@example.com,New Person,developer"), check=check).status_code == 200
    assert on_the_loop == {"parse": False, step: False}


def test_uploads_at_the_same_moment_do_not_break_the_limit():
    """The route runs in worker threads (X-86): counting one upload is one step."""
    import threading

    now = [0.0]
    inside = []

    def clock():
        inside.append(limiter._lock.locked())
        return now[0]

    limiter = UploadLimiter(limit=3, clock=clock)
    limiter.hit("p", "check")
    assert inside == [True]
    assert isinstance(limiter._lock, type(threading.Lock()))
