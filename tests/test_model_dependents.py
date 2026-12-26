"""Who depends on a model (MM2): every kind found and not found, scope per organization, an unreadable registry, and
the Catalog's retire refusal reading the same rows as the page.

Two use cases throughout, one of them not claims (platform first): a claims copilot and an underwriting intake agent.
"""

import logging
from dataclasses import replace
from types import SimpleNamespace

import pytest

from lighthouse_poc.platform.agent_registry import DEFAULT_AGENT
from lighthouse_poc.platform.model_dependents import (
    AGENT,
    AGENTS,
    CONFIGURATION,
    CONFIGURATIONS,
    DEFAULT,
    FOLLOWS_DEFAULT,
    KNOWLEDGE_INDEX,
    PUBLISHED_PROMPT,
    PUBLISHED_PROMPTS,
    Defaults,
    ModelDependents,
    retire_refusal,
)
from lighthouse_poc.platform.model_admin import why_not_retire

LOG = logging.getLogger("test")
AP, GB = "agenticplatform", "group-benefits"
CLAIMS, UNDERWRITING = "claim_settlement_assistant", "underwriting_intake"
DEFAULTS = Defaults(chat="alt-qwen-next", app="medium", judge="judge", embeddings="embed-default")


def agent(agent_id, model=None, judge="judge", org=None, use_case=CLAIMS, retired=False, name=None):
    return replace(
        DEFAULT_AGENT,
        agent_id=agent_id,
        display_name=name or agent_id.replace("-", " ").title(),
        use_case_id=use_case,
        org_id=org,
        status="retired" if retired else "live",
        owner_principal_id=f"p-{agent_id}",
        owner_team="Team " + agent_id,
        version=replace(DEFAULT_AGENT.version, model_key=model, judge_model_key=judge),
    )


AGENTS_ALL = [
    agent("claims-copilot", "small", org=None),  # Platform Team (unassigned)
    agent("underwriting-intake", "small", org=GB, use_case=UNDERWRITING),
    agent("retired-helper", "small", org=GB, retired=True),
    agent("follower", None, org=GB, use_case=UNDERWRITING),  # no model of its own: follows the app's default
]


def config(config_id, models, judge="judge", org=AP, use_case=CLAIMS):
    return {
        "config_id": config_id,
        "org_id": org,
        "use_case_id": use_case,
        "name": f"Config {config_id}",
        "prompt_name": "p",
        "models": f"[{', '.join(f'{m!r}' for m in models)}]".replace("'", '"'),
        "judge_model": judge,
        "created_by": f"p-{config_id}",
    }


CONFIGS = [config("c1", ["small", "medium"]), config("c2", ["medium"], org=GB, use_case=UNDERWRITING)]
RELEASES = [
    {"agent_id": "claims-copilot", "prompt_name": "claims.copilot", "prompt_version": "4"},
    {"agent_id": "underwriting-intake", "prompt_name": "uw.intake", "prompt_version": "2"},
    {"agent_id": "retired-helper", "prompt_name": "old.helper", "prompt_version": "1"},
]


class Fake:
    """The named queries the service asks for, answered from lists (``fail``: names that raise)."""

    def __init__(self, configs=CONFIGS, releases=RELEASES, fail=(), chunks=0):
        self.configs, self.releases, self.fail, self.asked = configs, releases, set(fail), []
        self.chunks = chunks  # chunks of the knowledge index embedded with the model asked for

    def eval_config_dependents(self):
        return "configs"

    def model_releases(self, key):
        return f"releases:{key}"

    def knowledge_index_uses(self, key):
        return f"knowledge:{key}"

    def query(self, sql):
        self.asked.append(sql)
        name = sql.split(":")[0]
        if name in self.fail:
            raise RuntimeError("warehouse asleep")
        if name == "configs":
            return self.configs
        if name == "knowledge":
            return [{"chunks": self.chunks}]
        return [r for r in self.releases if r["agent_id"] in RELEASE_MODEL.get(sql.split(":")[1], ())]


