# CHALLENGE: BRIEF.md checked against the documentation

Checked on **2026-12-28**, against Microsoft Learn, the Bicep/ARM template reference and the Azure Retail Prices API. Nothing has been deployed yet. Every item here comes from documentation, not from a run. The spikes either confirm each one or overturn it.

Labels:

- **WRONG**: the brief contradicts the current docs.
- **OUTDATED**: true when written, superseded now.
- **RISK**: plausible, but likely to break or cost us.
- **GAP**: the docs don't answer it; a spike must.
- **OK**: confirmed.

## Top 10, in order of impact

| # | Label | Finding | Consequence |
|---|---|---|---|
| 1 | RISK | `pg_durable`, `age` and `pg_textsearch` all need `shared_preload_libraries` plus a **customer-initiated pool restart**. In API `2026-10-01-preview`, a pool **can't be created with a custom parameter group**. | Bicep alone can't produce a working cluster. We need a post-provision hook: create the parameter group, attach it, restart, wait. Spike 1 becomes "Bicep + hook". |
| 2 | RISK | The brief gives agent B write access to reserve parts. Any LLM-driven identity with write grants can be prompt-injected into using them. | Proposal: agent B can only **propose**. The reservation runs in the API, triggered by the human click, through a `SECURITY DEFINER` function that requires an approval row. See E4. |
| 3 | GAP | Hosted agents authenticate as a Foundry **agent identity**, created at deploy time and issued by a token service. HorizonDB documents users, groups, service principals and managed identities. Nothing says whether an agent identity can be mapped to a database role. | This is the core question of spike 4. The fallback (the API as data gateway) should be designed now, not improvised. |
| 4 | RISK | A hosted agent can't reach a firewalled HorizonDB without Foundry VNet injection plus a HorizonDB private endpoint. Injection **must be set when the Foundry account is created** and can't be changed. Teardown needs a purge before the VNet is deleted. | Spike 4 builds a throwaway Foundry account. `azd down` must handle the purge. One doc says the setup may need our own Cosmos DB, AI Search and Storage, another says it doesn't; that conflict decides the cost. |
| 5 | OUTDATED | Spike 1's premise. The docs now use API `2026-10-01-preview`, and the ARM quickstart creates `clusters`, `pools`, `authentications` and `firewallRules` as separate resources. | Spike 1 is lower risk than the brief assumes, apart from item 1. |
| 6 | OK/GAP | Spike 2 is mostly answered: `properties.aiModelManagement: 'Enabled'` exists in Bicep and REST. Still unknown: whether the portal's terms-of-use step blocks the API path. | Spike 2 shrinks to one deployment property and one recorded result. |
| 7 | RISK | HorizonDB **AI pipelines are themselves in preview** (the doc has a "Limitations during preview" section, `pg_durable` is 0.2.9). The brief lists only AI Model Management and graphs as preview. | The blog must say so. |
| 8 | RISK | Fields from `ai.extract_step()` land only in `metadata` JSONB. If `severity` is extracted, it isn't a real column, so DiskANN can't filter on it. | Choose: severity comes from the technician or API (recommended), or a `STORED` generated column on the sink (spike 3 tests whether the sink accepts it). |
| 9 | RISK | The read-only endpoint is **not a security boundary**. With no reader node (for example after a failover), it connects to the writer and "can also write data". | Read-only must be enforced by role grants, never by which endpoint a role connects to. |
| 10 | RISK | The `on_change` trigger runs inside the source INSERT. In `azure_ai` 2.3.2, pausing a pipeline made source INSERTs fail. | If that still happens in 2.5.6, a pipeline fault blocks fault intake. Spike 3 tests it. |

## A. Status, versions, regions

| Brief claim | Label | What the docs say | Source |
|---|---|---|---|
| "HorizonDB is generally available" | OK | GA in the November 2026 release (announced 18 Nov 2026). | release notes; partner announcement |
| Spike 1: "older cluster shape in `2026-05-01-preview`" | OUTDATED | Template versions: `2026-01-20-preview`, `2026-05-01-preview`, `2026-10-01-preview`. The quickstart uses `2026-10-01-preview` with separate child resources. | quickstart-create-cluster; templates/microsoft.horizondb/clusters |
| (implied) a GA service has a GA API | RISK | **No non-preview management API version is listed.** A GA service is managed through a preview API, and its schema can still change. | template reference |
| "AI Model Management … still in preview" | OK | AIMM is public preview. | ai-model-management |
| "knowledge graphs are still in preview" | GAP | The AGE tutorial isn't marked preview. Pipeline graph sinks may be. | build-knowledge-graph |
| (missing) AI pipelines status | RISK | Pipelines carry a "Limitations during preview" section: `doc_id` is batch-local, `ai.status().total_processed` can stay 0, and state isn't portable across `pg_durable` major versions. | ai-pipelines |
| PostgreSQL 17 | OK | 17 is GA. 18 is preview. | version policy |
| Sweden Central | OK | HorizonDB, hosted agents (with private VNet), MAI-Transcribe-2/2.5 and MAI-Voice are all listed for Sweden Central. | each service's region table |
| `azure_ai` 2.5.6 or later | OK | PG17 ships `azure_ai` 2.5.6. Check `extversion` after `CREATE EXTENSION`. | extensions by engine |

