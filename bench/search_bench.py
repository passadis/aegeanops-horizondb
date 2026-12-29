"""Milestone 3 search benchmark on HorizonDB: DiskANN vs exact, BM25 vs ILIKE, hybrid vs single rankers.

Reproducible: fixed seed, fixed query list, raw CSV with versions, SKU, settings and date in bench/results/.
Published whatever the outcome, including where HorizonDB loses: fixed seed, raw CSV, stated limitations.

  python bench/search_bench.py --host <rw fqdn> --user <entra admin>

Parts:
  ann     100 stored report embeddings as queries (no model calls): DiskANN (strict_order) vs exact scan,
          latency per query and recall@10 against exact.
  code    every distinct error code in the ground truth: BM25 top-N vs ILIKE '%code%' (seq scan) vs btree on the
          extracted error_code column; latency and whether every report with that code is found.
  hybrid  32 hand-written paraphrased queries, 2 per component, written to avoid the seed's own wording:
          ai.embed once per query (timed), then BM25-only, vector-only and hybrid RRF (ops.search_faults with the
          precomputed vector) on the same vector; precision@10 by ground-truth component, and latency.
  rerank  the same 32 queries and vectors: hybrid RRF top 10 vs hybrid + ai.rank (default-reranker,
          Cohere-rerank-v4.0-fast) over the fused top 30 (migrations 0018, 0020); precision@5 and @10, client
          latency. Paced 20 s apart and retried on 429 (the managed reranker's limit), so it takes ~15 minutes.

  python bench/search_bench.py --host ... --user ... --parts rerank    # raw: results/search-<date>-rerank.csv

Limitations (also in bench/README.md): 1,000 synthetic, template-generated reports; one 2-vCore node; client on a
laptop far from Sweden Central (latency is measured server-side with clock_timestamp() where stated, else
client-side and includes the network); precision is judged by component only.
"""
import argparse
import csv
import datetime as dt
import pathlib
import random
import statistics
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "db"))
sys.path.insert(0, str(HERE.parent / "data"))
import aegean_seed  # noqa: E402
import migrate  # noqa: E402

RESULTS = HERE / "results"
K = 10

# (component_code, query): paraphrases, not the generator's symptom phrases.
QUERIES = [
    ("BT", "the front side thruster leaks hydraulic fluid"), ("BT", "bow propeller ignores the bridge"),
    ("ME-TC", "turbo makes surging noises under heavy load"), ("ME-TC", "oil around the turbocharger casing"),
    ("ME-FI", "one cylinder much hotter exhaust than the rest"), ("ME-FI", "dark smoke from the funnel, bad spray from injector"),
    ("ME-CW", "engine coolant temperature keeps rising"), ("ME-CW", "water leaking from the engine coolant pump"),
    ("GEN", "generator bearing getting hot"), ("GEN", "electrical output of the generator unstable"),
    ("STB", "fin will not fold back into the hull"), ("STB", "stabiliser position sensor gives strange readings"),
    ("RMP", "car ramp drops very slowly"), ("RMP", "ramp latches fail to lock"),
    ("STG", "rudder is not answering the helm properly when we turn"), ("STG", "rudder position indicator wrong"),
    ("SEP", "purifier is not ejecting sludge"), ("SEP", "fuel cleaning centrifuge shaking"),
    ("STP", "sewage plant fan keeps cutting out"), ("STP", "black water treatment blower trips"),
    ("HVAC", "cabins not getting cool, chiller cycling"), ("HVAC", "belt squeal from the ventilation fan"),
    ("FWG", "drinking water maker producing salty water"), ("FWG", "evaporator output fails the salt test"),
    ("FIRE", "no pressure in the fire main when the pump runs"), ("FIRE", "fire fighting pump weak"),
    ("BALL", "ballast pump motor too hot"), ("BALL", "ballast motor overheating and tripping"),
    ("AIR", "compressor for engine starting air knocks"), ("AIR", "air receivers take ages to fill"),
    ("SHAFT", "sea water seeping in where the propeller shaft leaves the hull"), ("SHAFT", "oil film behind the stern near the shaft"),
]


