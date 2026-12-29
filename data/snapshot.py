"""Export the pipeline output (ops.fault_search) to a local, uncommitted snapshot (ADR 0006).

  python data/snapshot.py --host <rw fqdn> --user <entra admin> export
  python data/snapshot.py --host <rw fqdn> --user <entra admin> import     # exit 3: no usable snapshot, run the pipeline

Export writes data/snapshots/fault_search-<seed digest>.csv.gz and a manifest JSON next to it: row count, seed digest,
model aliases, extension versions, SHA-256 of the file, and the pipeline's watermark (ai.pipelines.last_value).

Import (after `load.py seed` and `migrate.py pipelines`, instead of `load.py run-pipeline`): checks the seed digest and
the file hash, then primes the fresh pipeline's watermark with a one-row run: row-level security on the source shows
pipeline_owner only the newest row, ai.run() processes that one row and sets the watermark to its updated_at, and the
policies are removed (ai.pipelines itself is read-only to us; ADR 0006). The snapshot rows are then upserted into the
sink, one more ai.run() must process 0 rows, and the catch-up cron job is activated.

Holds synthetic data only (no secrets, no personal data). The snapshot for the published seed is committed
(ADR 0011), so a fresh `azd up` primes the pipeline with one row instead of running it over all 1,000.
"""
import argparse
import datetime as dt
import gzip
import hashlib
import json
import pathlib
import sys
import time

from psycopg import sql

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "db"))
import migrate  # noqa: E402

OUT = HERE / "snapshots"
COLS = ["id", "vessel_code", "vessel_class", "engine_model", "severity", "reported_at", "transcript", "source",
        "updated_at", "metadata", "embedding", "component_code", "indexed_at"]


