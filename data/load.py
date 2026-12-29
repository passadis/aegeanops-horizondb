"""Load the deterministic seed into HorizonDB and drive the initial pipeline run. Entra token, no passwords.

  python data/load.py --host <rw fqdn> --user <admin> seed       # reference data + 1,000 reports + truth + graph
  python data/load.py --host ... --user ... run-pipeline          # one ai.run() for the initial load, then wait
  python data/load.py --host ... --user ... intake [n]            # n live inserts through ops.submit_fault_report
  python data/load.py --host ... --user ... stats                 # counts, extraction accuracy vs ground truth

Order: migrate migrations -> seed -> migrate pipelines -> run-pipeline -> migrate post_seed.
The seed is inserted before the pipeline exists, so on_change starts no runs; the single explicit ai.run()
processes exactly the seeded rows (cap: 1,000, approved 2026-12-28).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import pathlib
import random
import statistics
import sys
import time

import psycopg

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "db"))
import aegean_seed  # noqa: E402
from migrate import connect  # noqa: E402

MAX_PIPELINE_ROWS = 1000  # cost guard: at most 1,000 rows through the model pipeline per load
RESULTS = HERE.parent / "bench" / "results"


def seed(c: psycopg.Connection) -> None:
    s = aegean_seed.generate()
    digest = s.digest()
    if len(s.reports) > MAX_PIPELINE_ROWS:
        raise SystemExit(f"{len(s.reports)} reports exceeds the approved cap of {MAX_PIPELINE_ROWS}")
    prior = c.execute("SELECT digest FROM eval.seed_runs").fetchall()
    if prior:
        if prior[0][0] == digest:
            print(f"seed {digest[:16]} already loaded; rebuilding graph only")
            graph(c)
            return
        raise SystemExit(f"a different seed ({prior[0][0][:16]}) is already loaded; refusing to mix data")

    t0 = time.perf_counter()
    with c.transaction():
        c.execute("SET LOCAL ROLE ops_owner")
        cur = c.cursor()
        cur.executemany("INSERT INTO ops.suppliers VALUES (%s, %s, %s)", [(x.supplier_code, x.name, x.lead_time_days) for x in s.suppliers])
        cur.executemany("INSERT INTO ops.vessels VALUES (%s, %s, %s, %s)", [(v.vessel_code, v.name, v.vessel_class, v.engine_model) for v in s.vessels])
        cur.executemany("INSERT INTO ops.components VALUES (%s, %s, %s)", [(x.component_code, x.name, x.system) for x in s.components])
        cur.executemany("INSERT INTO ops.parts VALUES (%s, %s, %s, %s)", [(p.part_no, p.description, p.supplier_code, p.unit_cost) for p in s.parts])
        cur.executemany("INSERT INTO ops.component_parts VALUES (%s, %s)", s.component_parts)
        cur.executemany("INSERT INTO ops.part_substitutes VALUES (%s, %s)", s.substitutes)
        cur.executemany("INSERT INTO ops.inventory (part_no, depot, qty_on_hand) VALUES (%s, %s, %s)", [(x.part_no, x.depot, x.qty_on_hand) for x in s.stock])
        c.execute("RESET ROLE")

        c.execute("SET LOCAL ROLE pipeline_owner")
        ids = []
        cur.executemany(
            "INSERT INTO ops.fault_reports (vessel_code, vessel_class, engine_model, severity, reported_at, transcript, source) "
            "VALUES (%s, %s, %s, %s, %s, %s, 'seed') RETURNING id",
            [(r.vessel_code, r.vessel_class, r.engine_model, r.severity, r.reported_at, r.transcript) for r in s.reports],
            returning=True)
        while True:
            ids.append(cur.fetchone()[0])
            if not cur.nextset():
                break
        c.execute("RESET ROLE")

        c.execute("SET LOCAL ROLE ops_owner")
        cur.executemany("INSERT INTO eval.fault_truth VALUES (%s, %s, %s, %s)",
                        [(fid, t.component_code, t.error_code, list(t.part_numbers)) for fid, t in zip(ids, s.truth)])
        c.execute("INSERT INTO eval.seed_runs (digest, seed, n_reports) VALUES (%s, %s, %s)", (digest, aegean_seed.SEED, len(s.reports)))
        c.execute("RESET ROLE")
    print(f"seed {digest[:16]}: {len(s.suppliers)} suppliers, {len(s.vessels)} vessels, {len(s.components)} components, "
          f"{len(s.parts)} parts, {len(s.stock)} stock rows, {len(ids)} reports in {time.perf_counter() - t0:.1f}s")
    graph(c)


def _cypher(c: psycopg.Connection, query: str, params: dict) -> None:
    # The third argument must be a bound parameter (AGE); psycopg sends str as an untyped server-side parameter.
    c.execute(f"SELECT * FROM ag_catalog.cypher('parts_graph', $q$ {query} $q$, %s) AS (v ag_catalog.agtype)",
              (json.dumps(params),))


def graph(c: psycopg.Connection) -> None:
    """Rebuild parts_graph from the relational tables, deterministically (no LLM involved)."""
    t0 = time.perf_counter()
    def rows(q: str) -> list[dict]:
        cur = c.execute(q)
        names = [d.name for d in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]

    with c.transaction():
        c.execute('SET LOCAL search_path = ag_catalog, "$user", public')
        c.execute("SELECT * FROM ag_catalog.cypher('parts_graph', $q$ MATCH (n) DETACH DELETE n $q$) AS (v ag_catalog.agtype)")
        _cypher(c, "UNWIND $rows AS r CREATE (:Component {code: r.component_code, name: r.name, system: r.system})",
                {"rows": rows("SELECT component_code, name, system FROM ops.components ORDER BY 1")})
        _cypher(c, "UNWIND $rows AS r CREATE (:Part {part_no: r.part_no, description: r.description})",
                {"rows": rows("SELECT part_no, description FROM ops.parts ORDER BY 1")})
        _cypher(c, "UNWIND $rows AS r CREATE (:Supplier {code: r.supplier_code, name: r.name, lead_time_days: r.lead_time_days})",
                {"rows": rows("SELECT supplier_code, name, lead_time_days FROM ops.suppliers ORDER BY 1")})
        _cypher(c, "UNWIND $rows AS r MATCH (c:Component {code: r.component_code}), (p:Part {part_no: r.part_no}) CREATE (c)-[:USES]->(p)",
                {"rows": rows("SELECT component_code, part_no FROM ops.component_parts ORDER BY 1, 2")})
        _cypher(c, "UNWIND $rows AS r MATCH (a:Part {part_no: r.part_no}), (b:Part {part_no: r.substitute_part_no}) CREATE (a)-[:SUBSTITUTED_BY]->(b)",
                {"rows": rows("SELECT part_no, substitute_part_no FROM ops.part_substitutes ORDER BY 1, 2")})
        _cypher(c, "UNWIND $rows AS r MATCH (p:Part {part_no: r.part_no}), (s:Supplier {code: r.supplier_code}) CREATE (p)-[:SUPPLIED_BY]->(s)",
                {"rows": rows("SELECT part_no, supplier_code FROM ops.parts ORDER BY 1")})
    print(f"graph rebuilt in {time.perf_counter() - t0:.1f}s")


def owner(c: psycopg.Connection) -> None:
    c.execute("SET ROLE pipeline_owner")  # pipelines are visible only to their owner; ai.run() rejects superusers


def run_pipeline(c: psycopg.Connection, timeout_s: int = 3600) -> None:
    n = c.execute("SELECT count(*) FROM ops.fault_reports").fetchone()[0]
    if n > MAX_PIPELINE_ROWS:
        raise SystemExit(f"{n} source rows exceeds the approved cap of {MAX_PIPELINE_ROWS}")
    owner(c)
    # The catch-up job must not start a second run alongside this one (it is created inactive; make sure).
    c.execute("SELECT cron.alter_job(jobid, active := false) FROM cron.job WHERE jobname = 'fault-pipeline-catchup'")
    t0 = time.time()
    started = c.execute("SELECT now()").fetchone()[0]  # server clock: the laptop clock may run ahead
    c.execute("SELECT ai.run('fault_pipeline')")
    print(f"ai.run() returned after {time.time() - t0:.1f}s; source rows {n}")
    last = -1
    while time.time() - t0 < timeout_s:
        emb, meta = c.execute("SELECT count(embedding), count(metadata) FROM ops.fault_search").fetchone()
        if (emb, meta) != last:
            print(f"  t+{time.time() - t0:6.0f}s sink embedding={emb} metadata={meta}")
            last = (emb, meta)
        if emb >= n and meta >= n:
            break
        time.sleep(15)
    elapsed = time.time() - t0
    runs = c.execute("""SELECT status, count(*), sum(rows_processed), min(started_at), max(completed_at)
                          FROM ai.pipeline_runs WHERE pipeline_name = 'fault_pipeline' AND started_at >= %s
                         GROUP BY status ORDER BY status""", (started,)).fetchall()
    print(f"done in {elapsed:.0f}s; runs since start: {runs}")
    if emb >= n and meta >= n:
        c.execute("SELECT cron.alter_job(jobid, active := true) FROM cron.job WHERE jobname = 'fault-pipeline-catchup'")
        print("catch-up cron job activated")
    else:
        print("sink incomplete: catch-up cron job left inactive")
    c.execute("RESET ROLE")


def intake(c: psycopg.Connection, n: int = 5) -> None:
    """Live path: api_writer-equivalent call to the typed intake, then wait for the sink row. Seeded RNG text."""
    rng = random.Random(aegean_seed.SEED + 1)
    vessels = [r[0] for r in c.execute("SELECT vessel_code FROM ops.vessels ORDER BY 1").fetchall()]
    lat = []
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"intake-latency-{dt.date.today().isoformat()}.csv"
    with out.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["n", "fault_id", "latency_s", "pg_version", "azure_ai", "sku", "date"])
        ver = c.execute("SELECT current_setting('server_version'), (SELECT extversion FROM pg_extension WHERE extname='azure_ai')").fetchone()
        for i in range(n):
            text = (f"Duty engineer here. The ballast pump number one motor is hot to the touch again, "
                    f"thermal trip twice tonight. Alarm BALL-M2. Check {rng.choice(['BP-3020', 'stock'])}.")
            c.execute("SET ROLE pipeline_owner")  # stands in for api_writer until the API identity is mapped (M4)
            t0 = time.perf_counter()
            fid = c.execute("SELECT ops.submit_fault_report(%s, %s, %s)", (rng.choice(vessels), "medium", text)).fetchone()[0]
            while True:
                ok = c.execute("SELECT embedding IS NOT NULL AND metadata IS NOT NULL FROM ops.fault_search WHERE id = %s", (fid,)).fetchone()
                if ok and ok[0]:
                    break
                if time.perf_counter() - t0 > 120:
                    break
                time.sleep(0.25)
            d = time.perf_counter() - t0
            c.execute("RESET ROLE")
            lat.append(d)
            w.writerow([i + 1, fid, f"{d:.3f}", ver[0], ver[1], "1 node x 2 vCores, Sweden Central", dt.date.today().isoformat()])
            print(f"  intake {i + 1}/{n}: fault {fid} searchable after {d:.2f}s")
            time.sleep(10)
    print(f"intake n={n} p50={statistics.median(lat):.2f}s max={max(lat):.2f}s -> {out.relative_to(HERE.parent)}")


def stats(c: psycopg.Connection) -> None:
    q = lambda s: c.execute(s).fetchall()  # noqa: E731
    print("source/sink:", q("""SELECT (SELECT count(*) FROM ops.fault_reports), count(*), count(embedding), count(metadata),
                                       count(component), count(component_code), count(error_code) FROM ops.fault_search"""))
    print("extraction vs ground truth (seed rows):", q("""
        SELECT count(*) AS n,
               round(avg((s.component_code = t.component_code)::int), 4) AS component_exact,
               round(avg((coalesce(s.error_code, '') = t.error_code)::int), 4) AS error_code_exact,
               round(avg((s.component_code IS NULL)::int), 4) AS component_unlinked
          FROM eval.fault_truth t JOIN ops.fault_search s ON s.id = t.fault_id"""))
    print("unlinked component names (top 10):", q("""
        SELECT component, count(*) FROM ops.fault_search WHERE component_code IS NULL GROUP BY 1 ORDER BY 2 DESC LIMIT 10"""))
    print("component confusions (top 10):", q("""
        SELECT t.component_code AS truth, s.component_code AS got, count(*) FROM eval.fault_truth t
          JOIN ops.fault_search s ON s.id = t.fault_id
         WHERE s.component_code IS DISTINCT FROM t.component_code GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 10"""))
    print("error_code misses (top 10):", q("""
        SELECT t.error_code AS truth, s.error_code AS got, count(*) FROM eval.fault_truth t
          JOIN ops.fault_search s ON s.id = t.fault_id
         WHERE coalesce(s.error_code, '') <> t.error_code GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 10"""))
    print("table sizes:", q("""SELECT relname, pg_size_pretty(pg_total_relation_size(c.oid)) FROM pg_class c
                               JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'ops' AND relkind = 'r'
                               AND relname IN ('fault_reports', 'fault_search') ORDER BY 1"""))


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--host", required=True)
    p.add_argument("--user", required=True)
    p.add_argument("cmd", choices=["seed", "graph", "run-pipeline", "intake", "stats"])
    p.add_argument("n", nargs="?", type=int, default=5)
    a = p.parse_args()
    with connect(a.host, a.user) as c:
        c.autocommit = True
        {"seed": seed, "graph": graph, "run-pipeline": run_pipeline, "stats": stats,
         "intake": lambda conn: intake(conn, a.n)}[a.cmd](c)
    return 0


if __name__ == "__main__":
    sys.exit(main())