RELEASE_MODEL = {"small": ("claims-copilot", "underwriting-intake", "retired-helper")}


def service(fake=None, agents=AGENTS_ALL, source="registry", defaults=DEFAULTS):
    fake = fake or Fake()
    return ModelDependents(fake.query, fake, lambda: (agents, {"source": source}), lambda: defaults, LOG)


def kinds(found):
    return sorted((r.kind, r.id, r.used_as) for r in found.rows)


# ------------------------------------------------------------------ each kind, found and not found
def test_agents_configurations_and_published_prompts_of_a_model_are_found():
    found = service().of("small")
    assert found.missing == []
    assert kinds(found) == [
        (AGENT, "claims-copilot", "model"),
        (AGENT, "underwriting-intake", "model"),
        (CONFIGURATION, "c1", "model"),
        (PUBLISHED_PROMPT, "claims.copilot@4", "model"),
        (PUBLISHED_PROMPT, "uw.intake@2", "model"),
    ]
    by_id = {r.id: r for r in found.rows}
    assert (by_id["underwriting-intake"].org_id, by_id["underwriting-intake"].use_case_id) == (GB, UNDERWRITING)
    assert by_id["uw.intake@2"].org_id == GB and by_id["uw.intake@2"].agent_id == "underwriting-intake"
    assert found.counts() == {AGENT: 2, DEFAULT: 0, CONFIGURATION: 1, PUBLISHED_PROMPT: 2}


def test_a_model_nothing_uses_has_no_rows():
    found = service().of("alt-llama")
    assert found.rows == [] and found.missing == []


@pytest.mark.parametrize(
    "key, expected",
    [
        ("alt-qwen-next", [(DEFAULT, "default_chat", "default_chat")]),
        (
            "medium",
            [(CONFIGURATION, "c1", "model"), (CONFIGURATION, "c2", "model"), (DEFAULT, "default_app", "default_app")],
        ),
        ("embed-default", [(DEFAULT, "embeddings", "embeddings")]),
    ],
)
def test_defaults_are_found_per_model(key, expected):
    found = service(agents=[a for a in AGENTS_ALL if a.agent_id != "follower"]).of(key)
    assert kinds(found) == expected


def test_judges_are_listed_and_cannot_be_replaced_by_an_upgrade():
    found = service().of("judge")
    judges = {(r.kind, r.id): r for r in found.rows}
    assert (
        (DEFAULT, "default_judge") in judges and (AGENT, "claims-copilot") in judges and (CONFIGURATION, "c2") in judges
    )
    assert all(not r.replaceable and "judge" in r.note for r in found.rows)
    embeddings = service().of("embed-default").rows[0]
    assert not embeddings.replaceable and "index" in embeddings.note and not embeddings.blocks_retire
    assert all(r.replaceable and r.note is None for r in service().of("small").rows)


def test_a_retired_agent_and_its_release_are_left_out():
    ids = {r.id for r in service().of("small").rows}
    assert "retired-helper" not in ids and "old.helper@1" not in ids


def test_an_agent_without_a_model_follows_a_changed_default():
    before = service().of("alt-qwen-next")
    assert (AGENT, "follower", FOLLOWS_DEFAULT) in kinds(before)
    after = service(defaults=replace(DEFAULTS, chat="small")).of("small")
    assert (AGENT, "follower", FOLLOWS_DEFAULT) in kinds(after)
    assert all(r.id != "follower" for r in service(defaults=replace(DEFAULTS, chat="small")).of("alt-qwen-next").rows)
    follower = next(r for r in after.rows if r.id == "follower")
    assert follower.replaceable and not follower.blocks_retire  # the default's own row stops the retire


