# ADR 0011: Package the repo as an Awesome AZD template

- **Status:** Accepted (2026-12-30). The project owner approved phase A (packaging) and phase B (`azd up` from a
  clean clone); the acceptance test passed in a second subscription.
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
   - **Random suffix (2026-12-31):** "aegeanops" names are easy to collide with and to guess. A new azd environment
     gets a 3-character suffix (`AEGEANOPS_SUFFIX`, first character a letter), chosen once by the core preprovision
     hook and stored with `azd env set`. The names become `aegean<xyz>`: `hdb-aegean<xyz>-<env>`, `vnet-…`, `log-…`,
     `appi-…`, `cae-…`, the Foundry account and project, the ACR, and the Entra app `aegean<xyz>-api-<env>`.
     Environments that already recorded a cluster name, and m4, have no suffix and keep their names.
   - **Not suffixed:** the resource group (azd chooses it before any hook runs; the README suggests a name), and
     `id-aegeanops-api` and `ca-aegeanops-api` inside it (the identity's name is the database role the API signs in
     as, and both names are fixed in the scripts).
   - Measured 2026-12-30 (Codespaces, first run): the core layer read its parameters **after** its preprovision hook,
     since its deployment received the app registration that hook creates. So the suffix reaches the core Bicep on
     the first run. (The db layer's own preprovision hook was too late for its inputs, item 3.)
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
6. **Supported shells:** every hook has a `posix:` variant (`shell: sh`: Linux, macOS, WSL, the dev container,
   Codespaces) and a `windows:` variant (`shell: pwsh`, PowerShell 7). The Windows variant runs
   [infra/hooks/run-hook.ps1](../../infra/hooks/run-hook.ps1). The launcher finds Git Bash, or `GIT_BASH`, and
   runs the same bash script, because from PowerShell `sh` isn't on PATH and a bare `bash` is WSL's. One
   implementation, no PowerShell port of the scripts; the pattern follows `passadis/aca-sandboxes-demo`.
7. **Hooks run with `interactive: false`.** Measured in phase B: this does **not** put the hooks' output into a
   redirected azd log (azd 1.40.0). Verify a hook from the state it leaves (azd env, `.azure/<env>/`, Azure), or run it
   with `azd hooks run <name>`.
   - **Python:** the hooks use `$PY`, else the repo's `.venv`, else `python` on PATH (the dev container). They stop
     with a message if `psycopg` isn't installed. Before this, they used whichever `python` was on PATH.
   - **Resource group:** with `--no-prompt`, azd picks `rg-<env>` before any hook runs (phase B got `rg-tpl`, not
     `rg-aegeanops-tpl-swc`). Setting `AZURE_RESOURCE_GROUP` before `azd up` chooses the name: verified in the
     second subscription. azd creates that group, tagged `azd-env-name`, before the first hook runs.
   - **`azd up` order (2026-12-31):** `workflows.up` runs `provision`, `package --all`, `deploy --all`. The default
     builds the image first, and on a second Windows PC the `docker build` output overprinted azd's resource group
     prompt and the terminal hung. The core preprovision hook now checks the Azure CLI sign-in (separate from
     `azd auth login`) and `docker info` before anything else.
8. **Packaging files:** a dev container (Python 3.12, azd, az with Bicep, Docker-in-Docker), a CI workflow (unit tests,
   Bicep build, shell syntax; no Azure), `requirements-dev.txt`, a README, an MIT LICENSE, and images in
   `images/`. The draft gallery entry is in [docs/awesome-azd/](../awesome-azd/).

## Consequences

- **Proven (2026-12-29/30).** In a second subscription, `azd init -t passadis/aegeanops-horizondb` → `azd up` →
  scenarios → `azd down --purge` passed with no manual step. Up took 1 h 19 min, down 57.5 min, and nothing was left.
  Phase B in AzureDev found the bugs fixed before this run. See BLOG_NOTES.
- **Two repos.** The working repo keeps its history, which includes the unpublished files, and stays private. The public
  repo `passadis/aegeanops-horizondb` started from one fresh commit (2026-12-29).
- **A tag for the gallery.** Awesome AZD has no HorizonDB service tag, so the gallery PR adds one to `tags.ts`.
- **Prerequisites for template users.** They must be able to create role assignments and an Entra app registration,
  must register `Microsoft.HorizonDb`, and need gpt-5.4 quota in Sweden Central. The README lists all of these.
