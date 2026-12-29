# db: migrations, pipeline, post-seed indexes

Applied by `db/migrate.py` as the Entra admin with an Entra token (no passwords). Each file runs in one transaction and is recorded in `meta.schema_migrations` with its SHA-256. An applied file that changes is refused: add a new file instead.

| Stage | When | Contents |
|---|---|---|
| `migrations/` | first | extensions, roles, schemas, tables, functions, grants, graph labels |
| `pipelines/` | after `data/load.py seed` | `fault_pipeline` (extract → embed → `ops.fault_search`, `on_change`) and the pg_cron catch-up. The extraction prompt lists the component names from `ops.components`. |
| `post_seed/` | after the initial `ai.run()` | DiskANN (no quantization), BM25 (`english`), btree filter indexes |

```bash
H=<read-write FQDN from GET {cluster}/endpoints>; U=<Entra admin principal name>
python db/migrate.py --host $H --user $U migrations
python data/load.py  --host $H --user $U seed
python db/migrate.py --host $H --user $U pipelines
python data/load.py  --host $H --user $U run-pipeline
python db/migrate.py --host $H --user $U post_seed
AEGEANOPS_PGHOST=$H AEGEANOPS_PGUSER=$U python -m pytest tests
```

## Roles

| Role | Login | Owns or can do |
|---|---|---|
| `ops_owner` | no | reference and workflow tables, `propose_repair()`, `record_decision()`, `approve_and_reserve()` (SECURITY DEFINER, 0014), `ops.service_principals` |
| `pipeline_owner` | yes, Entra-less, no password | `fault_reports`, `fault_search`, `submit_fault_report()`, the pipeline, the cron job. Member of `azure_pg_admin` (ADR 0003). |
| `api_writer` | no | EXECUTE `submit_fault_report`, the read functions, `record_decision`, `approve_and_reserve`, `list_proposals`, and the UI reads (0016: `list_vessels`, `fault_detail`, `recent_faults`, `desk_stats`, `component_graph`, `proposal_detail`), and the voice phrase list (0022: `phrase_list`); SELECT reference, search, workflow and graph data. No direct table writes. |
| `agent_read` | no | SELECT reference, search and graph data |
| `agent_propose` | no | EXECUTE `propose_repair` (its only write, ADR 0005); reads parts, suppliers, stock and the graph via `part_options`, `part_availability`, `component_parts_graph` (0015). No fault data, no search. |

Entra principals (the API's managed identity, agent identities) are mapped to these group roles by `infra/hooks/map_identities.py` (ADR 0004), not by migrations; the hook also lists them in `ops.service_principals`, which the approval functions refuse as approvers. In milestone 4, `scripts/db-up.sh` runs every step above, using `data/snapshot.py import` instead of `run-pipeline` when a snapshot exists.