def meta(c):
    v = c.execute("""SELECT current_setting('server_version'),
                            (SELECT extversion FROM pg_extension WHERE extname = 'azure_ai'),
                            (SELECT extversion FROM pg_extension WHERE extname = 'pg_diskann'),
                            (SELECT extversion FROM pg_extension WHERE extname = 'pg_textsearch'),
                            (SELECT extversion FROM pg_extension WHERE extname = 'vector')""").fetchone()
    return {"pg": v[0], "azure_ai": v[1], "pg_diskann": v[2], "pg_textsearch": v[3], "vector": v[4],
            "sku": "1 node x 2 vCores, Intel, Sweden Central", "date": dt.date.today().isoformat(), "seed": aegean_seed.SEED}


def timed(c, sql, params=()):
    t0 = time.perf_counter()
    rows = c.execute(sql, params).fetchall()
    return rows, (time.perf_counter() - t0) * 1000


def server_ms(c, sql, params=()):
    """Server-side execution time (EXPLAIN ANALYZE), without the laptop-to-region network. It re-executes the
    statement, so it is never given a statement that calls a model (the reranked search in particular)."""
    plan = c.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + sql, params).fetchone()[0]
    return float(plan[0]["Execution Time"])


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))]


def bench_ann(c, w, m):
    ids = [r[0] for r in c.execute("SELECT id FROM ops.fault_search ORDER BY id").fetchall()]
    sample = random.Random(aegean_seed.SEED).sample(ids, 100)
    knn = ("SELECT id FROM ops.fault_search WHERE id <> %s ORDER BY embedding <=> "
           "(SELECT embedding FROM ops.fault_search WHERE id = %s) LIMIT 10")
    c.execute(knn, (sample[0], sample[0]))  # warm: loads pg_diskann in this connection
    c.execute("SET diskann.iterative_search TO 'strict_order'")
    l_is = c.execute("SHOW diskann.l_value_is").fetchone()[0]
    out = {"ann": [], "exact": [], "recall": []}
    for q in sample:
        c.execute("SET enable_seqscan = off"); c.execute("SET enable_indexscan = on")
        ann, t_ann = timed(c, knn, (q, q))
        s_ann = server_ms(c, knn, (q, q))
        c.execute("SET enable_seqscan = on"); c.execute("SET enable_indexscan = off")
        exact, t_ex = timed(c, knn, (q, q))
        s_ex = server_ms(c, knn, (q, q))
        r = len({x[0] for x in ann} & {x[0] for x in exact}) / K
        out["ann"].append(t_ann); out["exact"].append(t_ex); out["recall"].append(r)
        out.setdefault("s_ann", []).append(s_ann); out.setdefault("s_exact", []).append(s_ex)
        w.writerow({**m, "part": "ann", "query": q, "method": "diskann_strict", "latency_ms": f"{t_ann:.2f}", "server_ms": f"{s_ann:.3f}", "metric": "recall@10", "value": r, "settings": f"l_value_is={l_is}"})
        w.writerow({**m, "part": "ann", "query": q, "method": "exact_seqscan", "latency_ms": f"{t_ex:.2f}", "server_ms": f"{s_ex:.3f}", "metric": "", "value": "", "settings": "enable_indexscan=off"})
    c.execute("RESET enable_seqscan"); c.execute("RESET enable_indexscan")
    return out, l_is


