"""Dialect-aware migrations and writers (R13 step 6, ADR-021), offline: no database needed.

The real-database proof is tests/test_postgres_platform.py (local Postgres)."""

import logging
from dataclasses import replace

import pytest

from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform.dialect import DatabricksDialect, PostgresDialect, SnowflakeDialect, UnsupportedSql
from lighthouse_poc.platform.migrations import SchemaMigrator, per_dialect, statements_for
from lighthouse_poc.platform.naming import PlatformNames

LOG = logging.getLogger("test")
PG = PostgresDialect()


def test_databricks_runs_revisions_exactly_as_written():
    sql = "CREATE TABLE IF NOT EXISTS {mkt}.t (a STRING) CLUSTER BY (a) TBLPROPERTIES ('x' = 'y')"
    assert statements_for(sql, PlatformNames("w", "p_"), DatabricksDialect()) == [
        "CREATE TABLE IF NOT EXISTS w.p_ai_marketplace.t (a STRING) CLUSTER BY (a) TBLPROPERTIES ('x' = 'y')"
    ]


def test_postgres_table_translation():
    out = PG.ddl("""CREATE TABLE IF NOT EXISTS s.t (
        id STRING NOT NULL COMMENT 'Key, it''s \\'quoted\\'',
        roles ARRAY<STRING> COMMENT 'a | b', emb ARRAY<FLOAT>, score DOUBLE, at TIMESTAMP NOT NULL,
        day DATE GENERATED ALWAYS AS (CAST(at AS DATE)),
        CONSTRAINT t_pk PRIMARY KEY (id)
    ) CLUSTER BY (at, id) COMMENT 'The table' TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")
    create = out[0]
    assert "id TEXT NOT NULL" in create and "roles TEXT[]" in create and "emb REAL[]" in create
    assert "score DOUBLE PRECISION" in create and "at TIMESTAMPTZ NOT NULL" in create
    assert "GENERATED ALWAYS AS (CAST((at AT TIME ZONE 'UTC') AS DATE)) STORED" in create
    assert "CONSTRAINT t_pk PRIMARY KEY (id)" in create and "COMMENT" not in create
    assert "COMMENT ON TABLE s.t IS 'The table'" in out
    assert "COMMENT ON COLUMN s.t.id IS 'Key, it''s ''quoted'''" in out
    assert out[-1] == "CREATE INDEX IF NOT EXISTS t_at_id_idx ON s.t (at, id)"


def test_postgres_views_alters_and_dml():
    view = PG.ddl(
        "CREATE OR REPLACE VIEW s.v COMMENT 'V' AS SELECT percentile_approx(coalesce(a, b), 0.5) AS p, "
        "current_timestamp() AS t FROM s.x"
    )
    assert view[0] == (
        "CREATE OR REPLACE VIEW s.v AS\nSELECT percentile_cont(0.5) WITHIN GROUP "
        "(ORDER BY coalesce(a, b)) AS p, current_timestamp AS t FROM s.x"
    )
    assert view[1] == "COMMENT ON VIEW s.v IS 'V'"
    assert PG.ddl("ALTER TABLE s.t ADD COLUMNS (c STRING COMMENT 'C')") == [
        "ALTER TABLE s.t ADD COLUMN IF NOT EXISTS c TEXT",
        "COMMENT ON COLUMN s.t.c IS 'C'",
    ]
    assert PG.ddl("ALTER TABLE s.t DROP COLUMNS IF EXISTS (c, d)") == [
        "ALTER TABLE s.t DROP COLUMN IF EXISTS c",
        "ALTER TABLE s.t DROP COLUMN IF EXISTS d",
    ]
    assert PG.ddl("CREATE SCHEMA IF NOT EXISTS s COMMENT 'S'") == [
        "CREATE SCHEMA IF NOT EXISTS s",
        "COMMENT ON SCHEMA s IS 'S'",
    ]
    assert PG.ddl("UPDATE s.t SET a = 1 WHERE b IS NULL") == ["UPDATE s.t SET a = 1 WHERE b IS NULL"]


@pytest.mark.parametrize(
    "sql",
    [
        "MERGE INTO s.t USING (SELECT 1) s ON true WHEN MATCHED THEN DELETE",
        "CREATE OR REPLACE VIEW s.v AS SELECT request_tags['x'] FROM system.ai_gateway.usage",
        "CREATE TABLE IF NOT EXISTS s.t (m MAP<STRING, STRING>)",
        "CREATE TABLE IF NOT EXISTS s.t (d DATE GENERATED ALWAYS AS (date_add(x, 1)))",
        "CREATE OR REPLACE FUNCTION s.f() RETURNS STRING RETURN 'x'",
    ],
)
def test_untranslatable_statements_fail_closed(sql):
    with pytest.raises(UnsupportedSql, match="variant|generated|mapping|translation"):
        PG.ddl(sql)


def test_per_dialect_variants():
    names = PlatformNames("w", "")
    stmt = per_dialect(databricks="SELECT 1 FROM {mkt}.a", postgres=None, reason="n/a")
    assert statements_for(stmt, names, DatabricksDialect()) == ["SELECT 1 FROM w.ai_marketplace.a"]
    assert statements_for(stmt, names, PG) == []
    with pytest.raises(ConfigurationError, match="no snowflake variant"):
        statements_for(stmt, names, SnowflakeDialect())


def test_every_revision_renders_for_postgres_without_databricks_constructs():
    sql = SchemaMigrator(PlatformNames("lighthouse", "p_"), LOG, dialect=PG).offline_sql()
    for marker in (
        " STRING",
        "TBLPROPERTIES",
        "CLUSTER BY",
        "percentile_approx",
        "FROM system.",
        "USE CATALOG",
        "lighthouse.p_ai",
    ):
        assert marker not in sql, marker
    assert "-- SKIPPED on postgres: no gateway system table" in sql
    assert "CREATE OR REPLACE FUNCTION p_ai_claims.get_claim_case(case_id TEXT)" in sql


def test_snowflake_migrations_are_refused_clearly():
    with pytest.raises(UnsupportedSql, match="not available for the snowflake dialect"):
        SchemaMigrator(PlatformNames("db", ""), LOG, dialect=SnowflakeDialect()).offline_sql()


def test_writers_per_dialect():
    from lighthouse_poc.platform.app_config import upsert_sql
    from lighthouse_poc.platform.model_catalog import ModelCatalogSync, load_model_catalog
    from lighthouse_poc.platform.pricing import RateCardSync, load_rate_card

    names = PlatformNames("w", "")
    models = load_model_catalog()
    databricks = ModelCatalogSync(names, LOG).statements(models)
    postgres = ModelCatalogSync(names, LOG, PG).statements(models)
    assert databricks[0].startswith("MERGE INTO") and "LEFT ANTI JOIN" in databricks[2]
    assert postgres[0].startswith("UPDATE") and "NOT EXISTS" in postgres[2] and "(VALUES" in postgres[2]
    assert "ARRAY[" in postgres[2] and "current_timestamp()" not in " ".join(postgres)
    rates = load_rate_card(models=models)
    assert len(RateCardSync(names, LOG).statements(rates)) == 1
    delete, merge = RateCardSync(names, LOG, PG).statements(rates)
    assert delete.startswith("DELETE") and "IS DISTINCT FROM" in merge and "NOT MATCHED BY SOURCE" not in merge
    pg_upsert = upsert_sql(names, "app", {"default_model": "small"}, "u", dialect=PG)
    assert "ON CONFLICT (app_name, config_key) DO UPDATE" in pg_upsert
    assert upsert_sql(names, "app", {"default_model": "small"}, "u").startswith("MERGE INTO")


def test_postgres_literals_and_rounding():
    assert PG.literal("it's \\x") == "'it''s \\x'"
    assert DatabricksDialect().literal("it's \\x") == "'it\\'s \\\\x'"
    assert PG.literal(["a", "b"]) == "ARRAY['a', 'b']" and PG.literal([]) == "CAST(ARRAY[] AS TEXT[])"
    assert PG.round("sum(x)", 6) == "round(CAST(sum(x) AS NUMERIC), 6)"
    assert DatabricksDialect().round("sum(x)", 6) == "round(sum(x), 6)"


def test_local_postgres_profile_extends_local(tmp_path):
    from lighthouse_poc.config import load_profile

    profile = load_profile("local-postgres", env={})
    local = load_profile("local", env={})
    assert replace(profile.gateway, admin=local.gateway.admin) == local.gateway and set(profile.models) == set(
        local.models
    )
    assert (profile.gateway.admin.kind, local.gateway.admin.kind) == (
        "kong",
        "none",
    )  # ADR-039: needs the platform tables
    assert (profile.platform.dialect, profile.platform.catalog) == ("postgres", "lighthouse")
    assert profile.platform.database_url.endswith("/lighthouse") and local.platform is None
    (tmp_path / "a.yaml").write_text("extends: missing\n")
    with pytest.raises(ConfigurationError, match="extends unknown profile 'missing'"):
        load_profile("a", env={}, profile_dir=tmp_path)


def test_postgres_engine_needs_the_catalog_database():
    from lighthouse_poc.config import load_profile
    from lighthouse_poc.platform.runtime import warehouse_engine

    profile = load_profile("local-postgres", env={})
    with pytest.raises(ConfigurationError, match="must equal the Postgres database"):
        warehouse_engine(profile, PlatformNames("other", ""), LOG)
    pytest.importorskip("psycopg")  # optional extra; CI may lack it
    engine = warehouse_engine(profile, PlatformNames("lighthouse", ""), LOG)  # lazy: no connection made
    assert engine.dialect.name == "postgresql"


def test_usage_is_recorded_with_any_gateway(monkeypatch):
    from lighthouse_poc.config import load_profile
    from lighthouse_poc.platform.usage_recorder import should_record

    monkeypatch.delenv("LIGHTHOUSE_RECORD_USAGE", raising=False)
    assert should_record(load_profile("local-postgres", env={}))  # Kong gateway, Postgres store
    assert not should_record(load_profile("local", env={}))  # no platform store


def test_applied_revisions_render_the_same_databricks_sql():
    """Revisions 0001-0008 are applied in workspaces: their Databricks SQL must never change (a
    dialect change that alters it is a bug). New revisions do not affect this checksum."""
    import hashlib

    sql = SchemaMigrator(PlatformNames("workspace", "dev_x_"), LOG).offline_sql(target="0008_eval_dataset_snapshot")
    assert (
        hashlib.sha256(sql.encode()).hexdigest() == "ca7d327c775b74cb976dd393b0dd4f6164c0053bdaa1054034ac91fc455f2e2a"
    )
