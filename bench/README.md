# Benchmarks

Every benchmark here has a fixed seed, a script, and raw CSV in `results/` with versions, SKU, settings and date. Results are published whatever they show.

## `search_bench.py`: search on HorizonDB (milestone 3)

```bash
python bench/search_bench.py --host <read-write FQDN> --user <Entra admin>
```

This needs the milestone 2 data (seed digest `5ab4d96479996428` and one complete pipeline run) and the post-seed indexes. It makes 32 `ai.embed` calls. Everything else reuses stored vectors.

| Part | What is compared | Measure |
|---|---|---|
| `ann` | DiskANN (forced: `enable_seqscan=off`, `strict_order`, `l_value_is`=100) vs exact scan, 100 stored vectors as queries, k=10 | recall@10 against exact; latency |
| `code` | every error code in the ground truth (28): BM25 top-N vs `ILIKE '%code%'` vs btree on the extracted `error_code` column | all reports found (yes/no); latency |
| `hybrid` | 32 hand-written paraphrased queries, 2 per component: BM25 only, vector only, `ops.search_faults` (BM25 + vector + exact-code RRF) | precision@10 by ground-truth component; latency; `ai.embed` latency |

Columns:

- `latency_ms` is client-side and includes the network from the client to Sweden Central (about 61 ms here).
- `server_ms` is `EXPLAIN ANALYZE` execution time. It's never measured on a statement that calls a model.

### Result, 2026-12-28 (`results/search-2026-12-28.csv`)

Single run. The full table is in `docs/BLOG_NOTES.md`.

- DiskANN recall@10 **1.000**: 0.78 ms vs 4.52 ms exact (server p50).
- Codes: BM25 and ILIKE found every report (28/28). The extracted column found 27/28 (one extraction miss).
- Precision@10: BM25 0.912, vector 0.941, hybrid 0.953. Hybrid takes 27.8 ms server p50.
- `ai.embed`: 270 ms p50.

### Limitations

- **Size:** 1,000 synthetic reports from templates. At this size the planner chooses an exact vector scan over DiskANN for normal queries, so the hybrid numbers don't exercise DiskANN, and DiskANN's advantage only shows when forced. Not representative of 1M+ rows.
- **Wording:** paraphrased queries were written by us. The corpus is templated, so BM25 does better than it would on real speech.
- **Precision:** judged by component only, not by a human relevance label.
- **Repetition:** one run, one 2-vCore node, warm cache after the first query per connection. Latency percentiles from n=28–100 are indicative.

## Intake latency (`data/load.py intake`)

Submit through `ops.submit_fault_report()` until the row is searchable (embedding and metadata present). Results go to `results/intake-latency-<date>.csv`. On 2026-12-28: p50 2.60 s, max 2.91 s, n=5.
