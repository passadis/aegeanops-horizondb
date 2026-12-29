# Azure HorizonDB: field feedback from an AI-ops demo build

**From:** a small demo and evaluation team building an AI operations app (voice-driven fault desk for a fictional ferry operator, synthetic data only) on Azure HorizonDB.
**Tested:** provisioning and power operations from Bicep and REST, the parameter group lifecycle, extensions (`azure_ai` pipelines, `pg_durable`, `pg_cron`, AGE, `pg_diskann`, `pg_textsearch`), AI Model Management, Entra-only auth, and Foundry hosted agents logging in over Private Link with their own Entra agent identity.
**When / where:** 2026-12-28, Sweden Central, management API `2026-10-01-preview`, PostgreSQL 17, one pool of 1 node × 2 vCores (Intel). We scaled briefly to 2 nodes for one test.
**Headlines:** (1) No Stop/Start/Restart in Sweden Central, so an idle cluster bills until it's deleted. (2) Attaching or editing a parameter group restarted the pool by itself, despite `applyMethod: PendingReboot`. (3) The AI stack's defaults force broad privileges and a single database: managed models exist only in `postgres`, and only `azure_pg_admin` members can submit durable runs, so only they can own a working pipeline.

Every number below was measured in our runs unless it's labelled as an estimate. Error text is verbatim. Random parts of hostnames and all IDs are replaced with `<id>`.

---

## Critical

### C1. Stop, Start and Restart aren't available in Sweden Central

**Observed.** `POST .../clusters/{c}/pools/{p}/stop` (REST, `2026-10-01-preview`):

```text
Bad Request({"error":{"code":"PowerOperationNotEnabled","message":"Start, stop, and restart are not currently available for cluster 'hdb-aegeanops-m1'."}})
```

The subscription's preview features list `Microsoft.HorizonDB/enableHorizonDBPowerOperations_<region>` flags for 8 regions, none for Sweden Central. The `az horizondb` CLI (1.0.0b14) has no `stop`, `start` or `restart` for pools.

**Docs say.** <https://learn.microsoft.com/azure/horizondb/configure-maintain/how-to-start-stop-restart-compute> lists the regions where power operations work (India South Central, Japan East, Canada Central, Korea Central, West US 2, West US 3, Central US). Sweden Central is listed as a HorizonDB region, and we found nothing outside this how-to page that mentions the limitation.

**Impact.** In this region the only way to stop compute billing is to delete the cluster. At list price that's about EUR 8.79 per node per day while idle (estimate: 2 vCores × EUR 0.1832/vCore-hour × 24 h, storage extra). Deleting the cluster drops roles, Entra principals, schemas and pipelines. Recreating it took 28.4 min, 27.5 min and 37.8 min on three runs, and FQDNs change each time. Restart is unavailable too, so static parameter changes can only be applied by the service's own restart (see C2).

**Workaround.** Delete the cluster between work sessions (DELETE took 36–38 s) and recreate it from Bicep with a deterministic re-seed.

**Ask.** Enable power operations in Sweden Central, or show the region limitation in the regions table and the pricing guidance. Ideally, warn at cluster creation in regions without them.

### C2. Attaching or editing a parameter group restarts the pool without a customer-initiated restart

**Observed.**

- *Attach.* `PATCH pool {parameterGroup: {parameterGroupResourceId: <custom>, applyMethod: PendingReboot}}` was accepted in 2 s. `syncStatus` reached `InSync` after 134 s, and `pg_postmaster_start_time()` fell inside that window. The static parameters (`shared_preload_libraries`) were applied.
- *Edit.* A PUT on the attached `parameterGroups/hdb-aegeanops-m1-pg17` changed two static values (`pg_durable.database`, `cron.database_name`). The write was at 09:41:55 and `pg_postmaster_start_time()` was 09:42:41. The pool's `applyMethod` was still `PendingReboot`. A cluster PUT running in parallel failed after 63 s:

```text
{"code":"ClusterNotReady","message":"Cluster [hdb-aegeanops-m1] is in state [Updating] and cannot accept the requested operation."}
```

- On two later recreates, the attach reported `InSync` with no restart needed. We don't know what made the difference.

**Docs say.** Pool docs: "Static parameter changes always require a customer-initiated pool Restart". The Python and Java SDK references say Restart "is the only operation that applies static parameter changes". Neither mentions an automatic restart on attach or edit.

