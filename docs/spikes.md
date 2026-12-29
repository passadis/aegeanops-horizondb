# Spike results

One section per spike. Each says: the question, the answer (yes / no / partial), the evidence (script and BLOG_NOTES entry), and the decision (ADR).

| # | Question | Status |
|---|---|---|
| 1+2 | Cluster, pool, Entra-only, AI Model Management from Bicep plus hook | **Done: partial yes** |
| 3 | Insert → extract → embed → searchable, latency and failure modes | **Done: yes, with privilege caveats** |
| 4 | Hosted agent → HorizonDB with its own Entra identity over Private Link | **Done: yes** |
| 5–8 | Milestone 2 onwards | — |

## Spike 1+2: provisioning, Entra-only, AI Model Management

**Question:** can a HorizonDB cluster with all the extensions we need, Entra-only auth and AI Model Management be provisioned from Bicep plus one idempotent hook, with no password anywhere?

**Answer: partial yes.**

- **Yes:**
  - Bicep (≥ 0.50.24) deploys the cluster, pool, firewall, Entra auth, Entra admin and `passwordMethod: Disabled`. No password is ever set.
  - The token audience is `https://ossrdbms-aad.database.windows.net/.default`.
  - All seven extensions install (azure_ai 2.5.7, pg_durable 0.2.9, age 1.8.1, pg_textsearch 1.5.1, pg_cron 1.6, vector 0.8.7, pg_diskann 0.7.7).
  - The managed models work keyless, with no terms-of-use step through the API.
  - A non-admin Entra role for a managed identity is created with `pgaadauth_create_principal_with_oid`, which is undocumented for HorizonDB.
  - A re-run is idempotent: 401 s, no restart.
- **Caveats:**
  - AI Model Management can't be enabled at cluster creation, so a second PUT follows after the pool (about 11.4 min).
  - Managed models are registered **only in database `postgres`**, so the app database is `postgres`.
  - Attaching or editing a parameter group **restarts the pool by itself**.
  - **Stop, Start and Restart aren't available in Sweden Central** (`PowerOperationNotEnabled`).

**Measured:**

| Operation | Time |
|---|---|
| First deploy, wall clock | 28.4 min |
| Hook (parameter-group attach + automatic restart) | 148 s |
| Scale-out 1→2 nodes (AnyZone) | 314 s |
| Scale-in 2→1 | 36 s |
| AI Model Management Disable | 45 s |
| AI Model Management Enable | 459 s |
| `ai.embed`, 1536 dimensions | 0.77 s |

The read-only endpoint reaches the writer when there's one node (`pg_is_in_recovery = false`) and the reader when there are two.

**Evidence:** `spikes/01-provision/`; BLOG_NOTES 2026-12-28 (pre-flight; spike 1 deployments 1–2; AI Model Management / parameter group; scale and stop).
**Decisions:** ADR 0001 (provisioning, app database `postgres`), ADR 0002 (Entra-only, roles, audience). CHALLENGE correction B10 (power operations).

## Spike 3: AI pipeline insert → searchable

**Question:** does an `on_change` extract → embed pipeline make a report searchable inside the database? How fast is it, and how does it fail?

**Answer: yes**, at p50 2.63 s, p95 2.94 s, max 3.71 s (n=20), with these caveats:

