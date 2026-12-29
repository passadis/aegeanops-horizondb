# ADR 0006: Keep a local snapshot of the pipeline output to avoid re-paying for the backfill

- **Status:** Proposed (2026-12-28). The project owner agreed to the approach for milestone 3. Export is implemented. Import is implemented with a one-row priming run (update 2026-12-29 below) and rehearsed at full scale; it hasn't run in a real recreate yet.
- **Changes the brief:** no. It changes how environments are rebuilt, not what the demo does.
- **Context:** Sweden Central has no Stop/Start (CHALLENGE B10, feedback C1), so the cluster is deleted between sessions and recreated from Bicep. Each recreate loses `ops.fault_search`. Rebuilding it means 1,000 `ai.extract` and `ai.embed` calls: 805.6 s and about EUR 4 (estimate) per recreate (BLOG_NOTES 2026-12-28, milestone 2).

## Decision

1. After the first complete pipeline run on a seed, `data/snapshot.py export` writes `data/snapshots/fault_search-<seed digest>.csv.gz` plus a manifest:
   - row count, seed digest, SHA-256, models, extension versions;
   - the pipeline row and its runs;
   - the pipeline's watermark: `ai.pipelines.last_value`, which equals the source's `max(updated_at)` after a run (measured 2026-12-28). The `ops._ai_batch_<n>_<m>_watermark` table exists only while a run is active.
2. Snapshots are local and gitignored. They hold synthetic data only, and they're regenerable from the seed and one pipeline run.
3. **Import (to be built after verification):** on a fresh cluster, load the seed, insert the snapshot rows into the sink, create the pipeline, and set `ai.pipelines.last_value` to the **re-seeded** source's `max(updated_at)` (re-seeding gives new timestamps) so no run reprocesses the snapshot rows. That's an UPDATE on an internal `azure_ai` table; whether `pipeline_owner` may do it is UNVERIFIED.
   - Verification: insert **one** intake row and check that `ai.pipeline_runs.rows_processed = 1`.
   - Until that has passed once, a recreate pays for a full run.
4. The live path is unchanged: every new fault report still goes through the in-database pipeline (`on_change` → extract → embed). The snapshot only replaces re-processing rows that were already processed.

## Consequences

- Later milestones cost about EUR 4 less per recreate, once import is verified.
- The snapshot ties to one seed digest and one model version. A change to either needs a new run and a new snapshot.
- Setting the watermark relies on undocumented `azure_ai` internals (`ai.pipelines.last_value`). If `azure_ai` changes, import fails or reprocesses. The verification step catches the second case at the cost of one row, and a guard must refuse to continue on the first.
- Feedback for the product group: a documented way to seed a pipeline's watermark, such as "start from now", would remove this workaround.

## Update 2026-12-28 (milestone 4): import as designed doesn't work

`ai.pipelines` is SELECT-only for every role we hold (owner `azuresu`), and no `ai.*` function sets a watermark, so
the import can copy the sink (1.5 s) but can't stop the next run from reprocessing every row. Measured: run 1
reprocessed 1,000 rows in 766 s (BLOG_NOTES 2026-12-28, milestone 4). `data/snapshot.py import` now stops before
`ai.run()` in that case.

**Proposed route (not yet run), documented behaviour only.** The watermark is `max(incremental_column)` after a run,
and rows whose value falls below it are not revisited (Learn: knowledge-graph-ai-pipelines, "Backdated or out-of-order
values can fall below the saved checkpoint"; measured for table pipelines 2026-12-28). So on a recreate:
seed report 1 only → create the pipeline → `ai.run()` processes 1 row and sets the watermark → insert reports
2–1,000 with `updated_at` explicitly below it (the `on_change` runs they trigger process 0 rows) → COPY the sink from
the snapshot (`ON CONFLICT DO UPDATE`, so report 1 matches the snapshot too). Cost: 1 pipeline row per recreate instead
of 1,000. Needs the project owner's agreement and one verified run.

## Update 2026-12-29: import primes the watermark with a one-row run

Instead of the backdating route above, `data/snapshot.py import` now uses row-level security, which needs no change to
the seed or to any timestamps:

1. As `pipeline_owner` (the source's owner), enable and force RLS on `ops.fault_reports`. Add a permissive policy
   showing every row to every role, and a **restrictive** SELECT policy for `pipeline_owner` showing only the newest
   row. Check that `pipeline_owner` sees exactly 1 row, or stop.
2. `ai.run()` reads the source as `pipeline_owner`, so it processes that one row. The watermark becomes its
   `updated_at`, which is the source's maximum.
3. Remove both policies and turn RLS off, in a `finally`. Leftovers from an interrupted import are removed first.
4. Upsert the snapshot rows into the sink (`ON CONFLICT (id) DO UPDATE`), so the primed row matches the snapshot too.
5. One more `ai.run()` must process 0 rows. Then the catch-up cron job is activated.

**Verified** (BLOG_NOTES 2026-12-29):
- **Rehearsal:** a full-scale run on scratch copies of the tables, with the same extract and embed steps and an
  `on_change` trigger. Prime 1 of 1,000 rows in 5.3 s; reload 1,000 rows in 1.2 s; check run 0 rows; a new row is
  still processed.
- **Regression tests:** `tests/integration/test_snapshot_prime.py` (3 tests) guard the preview behaviour this relies
  on.

**Cost per recreate:** one extraction and one embedding instead of 1,000 of each.

**Still depends on undocumented behaviour:** that `ai.run()` reads the source under the calling role's RLS. The guard
in step 1 can't catch a change there, because it checks visibility as `pipeline_owner`, not as the pipeline's reader.
The real check is the priming run itself: `snapshot.py` stops unless that run processed exactly 1 row. If the
behaviour changed, that one run would reprocess every row, so a change costs at most one full run, which is the cost
before this fix.

**Update 2026-12-29 (ADR 0011):** the snapshot for the published seed is now committed in `data/snapshots/`, so a fresh
`azd up` imports it instead of running the pipeline over 1,000 reports.