## B. Provisioning, identity, cost (spikes 1 and 2)

**B1. RISK: parameter groups and restarts break pure Bicep.**
`shared_preload_libraries` must include `pg_durable`, `age` and `pg_textsearch`, plus `pg_cron` if we schedule catch-up runs. That parameter is static. Pool docs: "Static parameter changes always require a customer-initiated pool Restart … Stop followed by Start and scheduled maintenance do not apply pending parameter changes."
In `2026-10-01-preview`, "customer-created parameter groups are not accepted during [pool] creation."
So the sequence is:

1. Create the pool with the default group.
2. `PUT Microsoft.HorizonDb/parameterGroups`.
3. PUT/PATCH the pool to reference that group.
4. Restart the pool (an action, not a resource).
5. Wait for `syncStatus = InSync`.

Steps 4 and 5 can't be expressed in Bicep, so they go in an azd `postprovision` hook. The `az horizondb` CLI extension is preview and isn't installed here yet.

**B2. RISK: our custom group replaces the extension allow list.**
The portal's "Enable AI features" adds `vector` and `pg_diskann` to `azure.extensions`. Through REST, the docs say "if they aren't in the allow list … allow them". Our parameter group must list every extension we use: `vector`, `pg_diskann`, `azure_ai`, `pg_durable`, `age`, `pg_textsearch`, `pg_cron`. `azure.extensions` is dynamic, so it needs no restart.

**B3. GAP: Entra-only without a local admin.**
The portal offers "Microsoft Entra authentication only" at creation. The REST request order lists `authentications/passwordMethod` (step 4) before `authentications/microsoftEntra` (step 5). It doesn't say whether step 4 can be skipped.
Spike 1 deploys **without** `passwordMethod` and records the outcome. If a password is mandatory, it's generated in the deployment, never output or stored, and password auth is then disabled. That fallback must be recorded in an ADR.
Entra admin operations also "require a pool", so they need an explicit `dependsOn`.

**B4. GAP: how to connect with a token, and how to create roles.**
The HorizonDB Python quickstart shows only password login. Learn has no HorizonDB example for:

- the **token audience or scope**;
- the **SQL to create a role for an Entra principal**. Flexible Server uses `pgaadauth_create_principal`; HorizonDB is undocumented.

Spike 1 has to find both.

**B5. WRONG for us: BYOM model registration stores keys.**
`model_registry.model_add(..., 'subscription-key', '<key>')` puts an endpoint key in the database. That breaks non-negotiable 2. Use AI Model Management's managed models only. Use BYOM only if an Entra auth type is documented and proven.

**B6. GAP: "minimum is 2 vCores and there is no burstable tier".**
The docs don't state a minimum. Pool `nodeCount` is 1–16. HA must be `Disabled` for 1 node, and `AnyZone` or `ZoneRedundant` for 2 or more.
The Retail Prices API lists a **"1 vCore Free Tier"** meter for HorizonDB in Sweden Central (EUR 0.00) that no doc explains. Spike 1 calls the capabilities API (`GET …/locations/swedencentral/capabilities`) and records the real minimum. Section 12 of the brief stays unpublished until then.

**B7. RISK: zone-redundant HA can fail on capacity.**
"If required cross-zone capacity is unavailable, the operation fails." For the demo pool, use `AnyZone`. Switch to `ZoneRedundant` only if the failover story needs zones, and record which one we used.

**B8. OK: compute price.**
Retail Prices API, 2026-12-28, Sweden Central, EUR:

| Meter | Price |
|---|---|
| Compute | 0.1832 per vCore-hour |
| Storage | 0.2357 per GB-month |
| Backup | 0.1085 per GB-month |

2 nodes × 2 vCores × 24 h = **EUR 17.59/day**, matching the brief. The source is now first-party.
Still unknown: whether a *stopped* pool stops compute billing (the docs say stopping "deallocates runtime compute"). Measure it with Cost Management.