**Impact.** Any edit to a parameter group, even one made from an IaC re-run, can restart a production pool with no warning. While it restarts the cluster is `Updating`, and other cluster operations fail with `ClusterNotReady`.

**Workaround.** Write the parameter group last in the template (`dependsOn` every cluster child), reference it from the pool by `resourceId()` string, and treat every parameter group change as a planned restart.

**Ask.** Document exactly when a parameter group write restarts the pool, and make `applyMethod: PendingReboot` defer the restart as its name says. Alternatively, return a clear "this will restart" signal.

### C3. AI Model Management registers managed models only in database `postgres`

**Observed.** After Enable, `model_registry.model_list_all()` lists `default-chat` (gpt-5.4), `default-embedding` (text-embedding-3-small) and `default-reranker` (Cohere-rerank-v4.0-fast), all keyless, in `postgres` only. A second database (`aegean`, with `azure_ai` 2.5.7 installed) had none, even after a full Disable (45 s) → Enable (459 s) cycle. In `aegean`:

```text
model with alias 'default-embedding' is not registered
```

Disable also dropped the registry from `postgres` (`schema "model_registry" does not exist`).

**Docs say.** AI Model Management "Installs the `azure_ai` extension on your database" (singular, unnamed). The registry is described as "central ... in your Azure HorizonDB instance". The docs don't say which database gets the models.

**Impact.** Customers who keep app data in their own database get no keyless models there. The only documented alternative is BYOM with `subscription-key`, which stores an endpoint key in the database. Teams with a no-secrets policy can't use that. Disable silently breaks every pipeline that depends on the registry.

**Workaround.** We use `postgres` as the app database and separate the app with schemas. `pg_durable.database` and `cron.database_name` (both static, both defaulting to `postgres`, which no HorizonDB page mentions) stay on `postgres`.

**Ask.** Let AI Model Management register models in a chosen database or in all databases, or document that it's `postgres` only. Add a keyless (Entra) auth type for BYOM.

### C4. Only `azure_pg_admin` members can submit durable runs, and `on_change` runs as the inserting role

**Observed** (`azure_ai` 2.5.7, `pg_durable` 0.2.9):

1. The `on_change` trigger submits the durable graph in the inserter's session. An INSERT by a least-privilege role failed:

   ```text
   permission denied for schema df
   LINE 1: SELECT df.start('DROP TABLE IF EXISTS ops._ai_batch_1_1' ~> 'CREATE TABLE ops._ai_batch_1_1 AS SELECT * FROM ops.fault_reports' ~> ...
   ```

   After granting `USAGE` on `df` (test only):

   ```text
   current_user "api_writer" does not have LOGIN privilege. The background worker must connect as this role to execute SQL. Grant LOGIN to this role or call df.start() as a role with LOGIN.
   ```

2. Submitting through a `SECURITY DEFINER` function owned by a dedicated non-superuser `LOGIN` role:

   ```text
   permission denied for table instances
   CONTEXT:  SQL statement "INSERT INTO df.instances (id, label, root_node, submitted_by, database) VALUES ($1, $2, $3, $4::pg_catalog.oid::pg_catalog.regrole, $5) ON CONFLICT (id) DO NOTHING RETURNING id"
   ```

   `df.instances` grants only `SELECT` to `azure_pg_admin`, yet the Entra admin can call `df.start()` successfully. The same call as the pipeline owner succeeded only after `GRANT azure_pg_admin TO pipeline_owner`. We suspect `df.start()` checks `azure_pg_admin` membership internally, because table grants alone can't make it work.

3. Related: pipelines are visible only to their exact owner. As the Entra admin:

   ```text
   permission denied for pipeline 'fault_pipeline': caller is not the owner
   DETAIL:  Only the pipeline's exact owner may inspect or modify it.
   ```

**Docs say.** "Non-superusers can't escalate privileges by submitting a durable function." The docs don't say that submitting requires `azure_pg_admin`, or that every role writing to an `on_change` source needs `LOGIN`, `USAGE` on `df`, `CREATE` on the source schema, write access to the sink, and model access.

**Impact.** A working AI pipeline needs an owner with `pg_read_all_data` and the other `azure_pg_admin` privileges. Writing directly to a source table with a least-privilege role doesn't work. This is the biggest security trade-off we had to accept, and it's invisible until runtime.

