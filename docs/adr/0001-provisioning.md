# ADR 0001: Management API version and provisioning approach (Bicep + hook), app database `postgres`

- **Status:** Proposed (2026-12-28). Measured in spike 1. Accept at the end of milestone 1.
- **Evidence:** `docs/BLOG_NOTES.md`, 2026-12-28 entries for pre-flight and spike 1; `spikes/01-provision/`.
- **Changes the brief:** yes, the app database name and the order of provisioning.

## Decision

1. **API `2026-10-01-preview`** for every `Microsoft.HorizonDb` resource, pinned until a stable version exists. **Bicep ≥ 0.50.24**: 0.47.16 has no HorizonDB types (BCP081), so nothing gets validated at build time.
2. **One Bicep template, run twice the first time.** `clusterExists` is detected by the deploy script.
   - **First run:**
     - cluster with `aiModelManagement: Disabled` (Enabled at creation fails: `OperationNotSupported ... headless cluster (AI Model Management requires at least one read-write pool)`);
     - then pool → firewall → `authentications/microsoftEntra` → Entra admin → `authentications/passwordMethod {state: Disabled}`;
     - then a module re-PUTs the cluster with `aiModelManagement: Enabled` (~11.4 min);
     - the parameter group is written **last**.
   - **Later runs:** the cluster is declared `Enabled` and the pool declares the custom parameter group. A no-change re-run took 401 s, all `Succeeded`, with **no server restart**.
3. **One idempotent hook** for what Bicep can't express. On a first run it attaches the custom parameter group to the pool (pool creation accepts only the default group), waits for `syncStatus = InSync`, and verifies with `SHOW`. It calls `POST .../restart` only if `syncStatus` is `PendingReboot`. In our runs the service restarted by itself.
4. **The parameter group is written last, and changed rarely and deliberately.** Measured: attaching a group, or changing a static value in an attached group, **restarts the pool by itself** (`applyMethod: PendingReboot` notwithstanding). While it restarts the cluster is `Updating`, and any parallel cluster write fails with `ClusterNotReady`. Treat every parameter-group change as a planned restart.
5. **App database = `postgres`.** AI Model Management registers the managed models (`default-embedding`, `default-chat`, `default-reranker`, keyless) **only in database `postgres`**. A second database gets none, even after a Disable/Enable cycle. Using models in another database requires BYOM with a `subscription-key`, which non-negotiable 2 forbids. So:
   - `pg_durable.database = postgres` and `cron.database_name = postgres`, which are also the defaults; we declare them explicitly anyway;
   - schemas, not databases, separate the app: `ops` for fault data, `graph` for AGE, `audit` for audit rows. The `public` schema has `CREATE` revoked;
   - the `pgaadauth_*` role functions are in `postgres` too, so role migrations and app migrations run in the same database.
6. **Endpoints come from `GET {cluster}/endpoints`.** Cluster and pool GETs carry no FQDN.

## Consequences

- First deployment takes about 28 min wall clock, plus about 2.5 min for the hook. A re-run takes about 7 min.
- Disabling AI Model Management drops `azure_ai` from `postgres`, including the model registry, so pipelines would break. The template never declares `Disabled` on an existing cluster.
- Admin tools and the app share database `postgres`. The blog must explain why.
- The custom parameter group's allow list must stay complete (it replaces the default list). Today it's `vector,pg_diskann,azure_ai,pg_durable,age,pg_textsearch,pg_cron`.