def export(c) -> None:
    digest = c.execute("SELECT digest FROM eval.seed_runs").fetchone()[0]
    n_src, n_sink, n_emb, n_meta = c.execute("""SELECT (SELECT count(*) FROM ops.fault_reports), count(*), count(embedding),
                                                       count(metadata) FROM ops.fault_search""").fetchone()
    if not (n_src == n_sink == n_emb == n_meta):
        raise SystemExit(f"sink incomplete (source {n_src}, sink {n_sink}, embedding {n_emb}, metadata {n_meta}): not exporting")
    OUT.mkdir(exist_ok=True)
    path = OUT / f"fault_search-{digest}.csv.gz"
    with gzip.open(path, "wb") as fh, c.cursor().copy(
            f"COPY (SELECT {', '.join(COLS)} FROM ops.fault_search ORDER BY id) TO STDOUT WITH (FORMAT csv, HEADER)") as cp:
        for chunk in cp:
            fh.write(chunk)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    c.execute("SET ROLE pipeline_owner")
    # The incremental watermark is ai.pipelines.last_value (text), equal to max(source.updated_at) after a run
    # (measured 2026-12-28). The ops._ai_batch_<n>_<m>_watermark table exists only while a run is active.
    watermarks = dict(zip(("pipeline", "last_value", "total_processed"),
                          [str(v) for v in c.execute("SELECT name, last_value, total_processed FROM ai.pipelines "
                                                     "WHERE name = 'fault_pipeline'").fetchone()]))
    watermarks["source_max_updated_at"] = str(c.execute("SELECT max(updated_at) FROM ops.fault_reports").fetchone()[0])
    pipeline = [str(v) for v in c.execute("SELECT * FROM ai.list_pipelines()").fetchone()]
    runs = [[str(v) for v in r] for r in c.execute(
        "SELECT id, status, rows_processed, started_at, completed_at FROM ai.pipeline_runs ORDER BY id").fetchall()]
    c.execute("RESET ROLE")
    versions = dict(c.execute("""SELECT extname, extversion FROM pg_extension
                                  WHERE extname IN ('azure_ai', 'vector', 'pg_diskann', 'pg_durable')""").fetchall())
    manifest = {
        "file": path.name, "sha256": sha, "rows": n_sink, "seed_digest": digest,
        "exported_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "models": {"extract": "default-chat (gpt-5.4)", "embed": "default-embedding (text-embedding-3-small, 1536)"},
        "extensions": versions, "pipeline": pipeline, "pipeline_runs": runs, "watermark": watermarks,
    }
    (OUT / f"fault_search-{digest}.manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"exported {n_sink} rows to {path.relative_to(HERE.parent)} ({path.stat().st_size / 1e6:.1f} MB, sha256 {sha[:12]})")
    print(f"watermark: {json.dumps(watermarks)}")


class NoSnapshot(Exception):
    pass


PRIME_POLICIES = ("snapshot_prime_all_rows", "snapshot_prime_newest_only")


def wait_run(c, pipeline: str, started, timeout_s: int):
    """Poll ai.pipeline_runs for the run started at or after `started` until it ends; return (id, status, rows)."""
    t0, run = time.time(), None
    while time.time() - t0 < timeout_s:
        run = c.execute("""SELECT id, status, rows_processed FROM ai.pipeline_runs
                            WHERE pipeline_name = %s AND started_at >= %s ORDER BY id DESC LIMIT 1""",
                        (pipeline, started)).fetchone()
        if run and run[1] in ("completed", "failed", "cancelled"):
            return run
        time.sleep(2)
    raise SystemExit(f"{pipeline}: run not finished after {timeout_s}s (last seen {run})")


def _rls_off(c, table: sql.Composable) -> None:
    for name in PRIME_POLICIES:
        c.execute(sql.SQL("DROP POLICY IF EXISTS {} ON {}").format(sql.Identifier(name), table))
    c.execute(sql.SQL("ALTER TABLE {} NO FORCE ROW LEVEL SECURITY").format(table))
    c.execute(sql.SQL("ALTER TABLE {} DISABLE ROW LEVEL SECURITY").format(table))


def prime_watermark(c, schema: str, table: str, pipeline: str, timeout_s: int = 600):
    """Set a fresh pipeline's watermark to the source's newest row at the cost of a one-row run.

    Runs as the source table's owner (pipeline_owner). FORCE ROW LEVEL SECURITY with a restrictive SELECT policy shows
    pipeline_owner only the newest row; a permissive policy keeps every row visible to every other role. ai.run() reads
    the source as pipeline_owner, so it processes that one row and the watermark becomes its updated_at (measured
    2026-12-29 on a scratch pipeline). The policies are removed in all cases. Returns the run (id, status, rows).
    """
    t = sql.Identifier(schema, table)
    _rls_off(c, t)  # leftovers from an interrupted import
    newest = c.execute(sql.SQL("SELECT id FROM {} ORDER BY updated_at DESC, id DESC LIMIT 1").format(t)).fetchone()
    if not newest:
        raise SystemExit(f"{schema}.{table} is empty: nothing to prime")
    try:
        c.execute(sql.SQL("ALTER TABLE {} ENABLE ROW LEVEL SECURITY").format(t))
        c.execute(sql.SQL("ALTER TABLE {} FORCE ROW LEVEL SECURITY").format(t))
        c.execute(sql.SQL("CREATE POLICY {} ON {} FOR ALL TO PUBLIC USING (true) WITH CHECK (true)")
                  .format(sql.Identifier(PRIME_POLICIES[0]), t))
        c.execute(sql.SQL("CREATE POLICY {} ON {} AS RESTRICTIVE FOR SELECT TO pipeline_owner USING (id = {})")
                  .format(sql.Identifier(PRIME_POLICIES[1]), t, sql.Literal(newest[0])))
        visible = c.execute(sql.SQL("SELECT count(*) FROM {}").format(t)).fetchone()[0]
        if visible != 1:  # never start a run that could reprocess everything
            raise SystemExit(f"row-level security shows {visible} rows to {c.execute('SELECT current_user').fetchone()[0]}, "
                             "expected 1: not running the pipeline")
        started = c.execute("SELECT now()").fetchone()[0]
        c.execute("SELECT ai.run(%s)", (pipeline,))
        run = wait_run(c, pipeline, started, timeout_s)
    finally:
        _rls_off(c, t)
    return run


def watermark_state(c, schema: str, table: str, pipeline: str) -> tuple[str | None, bool]:
    """(ai.pipelines.last_value, whether it covers the source's max(updated_at))."""
    last = c.execute("SELECT last_value FROM ai.pipelines WHERE name = %s", (pipeline,)).fetchone()[0]
    if last is None:
        return None, False
    covers = c.execute(sql.SQL("SELECT %s::timestamptz >= max(updated_at) FROM {}").format(sql.Identifier(schema, table)),
                       (last,)).fetchone()[0]
    return last, bool(covers)


def load_sink(c, path: pathlib.Path, schema: str, source: str, sink: str) -> int:
    """Upsert the snapshot rows into the sink, after checking each one matches the source by id and transcript."""
    cols = sql.SQL(", ").join(map(sql.Identifier, COLS))
    src, dst = sql.Identifier(schema, source), sql.Identifier(schema, sink)
    with c.transaction():
        c.execute(sql.SQL("CREATE TEMP TABLE snap (LIKE {} INCLUDING DEFAULTS) ON COMMIT DROP").format(dst))
        with gzip.open(path, "rb") as fh, c.cursor().copy(
                sql.SQL("COPY snap ({}) FROM STDIN WITH (FORMAT csv, HEADER)").format(cols)) as cp:
            while chunk := fh.read(1 << 16):
                cp.write(chunk)
        bad = c.execute(sql.SQL("""SELECT count(*) FROM snap s LEFT JOIN {} r USING (id)
                                    WHERE r.id IS NULL OR r.transcript <> s.transcript""").format(src)).fetchone()[0]
        if bad:
            raise SystemExit(f"{bad} snapshot rows don't match the source by id and transcript: not importing")
        update = sql.SQL(", ").join(sql.SQL("{0} = EXCLUDED.{0}").format(sql.Identifier(x)) for x in COLS if x != "id")
        n = c.execute(sql.SQL("INSERT INTO {} ({}) SELECT {} FROM snap ON CONFLICT (id) DO UPDATE SET {}")
                      .format(dst, cols, cols, update)).rowcount
    return n


def import_(c, timeout_s: int = 3600) -> None:
    digest = c.execute("SELECT digest FROM eval.seed_runs").fetchone()[0]
    path, man = OUT / f"fault_search-{digest}.csv.gz", OUT / f"fault_search-{digest}.manifest.json"
    if not (path.exists() and man.exists()):
        raise NoSnapshot(f"no snapshot for seed {digest[:16]}")
    manifest = json.loads(man.read_text(encoding="utf-8"))
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["sha256"]:
        raise NoSnapshot("snapshot file hash does not match its manifest")
    n_src = c.execute("SELECT count(*) FROM ops.fault_reports").fetchone()[0]
    if n_src != manifest["rows"]:
        raise NoSnapshot(f"source has {n_src} rows, snapshot {manifest['rows']}")
    c.execute("SET TimeZone = 'UTC'")
    c.execute("SET ROLE pipeline_owner")
    if not c.execute("SELECT 1 FROM ai.list_pipelines() WHERE name = 'fault_pipeline'").fetchone():
        raise SystemExit("fault_pipeline missing: run `migrate.py pipelines` first")
    c.execute("SELECT cron.alter_job(jobid, active := false) FROM cron.job WHERE jobname = 'fault-pipeline-catchup'")
    t0 = time.time()

    last, covers = watermark_state(c, "ops", "fault_reports", "fault_pipeline")
    if last is None:
        run = prime_watermark(c, "ops", "fault_reports", "fault_pipeline")
        last, covers = watermark_state(c, "ops", "fault_reports", "fault_pipeline")
        print(f"[watermark] primed by run {run[0]} ({run[1]}, {run[2]} row) in {time.time() - t0:.1f}s: last_value {last!r}")
        if run[1] != "completed" or run[2] != 1 or not covers:
            raise SystemExit("priming run did not process exactly one row and cover the source: stopping")
    elif covers:
        print(f"[watermark] already covers the source ({last!r}); not priming")
    else:
        raise NoSnapshot(f"pipeline watermark {last!r} is behind the source: a partial run happened; not importing")

    t1 = time.time()
    n = load_sink(c, path, "ops", "fault_reports", "fault_search")
    print(f"[import] {n} snapshot rows upserted into the sink in {time.time() - t1:.1f}s")

    started = c.execute("SELECT now()").fetchone()[0]
    t2 = time.time()
    c.execute("SELECT ai.run('fault_pipeline')")
    run = wait_run(c, "fault_pipeline", started, timeout_s)
    print(f"[verify] ai.run after import: {run} in {time.time() - t2:.1f}s "
          f"({'watermark honoured' if run[2] == 0 else 'ROWS REPROCESSED: watermark not honoured'})", flush=True)
    emb, meta = c.execute("SELECT count(embedding), count(metadata) FROM ops.fault_search").fetchone()
    if emb >= n_src and meta >= n_src:
        c.execute("SELECT cron.alter_job(jobid, active := true) FROM cron.job WHERE jobname = 'fault-pipeline-catchup'")
        print(f"[import] sink complete ({emb}/{n_src}); catch-up cron job activated; total {time.time() - t0:.0f}s")
    else:
        print(f"[import] sink incomplete (embedding {emb}, metadata {meta}, source {n_src}): cron left inactive")
    c.execute("RESET ROLE")


def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--host", required=True)
    a.add_argument("--user", required=True)
    a.add_argument("cmd", choices=["export", "import"])
    args = a.parse_args()
    c = migrate.connect(args.host, args.user)
    c.autocommit = True
    if args.cmd == "export":
        export(c)
        return 0
    try:
        import_(c)
    except NoSnapshot as e:
        print(f"[import] {e}")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