# ------------------------------------------------------------------ what could not be read
def test_an_unreadable_registry_is_named_instead_of_showing_fewer_rows():
    fake = Fake()
    found = service(fake, agents=[DEFAULT_AGENT], source="built-in").of("small")
    assert found.missing == [AGENTS, PUBLISHED_PROMPTS]  # the agents say whose a release is: not read without them
    assert [r.kind for r in found.rows] == [CONFIGURATION] and not any(s.startswith("releases") for s in fake.asked)


def test_unreadable_configurations_are_named():
    found = service(Fake(fail={"configs"})).of("small")
    assert found.missing == [CONFIGURATIONS] and {r.kind for r in found.rows} == {AGENT, PUBLISHED_PROMPT}


def test_without_platform_tables_nothing_of_theirs_exists():
    found = ModelDependents(None, None, lambda: (AGENTS_ALL, {"source": "registry"}), lambda: DEFAULTS, LOG).of("small")
    assert found.missing == [] and {r.kind for r in found.rows} == {AGENT}


# ------------------------------------------------------------------ the retire refusal reads the same rows
@pytest.mark.parametrize("key", ["small", "medium", "judge", "alt-qwen-next", "embed-default", "alt-llama"])
def test_the_retire_refusal_and_the_list_agree(key):
    found = service().of(key)
    refusal = retire_refusal(key, found.rows)
    assert (refusal is not None) == any(r.blocks_retire for r in found.rows)
    if not any(r.blocks_retire and r.kind == DEFAULT for r in found.rows):  # a default is said first, alone
        assert all(r.name in refusal for r in found.rows if r.blocks_retire)
    assert why_not_retire(key, DEFAULTS.keys(), AGENTS_ALL) == refusal  # the Catalog's own check


def test_the_refusal_keeps_its_words():
    many = [agent(f"a{i}", "fast") for i in range(5)]
    assert "and 2 more" in why_not_retire("fast", (), many)
    assert why_not_retire("small", ("small",), []) == "small is a default model. Choose another default first."


# ------------------------------------------------------------------ the route: scope, paging, refusal
def _client(monkeypatch, agents=AGENTS_ALL, source="registry", configs=CONFIGS, fail=(), chunks=0):
    from test_access_enforcement import _app as app
    from test_model_admin import SimpleRegistry, _profile

    from lighthouse_poc.platform.queries import queries_for

    application, runtime, _ = app()
    services, (profile, _tables) = application.state.services, _profile()
    services.profile, services._queries = profile, queries_for(profile)
    services.config = replace(services.config, default_model="alt-qwen-next")
    by_model = {"small": [r for r in RELEASES]}

    def read(sql):
        if any(f in sql for f in fail):
            raise RuntimeError("warehouse asleep")
        if "eval_config" in sql:
            return configs
        if "prompt_release" in sql:
            return next((rows for key, rows in by_model.items() if f"'{key}'" in sql), [])
        if "document_chunk" in sql:  # the knowledge index (X-124): built with embed-default only
            return [{"chunks": chunks if "'embed-default'" in sql else 0}]
        return []

    monkeypatch.setattr(services, "sql", SimpleNamespace(read=read, query=lambda sql, ttl=0: read(sql)))
    monkeypatch.setattr(type(services), "agent_registry", SimpleRegistry(agents))
    monkeypatch.setattr(type(services), "fresh_agents", lambda self: (agents, {"source": source}))
    if source != "registry":
        monkeypatch.setattr(
            type(services), "agent_registry", SimpleNamespace(entries=lambda: (agents, {"source": source}))
        )
    for pid in {a.owner_principal_id for a in agents} | {c["created_by"] for c in configs}:
        runtime.store.principals.setdefault(
            pid, SimpleNamespace(display_name=f"Name {pid}", email="hidden@example.org")
        )
    return application


def _person(application, persona, org=None):
    from test_access_enforcement import Person

    return Person(application, persona, org=org)


PATH = "/api/platform/models"