**B9. RISK: the endpoint is not a security boundary.**
See top item 9. Every agent role gets `SELECT`-only grants (or `EXECUTE` on specific functions), whichever endpoint it uses.

## C. In-database pipeline (spike 3)

**C1. RISK: `pg_durable` and pipelines.**

- `pg_durable` needs `shared_preload_libraries` and a restart.
- One doc says to enable it "if your cluster supports it", which hints that it isn't on every cluster.
- `ai.run()` **rejects superuser callers**, so the pipeline owner must be a non-superuser role.

**C2. GAP: who runs the trigger.**
When the API's least-privilege role inserts into `fault_reports`, which role's privileges does the `on_change` trigger use to start the durable run? Spike 3 inserts as the least-privilege role.

**C3. RISK: intake coupled to pipeline health.**
See top item 10. Spike 3 runs these checks on 2.5.6:

- pause the pipeline, then INSERT;
- break the model alias, then INSERT.

If either blocks the INSERT, we switch to a `manual` trigger plus a `pg_cron` catch-up. Intake would then never depend on the pipeline.

**C4. RISK: extracted values are JSON only.**
The brief already says filter values must be real columns. It doesn't say where `severity` comes from.

- `vessel_class`, `engine_model` and `reported_at` are known to the API, so they're source columns. The sink copies them when it has columns with the same names.
- `severity`: **recommended** is that the technician or API sets it, so code decides. The alternative is a `STORED` generated column `metadata->>'severity'` on the sink; it's unknown whether the pipeline's insert accepts that.

**C5. RISK: extraction isn't exactly-once.**
"Retries and changed-row reruns can repeat the billable invocation." With gpt-5.4 at EUR 2.2788 per 1M input tokens and EUR 13.673 per 1M output tokens, each extraction costs roughly **EUR 0.004**. That assumes 600 input and 200 output tokens and ignores reasoning tokens. Not measured: TODO.
For the 10,000-row seed, **don't extract**: the seed has deterministic structured fields, so embed only. Measure before any backfill.

**C6. RISK: runs don't queue.**
Changes made during an active run don't queue another run. In a live demo, two reports in quick succession can leave the second unprocessed until something else triggers a run. The fix is a `pg_cron` catch-up `ai.run()` (pg_cron 1.6.8 is available and needs preload). Spike 3 measures it with a burst of inserts.

**C7. OK, plus missing detail: silent failures.**
The brief's non-null check is right. Also:

- a wrong model alias or key "can appear as empty output rather than as an error";
- `ai.status().total_processed` can stay 0, so use `ai.pipeline_runs.rows_processed`;
- the model aliases "aren't guaranteed to exist on every instance", so check `model_registry.model_list_all()` first.

**C8. OK: brief rules confirmed by the docs.**
All confirmed verbatim:

- the same-table rule for DiskANN filters;
- the opaque-function fallback;
- `metadata` JSONB;
- no `chunk_step` (it gives a batch-local `doc_id` and drops source columns);
- pre-created sink with a PK and `on_conflict`;
- missing sink column means silent drop;
- `incremental_column` is mandatory, even for `manual`;
- `on_change` skips existing rows;
- writer-only management;
- `ai.search()` has no predicate argument.

**C9. RISK: DiskANN details that affect the benchmark.**

- Spherical quantization trains on the vectors present when the index is created, and it's recommended above about 1M rows. At 10,000 rows, use a plain `diskann` index. Build it after seeding.
- The advanced-filter settings (`diskann.*`) are only visible after the library loads **in that connection**. Query a DiskANN-indexed table first, or `SET` fails.
- The default `diskann.iterative_search = relaxed_order` can return rows out of order. Recall@10 must use `strict_order` or re-sort.

**C10. RISK: `pg_textsearch`.**
It indexes **one text column per BM25 index**, and needs preload plus the allow list. The docs disagree on the version: the hybrid page says 1.3.1, the extension list says 1.5.1. Record `extversion`.
For `ai.search()` hybrid mode: "can return results from only one retrieval method if the other index is unavailable". Test that both legs actually contribute.

## D. Graph

**D1. OK, with additions.**
Apache AGE is available. It needs `age` in `shared_preload_libraries`, and its queries need `ag_catalog` on `search_path`. Loading the graph deterministically is right: the docs' own advice is to skip LLM deduplication for controlled vocabulary.
GAP: does `cypher()` run on a reader node? That's tested in milestone 3.

## E. Agents, identity, networking (spikes 4 and 5)

