# ADR 0002: Authentication: Entra-only, how roles are created, token audience

- **Status:** Proposed (2026-12-28). Measured in spike 1. Accept at the end of milestone 1.
- **Evidence:** `docs/BLOG_NOTES.md`, 2026-12-28 entries for spike 1.

## Context

Non-negotiable 2 bans passwords. HorizonDB docs show password connections. They don't give the Entra token audience, and they have no SQL for non-admin Entra roles (CHALLENGE B3, B4).

## Decision

1. **No local admin, ever.** The cluster is deployed with no `administratorLogin`, and `clusters/authentications/passwordMethod` is declared `{state: 'Disabled'}`. Measured: accepted, and the cluster works Entra-only. No generated password is needed, so the generate-then-disable exception in CLAUDE.md doesn't apply.
2. **Admins are ARM resources.** `clusters/microsoftEntraAdministrators/{objectId}` in Bicep, deployed after `authentications/microsoftEntra` and the pool. The admin is `NOSUPERUSER` and a member of `azure_pg_admin`, and is used only for migrations and role management.
3. **App and agent roles are non-admin Entra roles created in SQL:**
   - They're created by a migration that runs as the Entra admin, connected to database **`postgres`**, the only database where `pgaadauth_*` exists.
   - Each call is `pg_catalog.pgaadauth_create_principal_with_oid(<role>, <objectId>, 'service', false, false, <tenantId>, false)`.
   - The role name equals the identity's display name (`id-aegeanops-api`). Grants are then given in the app database by role migrations in `db/`.
   - This function is **not documented for HorizonDB**; we rely on it, and BLOG_NOTES records it. If it disappears, the fallback is an ARM `microsoftEntraAdministrators` entry, but that grants `azure_pg_admin`, which non-negotiable 3 can't accept for agents.
4. **Token audience:** `https://ossrdbms-aad.database.windows.net/.default`, measured working. Clients get a fresh token for each new physical connection and recycle pooled connections before the token expires.
5. **Read-only is enforced with grants**, never by the endpoint (see CLAUDE.md).

## Consequences

- Role creation is SQL, so it's code-reviewed in `db/` like any other migration. The objectId comes from Bicep outputs, passed by the hook, and isn't committed.
- Logging in as a managed identity can only be tested inside Azure. That's the subject of spike 4 (agent identity) and milestone 2 (API container).
- We depend on an undocumented function. A HorizonDB update could change its signature: the 7-argument form already differs from Flexible Server's documented 5-argument form.
