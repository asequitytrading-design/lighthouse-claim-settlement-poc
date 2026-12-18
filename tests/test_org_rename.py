"""UM1: organization names are unique across the platform; renaming; Platform Team is locked (UM-D4, UM-D5)."""
import pytest

from lighthouse_poc.access.errors import AccessError
from lighthouse_poc.access.memory_store import MemoryAccessStore
from lighthouse_poc.access.names import OrgNameInvalid, OrgNameTaken, org_name_key, validate_org_name
from tests.test_access_enforcement import Person, _app


@pytest.mark.parametrize("a, b", [
    ("Benefits Team", "benefits team"),
    ("Benefits Team", "  Benefits   Team  "),
    ("Benefits Team", "ＢＥＮＥＦＩＴＳ　Ｔｅａｍ"),           # full-width letters and space fold to plain ones
    ("Straße", "STRASSE"),                                  # case folding, not only lower()
])
def test_name_key_folds_case_spaces_and_width(a, b):
    assert org_name_key(a) == org_name_key(b)


@pytest.mark.parametrize("name", ["", " ", "A", "x" * 61, "Bad<script>", "Tab\there", "Bidi‮Name", "Zero​Width",
                                  "-leading", "emoji 😀", "semi;colon"])
def test_invalid_names_are_refused(name):
    with pytest.raises(OrgNameInvalid):
        validate_org_name(name)


@pytest.mark.parametrize("name", ["Dental", "Group Benefits (EU)", "R&D, Life - Claims", "O'Neil Co.", "Équipe Santé", "Team 7"])
def test_valid_names_are_kept_clean(name):
    assert validate_org_name("  " + name.replace(" ", "  ") + " ") == name


def test_store_refuses_a_taken_name_in_any_spelling_on_create_and_rename():
    store = MemoryAccessStore()
    store.create_org("dental", "Dental", "system")
    with pytest.raises(OrgNameTaken):
        store.create_org("dental-2", "  DENTAL ", "system")
    store.create_org("vision", "Vision", "system")
    with pytest.raises(OrgNameTaken):
        store.rename_org("vision", "dental")
    store.rename_org("vision", "VISION  care")                 # its own key may change; a free name is fine
    assert store.require_org("vision").name == "VISION care"
    store.rename_org("vision", "vision CARE")                  # a spelling of its own name is not "taken"


def test_org_admin_renames_their_own_org_and_the_audit_keeps_ids_only():
    app, store, _ = _app()
    admin = Person(app, "gb-admin", org="group-benefits")
    done = admin.post("/api/access/orgs/group-benefits/name", {"name": "Benefits Services"})
    assert done.status_code == 200 and done.json()["name"] == "Benefits Services" and done.json()["org_id"] == "group-benefits"
    events = admin.get("/api/access/audit?limit=50&org_id=group-benefits").json()
    text = str(events)
    assert "org.rename" in text and "Benefits Services" not in text


def test_org_admin_cannot_rename_another_org_or_platform_team():
    app, _, _ = _app()
    admin = Person(app, "gb-admin", org="group-benefits")
    other = admin.post("/api/access/orgs/agenticplatform/name", {"name": "Mine now"})
    assert other.status_code == 404 and other.json()["detail"]["code"] == "org_not_found"   # no hint that it exists
    ap = Person(app, "ap-admin")
    locked = ap.post("/api/access/orgs/agenticplatform/name", {"name": "Renamed"})
    assert locked.status_code == 409 and locked.json()["detail"]["code"] == "default_org_locked"


def test_superadmin_renames_any_org_but_not_platform_team():
    app, _, _ = _app()
    root = Person(app, "platform-admin")
    assert root.post("/api/access/orgs/group-benefits/name", {"name": "Benefits Plus"}).status_code == 200
    locked = root.post("/api/access/orgs/agenticplatform/name", {"name": "Core"})
    assert locked.status_code == 409 and locked.json()["detail"]["code"] == "default_org_locked"
    suspend = root.post("/api/access/orgs/agenticplatform/status", {"status": "suspended"})
    assert suspend.status_code == 409 and suspend.json()["detail"]["code"] == "default_org_locked"


def test_a_taken_or_invalid_name_gets_the_catalogued_notice():
    app, _, _ = _app()
    root = Person(app, "platform-admin")
    taken = root.post("/api/access/orgs/group-benefits/name", {"name": "  PLATFORM   team "})
    assert taken.status_code == 409 and taken.json()["detail"]["code"] == "org_name_taken"
    invalid = root.post("/api/access/orgs/group-benefits/name", {"name": "<b>x</b>"})
    assert invalid.status_code == 400 and invalid.json()["detail"]["code"] == "org_name_invalid"
    created = root.post("/api/access/orgs", {"org_id": "dental2", "name": "platform team"})
    assert created.status_code == 409 and created.json()["detail"]["code"] == "org_name_taken"
    extra = root.post("/api/access/orgs/group-benefits/name", {"name": "Fine Name", "org_id": "agenticplatform"})
    assert extra.status_code == 422                                                         # extra fields are forbidden


def test_viewer_and_developer_cannot_rename():
    app, _, _ = _app()
    for persona in ("ap-viewer", "ap-developer"):
        refused = Person(app, persona).post("/api/access/orgs/agenticplatform/name", {"name": "Something Else"})
        assert refused.status_code == 403 and refused.json()["detail"]["code"] == "action_not_permitted"


def test_store_error_types_are_access_errors():
    assert issubclass(OrgNameTaken, AccessError) and issubclass(OrgNameInvalid, AccessError)