- the durable graph runs as the inserting role, so intake goes through a `SECURITY DEFINER` function owned by the pipeline owner;
- `df.start()` accepts only members of `azure_pg_admin`, so the pipeline owner must be one (needs the owner's decision);
- a 1 s burst of 10 rows needs a pg_cron catch-up (10/10 in 149 s);
- `ai.pause()` blocks intake (2.5.7);
- a bad model alias fails the run, not the insert, with no silent NULLs;
- a `STORED` generated column on the sink works;
- in the injection transcript, the extracted keys stayed within the field list and the `severity` column was untouched;
- `ai.status` and `pipeline_runs` counts agree (41 = 41);
- pipelines are visible only to their owner, not even to the admin.

**Evidence:** `spikes/03-pipeline/` (raw latency CSV in `results/`); BLOG_NOTES 2026-12-28 (spike 3, runs 1–3).
**Decision:** ADR 0003 (Proposed; point 3 needs the owner's decision).

## Spike 4: hosted agent → HorizonDB with its own Entra identity

**Question:** can a network-injected Foundry hosted agent log in to HorizonDB over Private Link as its own Entra agent identity, mapped to a least-privilege role? Is the identity stable across versions, and what do cold and warm calls cost?

**Answer: yes.**

- The token from `ManagedIdentityCredential` in the sandbox is the agent's own identity (`oid == instance_identity.principal_id`).
- `pgaadauth_create_principal_with_oid(..., 'service', ...)` maps it, with validation on.
- DNS resolves the private endpoints (172.20.1.4 RW, 172.20.1.5 RO).
- The reader can only SELECT. The proposer can only call `propose_repair`. Its proposals are recorded as `proposed_by = agent_probe_proposer`, and every direct write and `approve_and_reserve` fails with `42501`.
- The identity is **unchanged across agent versions**: v2 logged in without re-mapping.

**Measured:**

- Calls:
  - new session 4.9–7.2 s end to end;
  - very first call 12.1 s;
  - same session (`agent_session_id`) 1.15–1.33 s.
- In the sandbox: token 0.06–0.37 s (cached 0.001 s), connect 0.21–0.32 s.
- Foundry with network injection: 768 s to provision (project alone 12 min 12 s).
- Teardown has a strict order: private endpoints before the cluster; agents → project → account → purge → VNet (`legionservicelink`).

**Caveats:**

- Source-code deploy offers only Python 3.13 and 3.14.
- The cluster's FQDNs change on every recreation, so agents are redeployed with new environment variables. The mapping hook must also run again, because the roles live in the cluster.

**Evidence:** `spikes/04-agent-db/`; BLOG_NOTES 2026-12-28 (spike 4 research; subscription default; spike 4).
**Decision:** ADR 0004 (Accepted): agents connect directly as their own identity; the API-gateway fallback isn't needed.

## Spike 6: Speech with Entra only (2026-12-29)

**Question:** do MAI-Voice-2.1-Flash and MAI-Transcribe-2.5 accept a Microsoft Entra token on the existing Foundry account (`AIServices`, custom subdomain, `disableLocalAuth: true`), with no keys (CHALLENGE F1)?

**Answer:** yes, for both. A plain `Authorization: Bearer <Entra token>`, scope `https://cognitiveservices.azure.com/.default`, with the role Cognitive Services Speech User, worked on the first call. No role-propagation delay was seen.

- **Text to speech:**
  - Path: `https://<account>.cognitiveservices.azure.com/tts/cognitiveservices/v1`. 200 in 1,328 ms on the first call; `aad#<resourceId>#<token>` also gave 200 in 567 ms.
  - The path in Learn's sample, `/cognitiveservices/v1`, gave 404.
- **Transcription:**
  - Path: `…/speechtotext/transcriptions:transcribe?api-version=2025-10-15` with `enhancedMode.model = MAI-Transcribe-2.5`. 200 in 305–515 ms for 11.7 s of audio.
- **The phrase list decides the codes:**
  - Without it, `HP-4479`, `BT-117` and `HP-4471` came back as `HP4479`, `BT117` and `HP4471`. Our exact-code ranker matches hyphenated tokens, so those would miss.
  - With the three codes in the phrase list, all came back exact.

**Evidence:** `spikes/06-speech/`; BLOG_NOTES 2026-12-29 (spike 6).

**Decision:** no separate Speech resource and no keys. The API calls both paths with its managed identity. The phrase list is built from the database's part numbers, error codes and component codes (PLAN-M5).
