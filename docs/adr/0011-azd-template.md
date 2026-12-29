# ADR 0011: Package the repo as an Awesome AZD template

- **Status:** Proposed (2026-12-29). The project owner asked for the evaluation and approved phase A: packaging with no
  Azure cost.
- **Changes the brief:** yes, in scope. Milestone 7 ("a clean `azd up` in a new resource group following only the
  README, then teardown") becomes the template's acceptance test, and the repo becomes a public azd template.

## Context

[Awesome AZD](https://azure.github.io/awesome-azd/docs/contribute/) accepts a template through a PR that adds an entry
to `website/static/templates.json` and a use case to `website/src/catalog/template-use-cases.json`. The review asks
that the template deploys with `azd up`.

Our deploy path was built for one environment, m4. It had a fixed subscription, resource group, cluster name and state
folder, and the deploying user's identity came from a local file. `azure.yaml` existed but was never run, and its
layer hooks pointed at paths that Learn says are resolved relative to the layer folder.

## Decision

1. **One settings resolver.** [scripts/azenv.py](../../scripts/azenv.py) is used by the shell scripts, the hooks and
   the Python tools.
   - **Environment name:** `AZURE_ENV_NAME` (azd), else `AEGEANOPS_ENV`, else `m4`.
   - **Value lookup order:** process environment (azd hooks get the azd `.env`), then the script state in
     `.azure/<env>/`, then azd's `.azure/<env>/.env`.
   - **Subscription:** always explicit: `AZURE_SUBSCRIPTION_ID`, or `AZ_SUBSCRIPTION`.
   - **The deploying user:** from `az ad signed-in-user show`, or `AZURE_PRINCIPAL_ID`.
2. **Resource names derive from the environment name.** The m4 defaults are unchanged.
   - A what-if of both layers against the live m4 environment showed no resource created or deleted (BLOG_NOTES
     2026-12-29).
   - The ACR name drops hyphens; `envName` is limited to 16 characters.
   - The `expires` tag defaults to 30 days from the deployment.
3. **azd hooks are small wrappers in `infra/hooks/`.** They call the same scripts as the path without azd.
   - **Core pre-provision (the first hook of `azd up`):** checks the region and the HorizonDB resource provider, tags
     the resource group, creates the Entra app registration (its IDs go to the azd environment for the Bicep), and sets
     the db layer's inputs: cluster name, whether it exists, the admin UPN, and the client IP for the firewall. These
     can't wait for a db-layer hook: azd resolves a layer's parameters before that layer's hooks run (phase B, run 1).
   - **Db post-provision:** records that the cluster exists, then runs `db-up.sh`.
   - **API pre-deploy (a service hook):** [infra/hooks/api-predeploy.sh](../../infra/hooks/api-predeploy.sh) points
     the API's ingress at port 8000 before azd swaps in the image. The first provision gives the placeholder image
     port 80. A revision deployed while the port is still 80 fails its startup probes (ActivationFailed). Neither a later
     port change nor a revision restart revives it; only a new revision does (phase B).
   - **Post-deploy:** `scripts/agents-up.sh` waits for `/healthz`, then sets the sign-in redirect, deploys the agents
     and maps the identities.
   - **Pre-down:** [infra/hooks/predown.sh](../../infra/hooks/predown.sh) runs `db-down.sh` (the private endpoints
     block the cluster delete), then `core-down.sh`: agents, project, account, purge. azd deletes the resource group
     in one call. A network-injected Foundry account holds its subnet until it is purged, so without this the delete
     fails with `InUseSubnetCannotBeDeleted` (phase B).
   - **Post-down:** deletes the app registration.
   - The core layer's `apiImage` parameter follows `SERVICE_API_IMAGE_NAME`, so a re-provision doesn't reset the
     deployed image.
4. **The pipeline output snapshot is committed** (`data/snapshots/`, 6.5 MB, synthetic). A fresh deploy primes the
   pipeline with one row and imports the rest ([ADR 0006](0006-pipeline-output-snapshot.md)), so the first `azd up`
   calls the models for 1 report instead of 1,000. This replaces ADR 0006's "local, uncommitted".
5. **Working files are not published:** `CLAUDE.md`, `BRIEF.md`, `docs/PLAN-*.md` and `spikes/` are gitignored and
   untracked; they stay on the build machine. The evidence stays public: ADRs, CHALLENGE, BLOG_NOTES, `docs/spikes.md`
   and `bench/results/`. They mention spike folders by path, as a historical record.
6. **Supported shells:** POSIX (`shell: sh`): Linux, macOS, WSL, Git Bash, the dev container, or Codespaces. No
   PowerShell port of the scripts.
7. **Hooks run with `interactive: false`.** Measured in phase B: this does **not** put the hooks' output into a
   redirected azd log (azd 1.40.0). Verify a hook from the state it leaves (azd env, `.azure/<env>/`, Azure), or run it
   with `azd hooks run <name>`.
   - **Python:** the hooks use `$PY`, else the repo's `.venv`, else `python` on PATH (the dev container). They stop
     with a message if `psycopg` isn't installed. Before this, they used whichever `python` was on PATH.
   - **Resource group:** with `--no-prompt`, azd picks `rg-<env>` before any hook runs (phase B got `rg-tpl`, not
     `rg-aegeanops-tpl-swc`). Setting `AZURE_RESOURCE_GROUP` before `azd up` should choose the name: UNVERIFIED, not
     yet run.
8. **Packaging files:** a dev container (Python 3.12, azd, az with Bicep, Docker-in-Docker), a CI workflow (unit tests,
   Bicep build, shell syntax; no Azure), `requirements-dev.txt`, a README, an MIT LICENSE, and images in
   `images/`. The draft gallery entry is in [docs/awesome-azd/](../awesome-azd/).

## Consequences

- **Phase B (2026-12-29) proved deploy and use, not yet one uninterrupted run.**
  - Proven: `azd up` from a clean clone (after the db-input fix) and 6/6 scenarios plus voice.
  - Found and fixed: the API port, the hook Python, the sign-in redirect and the teardown order. The port fix was
    re-tested on tpl. The teardown fix was not yet tested through `azd down`; tpl was finished by hand in the same
    order. See BLOG_NOTES 2026-12-29.
  - Before submitting to the gallery: one uninterrupted `azd up` → `azd down --purge` with these fixes.
- **The git history still holds the unpublished files.** The initial commit includes them, so the public repo must
  start from a new history (or the files must be removed from history) before it's pushed.
- **A tag for the gallery.** Awesome AZD has no HorizonDB service tag, so the gallery PR adds one to `tags.ts`.
- **Prerequisites for template users.** They must be able to create role assignments and an Entra app registration,
  must register `Microsoft.HorizonDb`, and need gpt-5.4 quota in Sweden Central. The README lists all of these.