**Workaround.** All intake goes through one typed `SECURITY DEFINER` function owned by `pipeline_owner`, a member of `azure_pg_admin` with `LOGIN`, no password and no Entra label (password auth is off on the cluster). The writer role has only `EXECUTE` on that function. Monitoring runs as the owner.

**Ask.** Provide a narrow built-in role (for example, "durable submitter") that can submit durable runs and own pipelines without `azure_pg_admin`, and document the privileges `on_change` needs.

---

## Important

### I1. A re-PUT of an unchanged parameter group held a deployment open for about 36 minutes

**Observed.** On a recreate, the parameter group (kept from an earlier session, unchanged) showed `Running` in `az deployment operation group list` for 36 min 16 s. A direct GET during that time already returned `provisioningState: Succeeded`. The deployment completed without error about a minute later, at 2269 s (37 min 49 s) in total, against 1647 s for the previous recreate.

**Docs say.** Not covered.

**Impact.** It adds to long recreate times, and an ARM deployment waits on a resource that's already done.

**Workaround.** None. We waited.

**Ask.** Make an unchanged parameter group PUT return promptly, or report why the operation is still running.

### I2. AI Model Management can't be enabled at cluster creation

**Observed.** A cluster declared with `aiModelManagement: 'Enabled'` failed after 3.6 s:

```text
{"code":"DeploymentFailed", ... "details":[{"code":"OperationNotSupported","message":"This operation is not supported for the selected resource 'headless cluster (AI Model Management requires at least one read-write pool)'."}]}
```

Creating the cluster with `Disabled` and re-PUTting it with `Enabled` after the pool exists works, but the re-PUT took about 11.4 min on the first deploy and 16 min 27 s on a later one.

