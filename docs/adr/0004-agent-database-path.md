# ADR 0004: Agent → database path: each hosted agent logs in as its own Entra agent identity over Private Link

- **Status:** Accepted (2026-12-28, by the project owner). Spike 4 passed; the fallback in PLAN-M1 (API as data gateway) isn't needed.
- **Changes the brief:** partly. The brief assumed agents connect directly; it didn't say how the identity maps or how the network is set up.
- **Context:** `docs/PLAN-M1.md` spike 4; CHALLENGE E4; ADR 0002 (Entra-only); ADR 0005 (write boundary). Evidence: `spikes/04-agent-db/`, BLOG_NOTES 2026-12-28 (spike 4).

## Decision

1. **Identity.** Each hosted agent connects to HorizonDB with the Entra **agent identity** Foundry creates for it (`instance_identity.principal_id`). In code it uses `ManagedIdentityCredential().get_token("https://ossrdbms-aad.database.windows.net/.default")`. No secret, no shared project identity, no credential rules on the agent.
2. **Mapping.** A post-deploy hook (idempotent) reads `GET {project}/agents/{name}` → `instance_identity.principal_id`. Then, in database `postgres`, it runs `pgaadauth_create_principal_with_oid(<role>, <principal_id>, 'service', false, false, <tenant>, false)`, with validation **on**. It grants that login role exactly one NOLOGIN group role:
   - agent A (search/triage): `agent_read`, SELECT on the search tables only;
   - agent B (parts): `agent_propose`, EXECUTE on `ops.propose_repair()` only (ADR 0005).
   - The hook also revokes the admin's automatic membership in the new login role (side effect of `pgaadauth_create_principal_with_oid`).
3. **Lifetime.** The mapping is made once per agent, not once per version: the identity stayed the same across versions (measured). Deleting and recreating an agent creates a new identity, so the hook must run again.
4. **Read-only is enforced by grants.** The reader uses the read-only endpoint but relies on its grants: with one node the read-only endpoint reaches the writer (`pg_is_in_recovery() = false`, measured again in spike 4).
5. **Network.** The Foundry account is created with agent network injection (`networkInjections[scenario=agent]`, fixed at creation) into `snet-agents` (/24, delegated to `Microsoft.App/environments`, `172.20.0.0/16`). The cluster is reached through two private endpoints (cluster name → read-write, pool name → read-only), with zone `privatelink.horizondb.azure.com` linked to the VNet. Foundry inbound public access stays on (Entra only, local auth disabled) so the team can deploy from laptops. Turning it off is a milestone-5 hardening item.
6. **Packaging.** Agents are deployed from **source code** (`code_configuration`, `python_3_13`, `dependency_resolution: bundled`), so no container registry is needed. This overrides CLAUDE.md's "Python 3.12 for containers" for agents only, because source deploy offers 3.13 and 3.14 only. The API container stays on 3.12.
7. **Session reuse.** Callers (the orchestrator) reuse an agent session through the `agent_session_id` query parameter. A call without it starts a new sandbox: measured 4.9–7.2 s against 1.15–1.33 s warm.

## Consequences

- Agents never hold a write grant beyond `propose_repair`. A prompt-injected agent B can at worst add a pending proposal recorded under its own login role (`proposed_by = session_user`, measured).
- The fallback in PLAN-M1 (API as data gateway for agent reads) isn't needed. The API still owns every commit (ADR 0005).
- Agents connect fresh per invocation in the spike (0.21–0.33 s per connect). Milestone 4 adds a per-sandbox connection reuse and measures it.
- Foundry account creation with network injection took 8 min 59 s and the project another 12 min 12 s. Teardown needs delete **and purge** before the VNet can go (see BLOG_NOTES).
- The cluster's FQDNs change when it's recreated (it's deleted between sessions), so agent environment variables are set at deploy time from `GET {cluster}/endpoints`. A recreated cluster means a new agent version with the new hosts (the identity stays), plus running the mapping hook again, because the database roles went with the old cluster.

## Not decided here

- Connection pooling inside the sandbox, and how many sessions the orchestrator keeps warm: milestone 4.
- Disabling HorizonDB public access once the API also runs inside the VNet: milestone 5.