def bench_code(c, w, m):
    codes = c.execute("""SELECT error_code, array_agg(fault_id) FROM eval.fault_truth WHERE error_code <> ''
                         GROUP BY 1 ORDER BY 1""").fetchall()
    out = {"bm25": [], "ilike": [], "btree": [], "bm25_found": 0, "ilike_found": 0, "btree_found": 0, "n": len(codes)}
    for code, truth in codes:
        truth = set(truth); n = len(truth)
        # the transcript says the code only where it was spoken; compare against rows whose transcript contains it
        spoken = {r[0] for r in c.execute("SELECT id FROM ops.fault_search WHERE strpos(transcript, %s) > 0", (code,)).fetchall()}
        bm, t_bm = timed(c, "SELECT id FROM ops.fault_search ORDER BY transcript <@> to_bm25query(%s, 'ops.fault_search_transcript_bm25') LIMIT %s",
                         (code, max(len(spoken), 1)))
        il, t_il = timed(c, "SELECT id FROM ops.fault_search WHERE transcript ILIKE %s", (f"%{code}%",))
        bt, t_bt = timed(c, "SELECT id FROM ops.fault_search WHERE error_code = %s", (code,))
        sv = {"bm25_topN": server_ms(c, "SELECT id FROM ops.fault_search ORDER BY transcript <@> to_bm25query(%s, 'ops.fault_search_transcript_bm25') LIMIT %s", (code, max(len(spoken), 1))),
              "ilike_seqscan": server_ms(c, "SELECT id FROM ops.fault_search WHERE transcript ILIKE %s", (f"%{code}%",)),
              "btree_error_code": server_ms(c, "SELECT id FROM ops.fault_search WHERE error_code = %s", (code,))}
        for k_, v_ in sv.items():
            out.setdefault("s_" + k_, []).append(v_)
        f_bm = spoken <= {r[0] for r in bm}; f_il = spoken <= {r[0] for r in il}; f_bt = truth <= {r[0] for r in bt}
        out["bm25"].append(t_bm); out["ilike"].append(t_il); out["btree"].append(t_bt)
        out["bm25_found"] += f_bm; out["ilike_found"] += f_il; out["btree_found"] += f_bt
        for meth, t, f in (("bm25_topN", t_bm, f_bm), ("ilike_seqscan", t_il, f_il), ("btree_error_code", t_bt, f_bt)):
            w.writerow({**m, "part": "code", "query": code, "method": meth, "latency_ms": f"{t:.2f}", "server_ms": f"{sv[meth]:.3f}", "metric": "all_found", "value": int(f), "settings": f"n_truth={n};n_spoken={len(spoken)}"})
    return out


def bench_hybrid(c, w, m):
    truth = dict(c.execute("SELECT fault_id, component_code FROM eval.fault_truth").fetchall())
    out = {"embed": [], "bm25": [], "vec": [], "hybrid": [], "p_bm25": [], "p_vec": [], "p_hybrid": []}
    for comp, q in QUERIES:
        (vec,), t_emb = timed(c, "SELECT ai.embed(text => %s, model => 'default-embedding', dimensions => 1536)::vector(1536)::text", (q,))
        vec = vec[0]
        bm, t_bm = timed(c, "SELECT id FROM ops.fault_search ORDER BY transcript <@> to_bm25query(%s, 'ops.fault_search_transcript_bm25') LIMIT 10", (q,))
        ve, t_ve = timed(c, "SELECT id FROM ops.fault_search ORDER BY embedding <=> %s::vector(1536) LIMIT 10", (vec,))
        hy, t_hy = timed(c, "SELECT id FROM ops.search_faults(%s, 10, p_query_vec => %s::vector(1536))", (q, vec))
        sv = {"bm25_only": server_ms(c, "SELECT id FROM ops.fault_search ORDER BY transcript <@> to_bm25query(%s, 'ops.fault_search_transcript_bm25') LIMIT 10", (q,)),
              "vector_only": server_ms(c, "SELECT id FROM ops.fault_search ORDER BY embedding <=> %s::vector(1536) LIMIT 10", (vec,)),
              "hybrid_rrf": server_ms(c, "SELECT id FROM ops.search_faults(%s, 10, p_query_vec => %s::vector(1536))", (q, vec))}
        for k_, v_ in sv.items():
            out.setdefault("s_" + k_, []).append(v_)
        p = {name: sum(truth.get(r[0]) == comp for r in rows) / K for name, rows in (("bm25", bm), ("vec", ve), ("hybrid", hy))}
        out["embed"].append(t_emb); out["bm25"].append(t_bm); out["vec"].append(t_ve); out["hybrid"].append(t_hy)
        for name in ("bm25", "vec", "hybrid"):
            out[f"p_{name}"].append(p[name])
        w.writerow({**m, "part": "hybrid", "query": q, "method": "ai_embed", "latency_ms": f"{t_emb:.2f}", "metric": "", "value": "", "settings": "default-embedding,1536"})
        for name, t in (("bm25_only", t_bm), ("vector_only", t_ve), ("hybrid_rrf", t_hy)):
            w.writerow({**m, "part": "hybrid", "query": q, "method": name, "latency_ms": f"{t:.2f}", "server_ms": f"{sv[name]:.3f}", "metric": f"precision@10[{comp}]",
                        "value": p[name.split("_")[0] if name != "vector_only" else "vec"], "settings": "pool=50;rrf_k=60" if name == "hybrid_rrf" else ""})
    return out