def test_two_organizations_see_only_their_own(monkeypatch):
    application = _client(monkeypatch)
    ap = _person(application, "ap-viewer").get(f"{PATH}/small/dependents").json()
    gb = _person(application, "gb-developer", org=GB).get(f"{PATH}/small/dependents").json()
    seen = lambda body: {r["id"] for r in body["rows"] if not r.get("prompt_hidden")}
    assert seen(ap) == {"claims-copilot", "c1"} and ap["counts"][PUBLISHED_PROMPT] == 1  # not shared: counted, unnamed
    assert seen(gb) == {"underwriting-intake"} and gb["counts"][PUBLISHED_PROMPT] == 1
    assert {r["org_id"] for r in gb["rows"]} == {GB} and gb["by_org"] is None and ap["by_org"] is None
    medium = _person(application, "gb-developer", org=GB).get(f"{PATH}/medium/dependents").json()
    assert {r["id"] for r in medium["rows"]} == {"c2", "default_app"}  # the platform's defaults: everyone sees them


def test_catalog_editors_get_the_count_per_organization(monkeypatch):
    application = _client(monkeypatch)
    body = _person(application, "platform-admin").get(f"{PATH}/small/dependents").json()
    assert {o["org_id"]: o["count"] for o in body["by_org"]} == {AP: 3, GB: 2}


def test_rows_page_on_the_server_and_filter_by_kind(monkeypatch):
    application = _client(monkeypatch)
    viewer = _person(application, "ap-viewer")
    first = viewer.get(f"{PATH}/small/dependents?limit=2&offset=0").json()
    rest = viewer.get(f"{PATH}/small/dependents?limit=2&offset=2").json()
    assert (first["total"], len(first["rows"]), len(rest["rows"])) == (3, 2, 1)
    assert first["counts"] == {AGENT: 1, DEFAULT: 0, CONFIGURATION: 1, PUBLISHED_PROMPT: 1}
    only = viewer.get(f"{PATH}/small/dependents?kind=configuration").json()
    assert [r["kind"] for r in only["rows"]] == [CONFIGURATION] and only["total"] == 1
    assert viewer.get(f"{PATH}/small/dependents?kind=nonsense").status_code == 422
    assert viewer.get(f"{PATH}/small/dependents?limit=500").status_code == 422
    assert viewer.get(f"{PATH}/no-such-model/dependents").status_code == 404


def test_owners_are_names_never_e_mails(monkeypatch):
    application = _client(monkeypatch)
    rows = _person(application, "ap-viewer").get(f"{PATH}/small/dependents").json()["rows"]
    owners = {r["id"]: r["owner"] for r in rows}
    assert owners == {
        "claims-copilot": "Name p-claims-copilot",
        "c1": "Name p-c1",
        "hidden-2": None,  # a prompt not shared with the viewer: no owner either
    }
    assert "@example" not in str(rows) and all("owner_id" not in r for r in rows)


def test_the_page_says_what_it_could_not_read(monkeypatch):
    application = _client(monkeypatch, agents=[DEFAULT_AGENT], source="built-in")
    body = _person(application, "ap-viewer").get(f"{PATH}/small/dependents").json()
    assert body["missing"] == [AGENTS, PUBLISHED_PROMPTS] and [r["kind"] for r in body["rows"]] == [CONFIGURATION]
    admin = _person(application, "platform-admin")
    refused = admin.post(f"{PATH}/alt-llama/retire", {})  # never retired on a partial read
    assert refused.status_code == 503 and refused.json()["detail"]["code"] == "model_retire_unreadable"


def test_the_page_and_the_retire_refusal_agree(monkeypatch):
    application = _client(monkeypatch)
    admin = _person(application, "platform-admin")
    for key in ("small", "judge", "alt-llama"):
        listed = admin.get(f"{PATH}/{key}/dependents").json()
        impact = admin.get(f"{PATH}/{key}/impact").json()
        assert bool(impact["blockers"]) == (listed["blocks_retire"] > 0), key
    gone = admin.get(f"{PATH}/medium/impact").json()
    assert gone["blockers"] and "default" in gone["blockers"][0]