**Docs say.** The Bicep and REST references (<https://learn.microsoft.com/azure/templates/microsoft.horizondb/clusters>) list `aiModelManagement` as an ordinary cluster property, with no dependency on a pool.

**Impact.** A single declarative template can't express the target state. A second cluster PUT is needed after the pool exists.

**Workaround.** A Bicep module that depends on the pool re-PUTs the cluster with `Enabled`.

**Ask.** Accept `Enabled` at creation and apply it once the first read-write pool exists, or document the order in the template reference.

### I3. Entra-only setup works, but the role-creation path is undocumented

**Observed.**

- The token audience `https://ossrdbms-aad.database.windows.net/.default` worked first time (login 2.3 s), but no HorizonDB page states it.
- Non-admin Entra roles are created with `pg_catalog.pgaadauth_create_principal_with_oid(rolename, objectid, objecttype, isadmin, ismfa, tenantid, skipvalidation)`. That's 7 arguments, two more than Flexible Server's documented form, and it exists in database `postgres` only.
- It worked for a user-assigned managed identity and for Foundry hosted-agent identities (as `'service'`, with validation on).
- **Side effect:** each call made the calling admin a member of the new role.

**Docs say.** No HorizonDB page documents the audience, the role-creation SQL, agent identities as a principal type, or the membership side effect. The Python quickstart covers password auth only.

**Impact.** Customers who want Entra-only access with least-privilege roles have to rely on an undocumented function whose signature could change. Customers who don't audit memberships keep an unexpected admin membership in each new role.

**Workaround.** An idempotent post-deploy hook calls the 7-argument function in `postgres`, grants the new login role one NOLOGIN group role, then revokes the admin's membership in it.

**Ask.** Document the token audience, `pgaadauth_create_principal_with_oid` (signature, supported principal types including agent identities, the database it lives in) and the membership side effect, or remove that side effect.

### I4. `ai.pause()` blocks source INSERTs in `azure_ai` 2.5.7

**Observed.** With an `on_change` pipeline paused, an INSERT into the source table (through the intake function) fails:

```text
run: pipeline 'fault_pipeline' is paused. Use ai.resume() first.
```

By contrast, a pipeline with a wrong model alias let the INSERT succeed and failed only the run (`model with alias 'no-such-model' is not registered`), with no silent NULLs. That's the behaviour we'd expect from pause too.

**Docs say.** The ai-pipelines page gives this caveat only for `azure_ai` 2.3.2.

**Impact.** Pausing a pipeline for maintenance takes the application's write path down.

**Workaround.** We never pause in production, and we'd use the staging-pipeline pattern from the docs for maintenance.

**Ask.** Make pause defer processing instead of failing the source write, or extend the caveat to 2.5.x.

### I5. A cluster can't be deleted while private endpoint connections exist

**Observed.** Cluster DELETE with two private endpoints attached:

```text
Conflict ... "code":"ClusterHasActivePrivateEndpointConnections","message":"Cluster 'hdb-aegeanops-m1' cannot be deleted while it has active private endpoint connections. Please delete the private endpoint connections and retry the operation."
```

Deleting the endpoints first (35 s and 34 s) unblocked it.

**Docs say.** The concepts-network-private-link page covers group IDs (cluster name for read-write, pool name for read-only) and `PrivateEndpointRequiresPool`. It doesn't mention the delete order.

**Impact.** `azd down` and resource-group teardown scripts fail partway unless they order the deletes themselves.

**Workaround.** Delete private endpoints before the cluster.

**Ask.** Document the order, or offer a cluster delete option that removes its private endpoint connections.

### I6. AGE 1.8.1: `create_vlabel` / `create_elabel` take `cstring`, and `create_graph` needs `ag_catalog` on `search_path`

**Observed** (migration as the Entra admin):

1. `psycopg.errors.UndefinedObject: operator class "graphid_ops" does not exist for access method "btree"`, context `SQL statement "SELECT ag_catalog.create_graph('parts_graph')"`. The call was schema-qualified.
2. `psycopg.errors.UndefinedFunction: function ag_catalog.create_vlabel(unknown, text) does not exist` (label passed as a plpgsql `text` variable).
3. After casting to `name`: `function ag_catalog.create_vlabel(name, name) does not exist`. The catalog shows `create_graph(graph_name name)` but `create_vlabel(graph_name cstring, label_name cstring)` and `create_elabel(cstring, cstring)`.

**Docs say.** The AGE pages show `create_vlabel('graph', 'Label')` with literals only. They don't say the arguments are `cstring`, or that `ag_catalog` must be on `search_path` even for qualified calls.

**Impact.** Any scripted or idempotent graph migration that uses variables fails three times before it works.

**Workaround.** `SET LOCAL search_path = ag_catalog, "$user", public` and cast labels to `cstring`. The migration then applied in 1.01 s.

**Ask.** Document both requirements in the AGE pages. A `text` or `name` overload of the label functions would help too.

### I7. A first `ai.run()` processes the whole source as one batch, with no progress reporting

**Observed.** 1,000 existing rows were loaded before the pipeline existed, so `on_change` skipped them. One explicit `ai.run('fault_pipeline')` (extract with gpt-5.4, then embed with text-embedding-3-small):

- copied all 1,000 rows into a single batch table, `ops._ai_batch_1_1`;
- processed it with a single `UPDATE ops._ai_batch_1_1 SET metadata = COALESCE(metadata, '{}'::jsonb) || ai.extract(...)` statement (the `pg_durable:worker:workflow-sql` backend, active for over 523 s when sampled).

For the whole run, the sink count stayed 0, and `ai.pipeline_runs.rows_processed` stayed 0 with `status = 'running'`. All 1,000 sink rows then appeared within 0.15 s of each other.

- **Duration:** 805.6 s (`started_at` → `completed_at`), `rows_processed = 1000`, `error` NULL. That's about 0.8 s per row, against 2.63 s p50 for one live row.
- **Outcome:** 1,000/1,000 rows with `count(embedding)` and `count(metadata)` both 1,000. Component extraction matched our ground truth in 99.7 % of rows, error codes in 99.0 %.
- **Later runs:** the next `ai.run()` processed 0 rows in 1.6 s, so the watermark works after the first run.
- **Failures or retries:** none occurred. UNVERIFIED: whether one failed `ai.extract` call would roll back the whole batch.

**Docs say.** The ai-pipelines docs don't describe how a first run is batched, or that `rows_processed` stays 0 until the run ends.

**Impact.** Throughput was good. But for a few minutes or hours (at larger sizes) an operator can't tell a healthy backfill from a hung one. A single failure might also discard all the work done so far (unverified). Customers sizing a first run of 100k+ rows have no way to estimate or watch progress.

**Workaround.** We watched `pg_stat_activity` for the durable worker's statement and capped the run at 1,000 rows.

**Ask.** Process first runs in bounded batches that commit as they go, update `rows_processed` during the run, and document how a failure in one row affects the batch.

### Smaller observations

- **Provider manifest vs docs:** for `2026-10-01-preview` the `Microsoft.HorizonDb` manifest doesn't list `clusters/pools`, `clusters/authentications` or `clusters/pools/firewallRules`, though they deploy fine. Bicep 0.47.16 has no types (`BCP081`); 0.50.24 does.
- **Endpoints:** neither the cluster GET nor the pool GET carries an FQDN. Only `GET {cluster}/endpoints` does, and FQDNs change on every recreate.
- **What-if noise:** a parameter group GET returns all ~337 parameters, not just overrides. The firewall rule's `description` is rewritten to `"CustomerFirewallRule"`. Re-runs therefore always show diffs.
- **Version drift in docs:** the docs list `azure_ai` 2.5.6 but we got 2.5.7. The hybrid-search page lists `pg_textsearch` 1.3.1 but we got 1.5.1, which matches the extension list.
- **`ai.embed` signature:** it's `ai.embed(text, model, ...)`, so positional calls copied from older examples swap the arguments and fail with `model with alias '<your text>' is not registered`.

---

## Worked well

- **Entra-only with no password ever set:** no `administratorLogin`, with `passwordMethod {state: Disabled}` declared. The cluster works fully Entra-only.
- **Extensions:** all seven install from one allow list and preload list: `vector` 0.8.7, `pg_diskann` 0.7.7, `azure_ai` 2.5.7, `pg_durable` 0.2.9, `age` 1.8.1, `pg_textsearch` 1.5.1, `pg_cron` 1.6.
- **AI Model Management (in `postgres`):** keyless managed models with no terms-of-use step through the API. `ai.embed` (1536 dimensions) took 0.77 s.
- **In-database pipeline latency** (`on_change`, extract → embed, 1 × 2 vCores): commit to searchable p50 2.63 s, p95 2.94 s, max 3.71 s (n=20). A pg_cron catch-up cleared a 10-row burst (10/10 in 149 s). `ai.create_pipeline` took 0.13 s.
- **Extraction quality and search:** on 1,000 synthetic reports, `ai.extract` matched our ground truth for the component in 99.7 % of rows and for the error code in 99.0 %. BM25 (`pg_textsearch`) ranked all 4 reports carrying a rare code as the top 4 (scores −9.18 to −8.30, next −3.72). DiskANN, BM25 and 6 btree indexes built in 4.95 s on 1,000 rows.
- **Pipeline failure semantics:** a bad model alias fails the run, not the INSERT, with no silent NULLs. A `STORED` generated column on the sink is filled correctly. `ai.status` and `ai.pipeline_runs` agreed (41 = 41). In a first prompt-injection test, extracted keys stayed within the declared field list.
- **Agents over Private Link:** Foundry hosted agents logged in as their own Entra agent identity, with grants enforced exactly (`42501` on everything outside their role). The identity was stable across agent versions. Two private endpoints were auto-approved in 68 s. In the sandbox, token fetch took 0.06–0.37 s and connect 0.21–0.32 s.
- **Operations:** scale-out 1→2 nodes (AnyZone) took 314 s, scale-in 36 s and cluster DELETE 36–38 s. A no-change template re-run took 401 s with no restart. Seeding 1,000 fault reports plus reference data took 2.5 s, and the AGE graph rebuild 1.5 s.

---

## Environment

- **Platform:** management API `2026-10-01-preview`, Sweden Central. PostgreSQL `17.12 (Azure HorizonDB (c93b5fc5a38)(release))`. One pool: Intel Gen 1, 2 vCores, 1 node, HA Disabled (2 nodes, AnyZone, for the scale test only).
- **Extensions:** `azure_ai` 2.5.7, `pg_durable` 0.2.9, `age` 1.8.1, `pg_textsearch` 1.5.1, `pg_cron` 1.6, `vector` 0.8.7, `pg_diskann` 0.7.7.
- **Models (AI Model Management):** gpt-5.4 (`default-chat`), text-embedding-3-small at 1536 dimensions (`default-embedding`), Cohere-rerank-v4.0-fast (`default-reranker`).
- **Tooling:** az 2.90.0, `az horizondb` 1.0.0b14, Bicep 0.50.24, psycopg 3.
- **Foundry side:** AIServices S0 with agent network injection, source-code hosted agents on `python_3_13`, azure-identity 1.27.1, psycopg 3.3.11.

All data, names and scenarios are fictional. Full raw evidence (scripts, Bicep, deployment logs, latency CSV) is available on request.