def bench_rerank(c, w, m):
    """Hybrid RRF vs hybrid + ai.rank on the same query vector. The reranked call is never re-run under EXPLAIN (a
    second model call), so its server_ms is blank. A throttled call (rerank_status 'unavailable: ...', the fused order)
    is retried after 30 s, up to 6 times; the attempts are recorded in settings."""
    truth = dict(c.execute("SELECT fault_id, component_code FROM eval.fault_truth").fetchall())
    out = {"p10_rrf": [], "p10_rr": [], "p5_rrf": [], "p5_rr": [], "rrf": [], "rr": [], "s_hybrid_rrf": [], "moved": [],
           "throttled": 0}
    sql = ("SELECT id, rerank_status FROM ops.search_faults(%s, 10, p_query_vec => %s::vector(1536), p_rerank => %s, "
           "p_rerank_pool => 30)")
    for comp, q in QUERIES:
        (vec,), _ = timed(c, "SELECT ai.embed(text => %s, model => 'default-embedding', dimensions => 1536)::vector(1536)::text", (q,))
        vec = vec[0]
        rows, t_rrf = timed(c, sql, (q, vec, False))
        rrf = [r[0] for r in rows]
        s_rrf = server_ms(c, sql, (q, vec, False))
        for attempt in range(1, 7):
            rows, t_rr = timed(c, sql, (q, vec, True))
            if rows and rows[0][1] == "reranked":
                break
            out["throttled"] += 1
            time.sleep(30)
        else:
            raise SystemExit(f"reranker unavailable for 6 attempts: {rows[0][1] if rows else 'no rows'}")
        rr = [r[0] for r in rows]
        for name, ids, t, sv, method, settings in (
                ("rrf", rrf, t_rrf, f"{s_rrf:.3f}", "hybrid_rrf", "pool=50;rrf_k=60"),
                ("rr", rr, t_rr, "", "hybrid_rerank", f"pool=50;rrf_k=60;rerank=default-reranker;rerank_pool=30;attempts={attempt}")):
            p10 = sum(truth.get(i) == comp for i in ids) / K
            p5 = sum(truth.get(i) == comp for i in ids[:5]) / 5
            out[f"p10_{name}"].append(p10); out[f"p5_{name}"].append(p5); out[name].append(t)
            for metric, val in ((f"precision@10[{comp}]", p10), (f"precision@5[{comp}]", p5)):
                w.writerow({**m, "part": "rerank", "query": q, "method": method, "latency_ms": f"{t:.2f}", "server_ms": sv,
                            "metric": metric, "value": val, "settings": settings})
        out["s_hybrid_rrf"].append(s_rrf)
        out["moved"].append(len(set(rr) - set(rrf)))
        time.sleep(20)                     # pace under the reranker's limit instead of hitting it
    return out