**E1. GAP: agent identities.**
Each hosted agent gets a dedicated Entra *agent identity* when it's deployed. Code gets tokens through the hosted-agent token service: `ManagedIdentityCredential` and `DefaultAzureCredential` work, `WorkloadIdentityCredential` doesn't. The project's managed identity isn't available to agent code.
Foundry docs warn about "Microsoft Graph lookup issues with agent identity service principals" in role assignments. If HorizonDB's role creation looks principals up in Graph, it may reject them.
Also unknown: whether a new agent version keeps the same identity. Database role mapping must run **after** agent deployment, in a hook.

**E2. RISK: network path.**
HorizonDB has IP firewall rules or Private Link. Without VNet injection, hosted-agent outbound traffic has no stable IP. "Allow Azure services" would open the firewall to every Azure tenant's traffic; even with Entra-only login, we shouldn't ship that.
Path: Foundry with BYO VNet injection, plus a HorizonDB private endpoint in the same VNet. Constraints:

- the subnet is delegated to `Microsoft.App/environments`, /27 or larger;
- injection is set **only at Foundry account creation** and can't be changed;
- no private endpoint addresses in `192.168.0.0/24`;
- avoid `172.30.0.0/16` and `172.31.0.0/16`;
- private DNS zone `privatelink.horizondb.azure.com`;
- teardown must purge the Foundry account before deleting the VNet, and the service association link must be gone.

One doc says VNet injection needs Standard setup with our own Cosmos DB, AI Search and Storage, which costs real money. A newer networking-options page offers "platform-managed data resources". Confirm before creating anything.

**E3. RISK: credential rules.**
"Keep tokens out of the sandbox" credential rules substitute tokens on HTTP calls to approved destinations. A PostgreSQL connection uses the token as a wire-protocol password, so this almost certainly can't apply. Don't enable credential rules on agents that talk to the database. GAP: confirm.

**E4. RISK: the write boundary is too wide.**
The brief makes agent B the only database writer and has it reserve parts and open work orders. A human click is required, but the grant would still let an LLM-driven process perform the write, which weakens non-negotiables 3 and 4. Proposal (ADR in milestone 1):

- Agent B gets `EXECUTE` only on `propose_repair(...)`, which inserts a `pending` proposal row. No table grants.
- The commit `approve_and_reserve(proposal_id, approval_id)` is a `SECURITY DEFINER` function. Only the **API's** role (its managed identity) may run it.
  - It checks for an `approvals` row created by the API from an authenticated human click.
  - It does the conditional stock `UPDATE`, the reservation, the work order and the audit row in one transaction.
  - It refuses if the approver is the proposing identity.
- No agent identity holds a grant that can reserve stock. The database enforces this, not a prompt.

This also simplifies spike 4: agent B's write is a single INSERT into proposals.

**E5. OK: harness.**
`create_harness_agent` is released. Background agents, looping and file access are still **experimental**, so spike 5 stands. The docs warn that child agents can return prompt-injection content to the parent, so treat subagent output as data.

**E6. RISK: hosted-agent cost.**
Billing is per session, on allocated (not used) CPU and memory, including idle time before suspension. Prices: EUR 0.0997 per vCPU-hour plus EUR 0.0118 per GiB-hour. Set the idle timeout low (the minimum is 2 min), and stop sessions after each scenario run.

## F. Speech (spikes 6 and 7, not milestone 1)

**F1. GAP: Entra for Speech.**
The MAI-Transcribe and MAI-Voice prerequisites use the Speech resource **key**. Non-negotiable 2 needs Entra: a custom subdomain plus a token. Verify that the fast transcription `enhancedMode` path and the MAI-Voice path accept an Entra token.

**F2. Status and language facts.**

| Model | Status and facts |
|---|---|
| MAI-Voice-2.1 | **Public preview** (the brief marks only Transcribe as preview). 23 languages. Served "globally", routed across regions including Sweden Central, so audio may be processed outside Sweden. Low impact with synthetic data, but state it. |
| MAI-Transcribe-2.5 | Supports Greek (`el`). Phrase list up to **10,000 words** (MAI-Transcribe-2: 200 keywords). Fast transcription works on files, not streams; streaming is a separate preview model, MAI-Transcribe-2-Streaming. Preview status not confirmed: GAP. |

GAP: is a Greek MAI-Voice voice in the prebuilt list?

**F1/F2 update (2026-12-29, spike 6).**
- **F1 closed:** both MAI paths accept a plain Entra bearer token on the Foundry account's custom subdomain, with no key. The text-to-speech path is `/tts/cognitiveservices/v1`; the REST sample's `/cognitiveservices/v1` gives 404 (BLOG_NOTES).
- **Greek, closed:** the MAI-Voice prebuilt list has **no Greek voice**, so the demo is English. MAI-Transcribe-2.5 lists `el`, so Greek voice-in remains possible, but with no Greek read-back.
- **New finding:** without a phrase list, MAI-Transcribe-2.5 drops the hyphens in part numbers and alarm codes, so the API sends one built from the database. Even with it, a quantity spoken next to a code ("10 x HP-4479") came back as "10x HP4479".

