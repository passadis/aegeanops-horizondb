# ADR 0007: Human sign-in for the API, and the API orchestrates the agents

- **Status:** Proposed (2026-12-28)
- **Changes the brief:** no. It fills in how ADR 0005's "authenticated human" and ADR 0004's two agents meet.

## Decision

1. **Human sign-in.** One Entra app registration, `aegeanops-api-m4` (`scripts/entra-app.sh`): single tenant, v2 access
   tokens, one delegated scope `Faults.ReadWrite`, no client secret or certificate. The Azure CLI is pre-authorized
   as a client, so a signed-in engineer gets a token with `az account get-access-token --scope api://<id>/Faults.ReadWrite`;
   a web front end gets its own SPA redirect URI later.
2. **What the API accepts.** Signature against the tenant's JWKS, issuer, audience, expiry, `tid`, a delegated `scp`
   containing `Faults.ReadWrite`, and an `oid`. App-only tokens (`idtyp=app` or no `scp`) are refused, so no service
   identity can act as the human (`app/api/aegeanops_api/auth.py`, unit-tested).
3. **Approver identity.** The API passes the token's `oid` to `ops.record_decision`; the request body cannot carry an
   approver (Pydantic `extra="forbid"`). The database refuses an approver listed in `ops.service_principals` (the
   API and agent identities, written by `infra/hooks/map_identities.py`) and the proposer itself (migration 0014).
4. **Orchestration.** `POST /faults/{id}/triage` invokes agent A (`fault-desk`, `agent_read`) and passes its typed
   output to agent B (`parts`, `agent_propose`) as delimited data. The API's managed identity holds only
   **Foundry Agent Consumer** on the project. The result is at most one pending proposal; approval is a separate
   human call.

## Why

- A database can't verify a JWT. The API is the trust boundary for "who is the human", and the database enforces
  what it can see (not a service identity, not the proposer, single use, stock under lock).
- Orchestrating in the API keeps each agent single-purpose with one database role, and keeps the hand-off between
  them in code we can test, not in a model's tool choice.

## Consequences

- One tenant object to clean up at the end (`scripts/entra-app.sh delete`).
- The API is on the triage path, so triage latency is A + B in series (measured in BLOG_NOTES).
- UNVERIFIED: whether a hosted agent's `instance_identity` object ID could also appear as a user `oid`; the
  service-principal list makes the check independent of that.
