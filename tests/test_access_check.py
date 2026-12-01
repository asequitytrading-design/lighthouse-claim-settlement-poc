"""Access check (ADR-024) with a fake SDK client: existing-catalog wording and failure isolation."""
import logging
from types import SimpleNamespace

from lighthouse_poc.platform.access_check import MISSING, OK, UNKNOWN, AccessChecker
from lighthouse_poc.platform.naming import PlatformNames

LOGGER = logging.getLogger("test")
USER = "name@corp.com"


def _grants(*privileges):
    listing = SimpleNamespace(privilege_assignments=[
        SimpleNamespace(privileges=[SimpleNamespace(privilege=p) for p in privileges])])
    return SimpleNamespace(get_effective=lambda securable, name, principal=None: listing)


def _checker(client):
    checker = AccessChecker(client, PlatformNames("workspace"), LOGGER, "lighthouse")
    checker.user = USER
    return checker


def _no_catalog(name):
    raise RuntimeError("catalog not visible")


def test_catalog_not_visible_asks_for_grants_never_create():
    (result,) = _checker(SimpleNamespace(catalogs=SimpleNamespace(get=_no_catalog))).catalog()
    assert result.status == MISSING
    ask = result.ask.lower()
    assert "create catalog" not in ask
    assert "use catalog" in ask and "create schema" in ask and "existing catalog" in ask


def test_catalog_ok_when_use_and_create_schema_granted():
    client = SimpleNamespace(catalogs=SimpleNamespace(get=lambda n: SimpleNamespace(owner="someone-else")),
                             grants=_grants("USE_CATALOG", "CREATE_SCHEMA"))
    (result,) = _checker(client).catalog()
    assert result.status == OK


def test_catalog_missing_create_schema_names_the_grant():
    client = SimpleNamespace(catalogs=SimpleNamespace(get=lambda n: SimpleNamespace(owner="someone-else")),
                             grants=_grants("USE_CATALOG"))
    (result,) = _checker(client).catalog()
    assert result.status == MISSING and "CREATE_SCHEMA" in result.detail
    assert "GRANT CREATE SCHEMA ON CATALOG workspace" in result.ask


def test_failing_check_is_unknown_and_others_run():
    client = SimpleNamespace(current_user=SimpleNamespace(me=lambda: SimpleNamespace(user_name=USER)))
    results = AccessChecker(client, PlatformNames("workspace"), LOGGER, "lighthouse").run()
    assert results[0].area == "identity" and results[0].status == OK
    assert len(results) >= 11                                   # every check reported, none crashed
    assert any(r.status == UNKNOWN for r in results)
    assert USER not in " ".join(r.detail for r in results)       # full address never in details
