# ADR 0008: The web UI is served by the API, signs in with PKCE, and shows where each answer came from

- **Status:** Proposed (2026-12-28)
- **Changes the brief:** no. BRIEF section 4 asks for "a small front end: record, live status, evidence, approve or
  reject". This ADR says where it runs and how it signs in. Voice stays in milestone 5.

## Decision

1. **Hosting.** Three static files (`app/api/aegeanops_api/web/`) are served by the existing API Container App at
   `/` and `/static/`. No new Azure resource, no second origin and no CORS.
2. **Sign-in.** OAuth 2.0 authorization code flow with PKCE, written in about 60 lines of browser code against Entra
   ID v2. The existing app registration `aegeanops-api-m4` gets a redirect URI on the **SPA** platform
   (`scripts/entra-app.sh spa`, re-applied by `api-deploy.sh`). There is no secret, no certificate and no library.
   `/config.json` serves the tenant and client IDs, which are public identifiers. Tokens live in `sessionStorage`, so
   they are scoped to the tab.
3. **Headers.** The UI's responses carry a strict CSP:
   - `default-src 'none'`, with `script-src` and `style-src` set to `'self'`;
   - `connect-src` allows only `'self'` and `login.microsoftonline.com`;
   - `frame-ancestors 'none'`;
   - no inline script or style.

   All responses carry `nosniff`, `no-referrer` and `Server-Timing`. Server-Timing reports the time the API spent in
   HorizonDB and the number of calls, measured in `run()`.
4. **Untrusted text.** Transcripts, model output and tool arguments are only ever set with `textContent`. A unit test
   fails the build if `app.js` uses `innerHTML`, `insertAdjacentHTML`, `eval` or `new Function`.
5. **Reads.** The UI reads only through new typed, read-only, `SECURITY INVOKER` functions that only `api_writer` may
   call (migrations 0016 and 0017, tested in `tests/integration/test_ui_reads.py`): `list_vessels`, `fault_detail`,
   `recent_faults`, `desk_stats`, `component_graph` (one Cypher traversal) and `proposal_detail`. No new write path.
   Approve and reject use the routes from ADR 0007.
6. **Triage progress.** `POST /faults/{id}/triage/stream` returns the same triage as NDJSON, one line per agent step,
   so each agent's result and tool trace appear as they arrive. An agent failure becomes an error event, not a
   broken stream. `POST /faults/{id}/triage` is unchanged for scripts.

## Why

- **Static Web Apps or a second Container App:** one more resource and one more origin. Nothing in the demo needs it.
- **MSAL.js from a CDN:** a third-party script on a page that approves stock reservations. MSAL Browser is the
  supported library, and it remains the fallback if the hand-written flow causes trouble. The flow here is the
  documented SPA code-plus-PKCE exchange with nothing else on top.
- **Container Apps built-in auth (Easy Auth):** the server-side code flow needs a client secret or a federated
  credential setup, and the API would still have to validate the same token. We want no secrets.
- **The UI as evidence:** search results show each hit's BM25, vector and exact-code ranks. The intake view shows the
  enrichment delay measured in the database. Each panel shows the measured HorizonDB time. The demo's claim, one
  cluster doing the search, graph, pipeline and transactional jobs, is shown with numbers taken from the running
  system.

## Consequences

- One image ships the API and the UI, and a UI change is an API deploy (`scripts/api-deploy.sh`, about 90–115 s
  measured on 2026-12-28).
- The SPA redirect URI follows the API URL, so a recreated Container App environment needs `entra-app.sh spa`
  (done by `api-deploy.sh`).
- Interactive sign-in by a human was not exercised by the automated test. The headless run injected an Azure CLI
  token for the same scope, and separately confirmed that the real sign-in button reaches the Entra sign-in page
  with no AADSTS error. The first human sign-in may show a consent prompt for `Faults.ReadWrite`. If the tenant blocks
  user consent, an admin has to grant it once.