def main() -> int:
    a = argparse.ArgumentParser()
    a.add_argument("--host", required=True)
    a.add_argument("--user", required=True)
    a.add_argument("--parts", default="ann,code,hybrid", help="comma-separated: ann, code, hybrid, rerank")
    args = a.parse_args()
    parts = set(args.parts.split(","))
    c = migrate.connect(args.host, args.user)
    c.autocommit = True
    m = meta(c)
    RESULTS.mkdir(exist_ok=True)
    suffix = "" if parts == {"ann", "code", "hybrid"} else "-" + "-".join(sorted(parts))
    path = RESULTS / f"search-{m['date']}{suffix}.csv"
    cols = ["date", "seed", "pg", "azure_ai", "pg_diskann", "pg_textsearch", "vector", "sku",
            "part", "query", "method", "latency_ms", "server_ms", "metric", "value", "settings"]
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        ann, l_is = bench_ann(c, w, m) if "ann" in parts else ({}, None)
        code = bench_code(c, w, m) if "code" in parts else {}
        hyb = bench_hybrid(c, w, m) if "hybrid" in parts else {}
        rr = bench_rerank(c, w, m) if "rerank" in parts else {}
    s = statistics
    print(f"versions: {m}")
    if rr:
        print(f"rerank (n={len(QUERIES)}, pool 30): precision@10 mean rrf {s.mean(rr['p10_rrf']):.3f} reranked {s.mean(rr['p10_rr']):.3f}; "
              f"precision@5 rrf {s.mean(rr['p5_rrf']):.3f} reranked {s.mean(rr['p5_rr']):.3f}; "
              f"client ms p50/p95 rrf {pct(rr['rrf'],50):.0f}/{pct(rr['rrf'],95):.0f} reranked {pct(rr['rr'],50):.0f}/{pct(rr['rr'],95):.0f}; "
              f"server ms p50/p95 rrf {pct(rr['s_hybrid_rrf'],50):.1f}/{pct(rr['s_hybrid_rrf'],95):.1f}; "
              f"hits new to the top 10 per query: mean {s.mean(rr['moved']):.1f}; throttled calls retried: {rr['throttled']}")
    if not ann:
        print(f"raw: {path.relative_to(HERE.parent)}")
        return 0
    print(f"ANN (n=100, k=10, strict_order, l_value_is={l_is}): recall@10 mean {s.mean(ann['recall']):.3f} min {min(ann['recall']):.1f}; "
          f"latency ms (client) diskann p50 {pct(ann['ann'],50):.1f} p95 {pct(ann['ann'],95):.1f} | exact p50 {pct(ann['exact'],50):.1f} p95 {pct(ann['exact'],95):.1f}")
    print(f"codes (n={code['n']}): all found bm25 {code['bm25_found']}/{code['n']}, ilike {code['ilike_found']}/{code['n']}, btree {code['btree_found']}/{code['n']}; "
          f"latency ms p50 bm25 {pct(code['bm25'],50):.1f} ilike {pct(code['ilike'],50):.1f} btree {pct(code['btree'],50):.1f}")
    print(f"hybrid (n={len(QUERIES)}): precision@10 mean bm25 {s.mean(hyb['p_bm25']):.3f} vector {s.mean(hyb['p_vec']):.3f} hybrid {s.mean(hyb['p_hybrid']):.3f}; "
          f"latency ms p50 embed {pct(hyb['embed'],50):.0f} bm25 {pct(hyb['bm25'],50):.1f} vector {pct(hyb['vec'],50):.1f} hybrid {pct(hyb['hybrid'],50):.1f} "
          f"(p95 embed {pct(hyb['embed'],95):.0f}, hybrid {pct(hyb['hybrid'],95):.1f})")
    print("server-side ms p50/p95: " + "; ".join(
        f"{name} {pct(v, 50):.2f}/{pct(v, 95):.2f}" for d in (ann, code, hyb) for name, v in d.items() if name.startswith("s_")))
    print(f"raw: {path.relative_to(HERE.parent)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
