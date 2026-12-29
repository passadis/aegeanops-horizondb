# ADR 0003: Pipeline shape: trigger, intake, owner, sink, severity

- **Status:** Accepted (2026-12-28, by the project owner, including point 3).
- **Evidence:** `docs/BLOG_NOTES.md`, 2026-12-28 entries for spike 3, runs 1–3; `spikes/03-pipeline/`.

## Decision

1. **Trigger `on_change` plus a pg_cron catch-up.** Measured p95 is 2.94 s from commit to searchable. Inserts during an active run don't queue (4/10 of a 1 s burst got through), so a `pg_cron` job runs `ai.run()` every minute as the pipeline owner (10/10 within 149 s).
2. **Intake only through a typed `SECURITY DEFINER` function** `ops.submit_fault_report(...)` owned by `pipeline_owner`. The API's role has `EXECUTE` on it and nothing else.
   - Why: the `on_change` trigger submits the durable graph *as the current role*, and pg_durable runs the whole graph as that role. A role that writes directly would need `LOGIN`, `df`, `CREATE` on the schema, write on the sink and model access.
   - This is also how non-negotiable 4 (typed write functions) was meant to work.
3. **`pipeline_owner` is a member of `azure_pg_admin`.** `df.start()` accepts submissions only from `azure_pg_admin` members. Table grants can't replace this: `azure_pg_admin` itself holds only `SELECT` on `df.instances`.
   - Mitigations:
     - `pipeline_owner` has `LOGIN` but no password and no Entra label, and the cluster has password auth disabled. So it can't be logged into from outside, and it runs only through functions it owns, the pg_cron job and the durable worker.
     - Its graph SQL is generated from a pipeline definition kept in `db/`. Transcripts reach it only as values.
     - It owns `ops` (fault intake and search) only. Stock, reservations and work orders are owned by a different role, so `pipeline_owner` can read them (`pg_read_all_data`) but not write them.
   - **Accepted by the owner on 2026-12-28.** The blog states it plainly.
4. **Pausing a pipeline blocks intake** (azure_ai 2.5.7). Never pause in production. For maintenance, use the staging-pipeline pattern from the docs.
5. **Sink:** pre-created with a PK and `on_conflict (id) DO UPDATE`. `severity`, `vessel_class` and `engine_model` are real columns set by the API. Extracted fields stay in `metadata`. If a filter needs an extracted field, a `STORED` generated column on the sink works (measured).
6. **Monitoring as the owner:** pipelines are visible only to their exact owner, so not even `azure_pg_admin` sees them. Health checks run as `pipeline_owner` through a `SECURITY DEFINER` view function.
7. **Model failures don't block intake:** a bad alias fails the run, not the INSERT. Alert on `ai.pipeline_runs.status = 'failed'`.

## Consequences

- The search index is eventually consistent: about 3 s normally, up to about 60 s (plus run time) under bursts.
- The pipeline owner can read every table. This is in the threat model and the blog.