**F3. GAP: MAI-Thinking-1.**
Its retirement date (2 March 2027) wasn't checked. A price meter exists.

## G. Benchmark

- **G1. RISK.** A second reader means 3 nodes, which needs your approval, as the brief says. A dedicated read pool isn't available ("one compute pool per cluster").
- **G2. GAP.** The Retail Prices API returns EUR 0.00 for `text-embedding-3-small`. Any embedding cost estimate for 1M rows is TODO until it's checked against the pricing page or measured from a 1,000-row run.
- **G3.** The marketing numbers ("five-second failover", "low double-digit milliseconds on millions of rows") are claims to test, not inputs.

## H. "When to deploy" claims (brief section 12)

| Claim | Status |
|---|---|
| Readers in another region not supported | OK (no cross-region readers) |
| No built-in PgBouncer | OK |
| No VNet injection, Private Link only | OK |
| Backups up to 35 days | OK |
| Minimum 2 vCores, no burstable tier | GAP (B6) |
| Several data stores worth merging | Opinion; the demo is the evidence |

## Proposed changes to BRIEF.md

These are listed here, not applied, because the brief is yours.

1. Spike 1 covers "Bicep + post-provision hook for parameter group and restart". Pin `2026-10-01-preview`.
2. Spike 2 merges into spike 1 (`aiModelManagement: 'Enabled'` at create). The only open question is the terms prompt.
3. Add to section 5:
   - the `shared_preload_libraries` list;
   - "the pipeline owner is a non-superuser role";
   - "severity is set by the API, not extracted";
   - "seed history is embedded, not extracted".
4. Section 4 table:
   - agent B becomes "propose only";
   - the API identity executes the reservation;
   - read-only is enforced by grants, not endpoints.
5. Section 6:
   - spike 3 adds "INSERT behaviour when the pipeline is paused or broken" and "burst of inserts";
   - spike 4 adds "agent identity → DB role mapping" and "network path via Foundry VNet injection + private endpoint".
6. Section 12: mark AI pipelines and MAI-Voice-2.1 as preview.

## Sources (fetched 2026-12-28)

- learn.microsoft.com/azure/horizondb/overview/overview
- …/configure-maintain/quickstart-create-cluster
- …/ai/ai-model-management, …/ai/ai-pipelines, …/ai/hybrid-search, …/ai/vector-index-diskann, …/ai/build-knowledge-graph
- …/graph/build-knowledge-graph-ai-pipelines
- …/security/security-microsoft-entra-authentication, …/security-microsoft-entra-how-to-configure, …/security-user-assigned-managed-identities
- …/extensions/how-to-allow-extensions, …/concepts-extensions-versions, …/concepts-extensions-by-engine
- …/connectivity/connect-python, …/release-notes/release-notes
- learn.microsoft.com/azure/templates/microsoft.horizondb/clusters, /clusters/pools, /parametergroups
- learn.microsoft.com/azure/foundry/agents/concepts/hosted-agents, …/hosted-agent-token-service, …/agent-identity, …/limits-quotas-regions, …/networking-options
- learn.microsoft.com/azure/foundry/agents/how-to/virtual-networks, …/manage-hosted-agent
- learn.microsoft.com/agent-framework/concepts/harness, …/agents/background-agents
- learn.microsoft.com/azure/ai-services/speech-service/mai-transcribe, …/mai-voices
- prices.azure.com/api/retail/prices (EUR, swedencentral), queried 2026-12-28

## Correction added 2026-12-28 (after spike 1)

**B10. RISK, missed in the first pass: power operations aren't available in Sweden Central.**
Stop, Start and Restart work only in India South Central, Japan East, Canada Central, Korea Central, West US 2, West US 3 and Central US (how-to-start-stop-restart-compute). In Sweden Central, `POST .../stop` returns `PowerOperationNotEnabled`.

- The brief's cost guard ("stop the pool when idle") can't work in the brief's region. An idle cluster costs about EUR 8.79 per node per day until it's deleted.
- Options: delete and recreate between work sessions (about 30 min, and data must be re-seeded deterministically), keep it running for a bounded time, or move the database to a region with power operations. Moving the database would split it from Sweden Central's speech and hosted agents. That's a decision for the owner.