def test_unreadable_configurations_are_said_before_retiring(monkeypatch):
    application = _client(monkeypatch, fail=("eval_config",))
    admin = _person(application, "platform-admin")
    assert admin.get(f"{PATH}/small/dependents").json()["missing"] == [CONFIGURATIONS]
    effects = admin.get(f"{PATH}/alt-llama/impact").json()["effects"]
    assert effects and "could not be read" in effects[0]


def _principal(person) -> str:
    me = person.get("/api/me").json()
    return (me.get("principal") or me)["principal_id"]


def test_a_published_prompt_not_shared_with_the_person_is_counted_but_not_named(monkeypatch):
    """ADR-043: a prompt is seen by its owner, the people it is shared with and prompt.view.all. The row stays (the
    count is honest); its name, version, agent and owner do not reach anyone else."""
    application = _client(monkeypatch)
    store = application.state.services.access_runtime.store
    owner, developer = _person(application, "ap-admin"), _person(application, "ap-developer")
    store.assign_resource("prompt", "claims.copilot", AP, _principal(developer))  # the developer owns it
    shown = lambda person: {r["kind"]: r for r in person.get(f"{PATH}/small/dependents").json()["rows"]}
    mine = shown(developer)[PUBLISHED_PROMPT]
    assert (mine["name"], mine["version"], mine["prompt_hidden"]) == ("claims.copilot", "4", False)
    store.reown_resource("prompt", "claims.copilot", AP, _principal(owner))  # now someone else's, not shared
    for persona in ("ap-developer", "ap-viewer"):
        person = _person(application, persona)
        body = person.get(f"{PATH}/small/dependents").json()
        hidden = next(r for r in body["rows"] if r["kind"] == PUBLISHED_PROMPT)
        assert hidden["prompt_hidden"] and body["counts"][PUBLISHED_PROMPT] == 1, persona
        assert (hidden["name"], hidden["version"], hidden["agent_id"], hidden["owner"]) == ("", None, None, None)
        assert hidden["id"].startswith("hidden-") and "claims.copilot" not in str(body), persona
        assert (hidden["use_case_id"], hidden["org_id"]) == (CLAIMS, AP)
    for persona in ("ap-admin", "ap-reviewer"):  # the owner, and a role that sees every prompt of the organization
        row = shown(_person(application, persona))[PUBLISHED_PROMPT]
        assert (row["name"], row["prompt_hidden"]) == ("claims.copilot", False), persona


def test_unreadable_published_prompts_are_said_before_retiring(monkeypatch):
    application = _client(monkeypatch, fail=("prompt_release",))
    admin = _person(application, "platform-admin")
    assert admin.get(f"{PATH}/small/dependents").json()["missing"] == [PUBLISHED_PROMPTS]
    effects = admin.get(f"{PATH}/alt-llama/impact").json()["effects"]
    assert any("published prompts could not be read" in e for e in effects), effects


# ------------------------------------------------------------------ X-124: the knowledge index's embeddings model
def test_the_embeddings_model_stops_retiring_while_the_knowledge_index_uses_it():
    found = service(Fake(chunks=12)).of("embed-default")
    (row,) = found.rows
    assert row.used_as == "embeddings" and row.blocks_retire and not row.replaceable and found.missing == []
    refusal = retire_refusal("embed-default", found.rows)
    assert "knowledge search uses it" in refusal and "administrator" in refusal and "new index" in refusal
    assert "Choose another default" not in refusal  # set in the environment's profile, not in the app
    assert why_not_retire("embed-default", DEFAULTS.keys(), AGENTS_ALL, "embed-default") == refusal


