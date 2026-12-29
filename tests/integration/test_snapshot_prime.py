"""Snapshot import (ADR 0006): a fresh pipeline's watermark is primed by a one-row run under row-level security.

Runs on a scratch schema with its own 5-row source and an embed-only pipeline, so each run of this module costs two
embeddings and touches no demo data. It guards preview behaviour the import depends on: ai.run() reads the source as
pipeline_owner (so RLS applies), the watermark is max(updated_at) of what it read, and rows below it are skipped.
"""
import pytest

import snapshot

SCHEMA, PIPELINE = "wmtest_pytest", "wm_pytest"


def _drop(c):
    c.execute("SET ROLE pipeline_owner")
    if c.execute("SELECT 1 FROM ai.list_pipelines() WHERE name = %s", (PIPELINE,)).fetchone():
        c.execute("SELECT ai.drop_pipeline(%s)", (PIPELINE,))
    c.execute("RESET ROLE")
    c.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")


def _run(c):
    started = c.execute("SELECT now()").fetchone()[0]
    c.execute("SELECT ai.run(%s)", (PIPELINE,))
    return snapshot.wait_run(c, PIPELINE, started, 300)


@pytest.fixture(scope="module")
def scratch(db):
    _drop(db)
    db.execute(f"CREATE SCHEMA {SCHEMA} AUTHORIZATION pipeline_owner")
    db.execute("SET ROLE pipeline_owner")
    db.execute(f"""CREATE TABLE {SCHEMA}.src (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, txt text NOT NULL,
                   updated_at timestamptz NOT NULL DEFAULT clock_timestamp())""")
    db.execute(f"CREATE TABLE {SCHEMA}.dst (id bigint PRIMARY KEY, txt text, updated_at timestamptz, embedding vector(1536))")
    db.execute(f"INSERT INTO {SCHEMA}.src (txt) SELECT 'scratch row ' || g FROM generate_series(1, 5) g")
    db.execute("""SELECT ai.create_pipeline(name => %s,
                    source => ai.table_source(table_name => 'src', incremental_column => 'updated_at', schema_name => %s),
                    steps => ARRAY[ai.embed_step(input => 'txt', model => 'default-embedding', dimensions => 1536)],
                    sink => ai.table_sink(table_name => 'dst', schema_name => %s, on_conflict => ARRAY['id'],
                              on_conflict_action => 'DO UPDATE SET txt = EXCLUDED.txt, updated_at = EXCLUDED.updated_at, embedding = EXCLUDED.embedding'),
                    trigger => 'manual')""", (PIPELINE, SCHEMA, SCHEMA))
    yield db
    db.execute("RESET ROLE")
    _drop(db)


def test_prime_processes_only_the_newest_row(scratch):
    c = scratch
    assert snapshot.watermark_state(c, SCHEMA, "src", PIPELINE) == (None, False)
    run = snapshot.prime_watermark(c, SCHEMA, "src", PIPELINE)
    assert run[1:] == ("completed", 1)
    assert snapshot.watermark_state(c, SCHEMA, "src", PIPELINE)[1] is True
    assert c.execute(f"SELECT array_agg(id) FROM {SCHEMA}.dst").fetchone()[0] == [5]
    # The policies are gone and RLS is off again, for every role.
    assert c.execute(f"""SELECT relrowsecurity, relforcerowsecurity,
                                (SELECT count(*) FROM pg_policy WHERE polrelid = '{SCHEMA}.src'::regclass)
                           FROM pg_class WHERE oid = '{SCHEMA}.src'::regclass""").fetchone() == (False, False, 0)
    assert c.execute(f"SELECT count(*) FROM {SCHEMA}.src").fetchone()[0] == 5


def test_rows_below_the_watermark_are_skipped(scratch):
    assert _run(scratch)[1:] == ("completed", 0)


def test_new_rows_still_flow(scratch):
    c = scratch
    c.execute(f"INSERT INTO {SCHEMA}.src (txt) VALUES ('scratch row 6')")
    assert _run(c)[1:] == ("completed", 1)
    assert c.execute(f"SELECT array_agg(id ORDER BY id) FROM {SCHEMA}.dst").fetchone()[0] == [5, 6]