def test_without_a_knowledge_index_the_embeddings_model_is_listed_but_may_be_retired():
    found = service(Fake(chunks=0)).of("embed-default")
    assert [r.used_as for r in found.rows] == ["embeddings"] and not found.rows[0].blocks_retire
    assert retire_refusal("embed-default", found.rows) is None and found.missing == []
    assert why_not_retire("embed-default", DEFAULTS.keys(), AGENTS_ALL, None) is None


def test_another_embeddings_model_is_not_asked_about_and_may_be_retired():
    fake = Fake(chunks=12)
    found = service(fake).of("embed-other")
    assert found.rows == [] and retire_refusal("embed-other", found.rows) is None
    assert not [q for q in fake.asked if q.startswith("knowledge")]  # only the environment's embeddings model is read
    assert why_not_retire("embed-other", DEFAULTS.keys(), AGENTS_ALL, "embed-default") is None


def test_an_unreadable_knowledge_index_is_named_never_taken_for_no_index():
    found = service(Fake(chunks=12, fail=("knowledge",))).of("embed-default")
    assert KNOWLEDGE_INDEX in found.missing and not found.rows[0].blocks_retire


def test_the_catalog_refuses_to_retire_the_embeddings_model_the_index_uses(monkeypatch):
    admin = _person(_client(monkeypatch, chunks=12), "platform-admin")
    refused = admin.post(f"{PATH}/embed-default/retire", {})
    assert refused.status_code == 409 and "knowledge search uses it" in refused.json()["detail"]
    impact = admin.get(f"{PATH}/embed-default/impact").json()
    assert impact["blockers"] and "knowledge index" in impact["blockers"][0]
    listed = admin.get(f"{PATH}/embed-default/dependents").json()
    assert listed["blocks_retire"] == 1 and listed["rows"][0]["blocks_retire"]
    note = {m["key"]: m["retire_note"] for m in admin.get(PATH).json()["models"]}
    assert "knowledge search" in (note["embed-default"] or "")


def test_the_catalog_lets_the_embeddings_model_go_without_a_knowledge_index(monkeypatch):
    admin = _person(_client(monkeypatch, chunks=0), "platform-admin")
    assert admin.get(f"{PATH}/embed-default/impact").json()["blockers"] == []
    assert admin.get(f"{PATH}/embed-default/dependents").json()["blocks_retire"] == 0
    assert {m["key"]: m["retire_note"] for m in admin.get(PATH).json()["models"]}["embed-default"] is None


def test_the_catalog_does_not_retire_the_embeddings_model_when_the_index_cannot_be_read(monkeypatch):
    admin = _person(_client(monkeypatch, chunks=12, fail=("document_chunk",)), "platform-admin")
    refused = admin.post(f"{PATH}/embed-default/retire", {})
    assert refused.status_code == 503 and "warehouse asleep" not in refused.text
    assert refused.json()["detail"]["code"] == "model_retire_unreadable" and refused.json()["detail"]["retryable"]
    assert admin.get(f"{PATH}/embed-default/impact").status_code == 503
    assert admin.get(f"{PATH}/alt-llama/impact").json()["blockers"] == []  # other models are not held up


@pytest.mark.parametrize("dialect", ["databricks", "postgres"])
def test_the_knowledge_index_query_in_both_dialects(dialect):
    from test_model_admin import _profile

    from lighthouse_poc.platform.dialect import DatabricksDialect, PostgresDialect
    from lighthouse_poc.platform.queries import PlatformQueries, queries_for

    d = DatabricksDialect() if dialect == "databricks" else PostgresDialect()
    sql = PlatformQueries("c.obs", "c.mkt", d, kn="c.kn").knowledge_index_uses("o'neil-embed")
    assert sql.startswith("SELECT COUNT(*) AS chunks FROM c.kn.document_chunk WHERE")
    assert d.literal("o'neil-embed") in sql
    with pytest.raises(ValueError):
        PlatformQueries("c.obs", "c.mkt", d).knowledge_index_uses("embed-default")  # no schema named: never guessed
    assert queries_for(_profile()[0]).kn.endswith("ai_knowledge")
