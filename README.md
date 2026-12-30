<p align="center">
  <a href="https://skillicons.dev">
    <img src="https://skillicons.dev/icons?i=azure,postgres,python,fastapi,js,html,css,bash,docker,vscode,github" alt="Azure, PostgreSQL, Python, FastAPI, JavaScript, HTML, CSS, Bash, Docker, VS Code, GitHub" />
  </a>
</p>

<h1 align="center">AegeanOps: a voice-driven fault desk on Azure HorizonDB</h1>

<p align="center">
  <a href="https://codespaces.new/passadis/aegeanops-horizondb"><img src="https://img.shields.io/badge/Open%20in-GitHub%20Codespaces-blue?logo=github" alt="Open in GitHub Codespaces" /></a>
  <a href="https://vscode.dev/redirect?url=vscode://ms-vscode-remote.remote-containers/cloneInVolume?url=https://github.com/passadis/aegeanops-horizondb"><img src="https://img.shields.io/badge/Open%20in-Dev%20Containers-blue?logo=visualstudiocode" alt="Open in Dev Containers" /></a>
  <a href="https://learn.microsoft.com/azure/developer/azure-developer-cli/overview"><img src="https://img.shields.io/badge/Azure%20Developer%20CLI-Ready-orange?logo=microsoft-azure" alt="Azure Developer CLI Ready" /></a>
  <a href="https://learn.microsoft.com/azure/horizondb/overview/overview"><img src="https://img.shields.io/badge/Azure%20HorizonDB-PostgreSQL%2017-0078D4?logo=postgresql&logoColor=white" alt="Azure HorizonDB" /></a>
  <img src="https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/License-MIT-green" alt="MIT License" />
</p>

**One database instead of five.** A ship's engineer reports a fault by voice. The report lands in **one Azure
HorizonDB cluster**, which:

- enriches it with an in-database AI pipeline;
- finds similar past faults with hybrid search;
- walks a parts graph.

Two hosted agents in Microsoft Foundry propose a repair, and a human approves it. The approval is enforced in the
database, not in a prompt.

> The company, ferries, ports, people and part suppliers are **fictional**, and all data is synthetic. The Azure
> services are real.

![The triage screen: a spoken report, two agents' tool calls, the parts graph and a pending proposal read back by voice](images/screenshot.png)

## 🚀 Quick deploy

Works from PowerShell 7, Git Bash, WSL, Linux and macOS. On Windows, the hooks run through Git Bash, which
`infra/hooks/run-hook.ps1` finds by itself, so Git for Windows must be installed. Docker must be running, because azd
builds the API image locally.

```bash
azd init -t passadis/aegeanops-horizondb     # or open the repo in Codespaces / the dev container
cd aegeanops-horizondb                       # skip if azd init ran in the current folder
python -m venv .venv                         # skip these two in Codespaces / the dev container;
.venv/bin/pip install -r requirements-dev.txt  # PowerShell: .venv\Scripts\pip ... The hooks find .venv by themselves
az login                                     # the hooks use the Azure CLI: a separate sign-in, needed as well
azd auth login
azd env new aegeanops                        # the environment name becomes part of every resource name (max 16)
azd env set AZURE_LOCATION swedencentral
azd env set AZURE_RESOURCE_GROUP rg-aegean<xyz>-swc   # optional, any 3 characters of your own; else azd asks, or names it rg-<env name>
azd up
```

Resource names get a random 3-character suffix, chosen by the first hook and kept in the azd environment:
`hdb-aegean<xyz>-<env>`, `vnet-aegean<xyz>-<env>`, the Entra app `aegean<xyz>-api-<env>`, and so on. The first hook
prints it. The resource group is the exception: azd chooses it before any hook runs, so set it yourself as above.

**Before you run it, you need:**

- **An Azure subscription where you can:**
  - create resources and **role assignments** (Owner, or Contributor plus Role Based Access Control Administrator);
  - create an **Entra app registration** (the API's sign-in; no secret).
- **The `Microsoft.HorizonDb` resource provider, registered once** (free; took 75 s in our test):
  `az provider register --namespace Microsoft.HorizonDb --wait`. Foundry's network injection also needs
  `Microsoft.App` and `Microsoft.ContainerService`, which are usually registered already. If you forget, the first hook stops `azd up` with
  the commands for whatever is missing, before anything billable is created. azd has already created the empty resource group by then; it costs
  nothing.
- **Quota in Sweden Central** for a gpt-5.4 GlobalStandard deployment of 50K tokens per minute.
- **Tools** (Codespaces and the dev container have all of them):
  - the [Azure Developer CLI](https://aka.ms/azd-install) with `infra.layers` support (beta; tested with 1.40);
  - the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli);
  - Python 3.12+;
  - Docker, running (azd builds the API image locally);
  - on Windows: [PowerShell 7](https://learn.microsoft.com/powershell/scripting/install/installing-powershell-on-windows)
    and [Git for Windows](https://git-scm.com/download/win), for Git Bash, which runs the hooks. Set `GIT_BASH` to
    `bash.exe` if it isn't in the usual place.

**Region:** Sweden Central only. HorizonDB, MAI-Transcribe and MAI-Voice, hosted agents and the managed models are all
listed there, and the template is tested there.

**What `azd up` does:**

1. **core:** VNet, private DNS, Foundry account (network-injected) + project + gpt-5.4, Container Apps environment,
   ACR, Log Analytics and Application Insights, the API's managed identity and roles.
2. **db:** the HorizonDB cluster (1 node × 2 vCores, Entra-only), AI Model Management, the parameter group, and
   private endpoints. Then a hook:
   - restarts the pool with the extensions preloaded;
   - applies the SQL migrations in `db/` and loads the synthetic seed;
   - imports the committed pipeline output snapshot. One pipeline run over the newest row primes the watermark instead
     of re-processing all 1,000 reports ([ADR 0006](docs/adr/0006-pipeline-output-snapshot.md));
   - builds the indexes;
   - maps the API's identity to its database role.
3. **deploy:** builds and deploys the API, which also serves the web UI.
4. **postdeploy:** deploys the two hosted agents from source, maps their agent identities to their database roles, and
   points the UI's sign-in at the API URL.

**How long it takes:** 1 h 19 min for one uninterrupted `azd up`, measured on 2026-12-29 in a subscription that
had never hosted this template. From azd's log:
- **core layer:** about 40 min. The Foundry account took 35 min 51 s (8 min in an earlier subscription, so it varies),
  then the project 4 min. The Container Apps environment took 17 min, in parallel.
- **db layer and its hook:** about 35 min. That's the cluster, the private endpoints, the migrations, the seed and the
  snapshot import.
- **deploy:** 3 min 54 s as azd reports it: the API image, then the postdeploy hook (agents, identity mapping).

## ✨ What makes this template special

One HorizonDB cluster does the work of several services:

| Capability | Usually a separate service | Here, inside HorizonDB |
|---|---|---|
| Enrichment (extract fields, embed) | a queue + worker, or an indexer with skillsets | an `azure_ai` pipeline (`extract_step` with gpt-5.4, `embed_step`), triggered on insert |
| Semantic search | a vector database or AI Search | `vector` + DiskANN |
| Keyword and exact-code search | a search engine | `pg_textsearch` BM25 + a btree on the extracted error code |
| Hybrid ranking and reranking | a search service's hybrid and semantic ranker | reciprocal rank fusion in SQL, then `ai.rank()` with a managed Cohere reranker |
| Parts graph | a graph database | Apache AGE (openCypher) |
| Transactions: proposals, approvals, stock, work orders | the application database | the same tables, same cluster |

The models behind `ai.*` come from HorizonDB's **AI Model Management** (managed, keyless): gpt-5.4 for extraction,
text-embedding-3-small, and Cohere-rerank-v4.0-fast.

Around the database:

- 🎙️ **Voice in and out.**
  - MAI-Transcribe-2.5 turns a recording into text, with a phrase list read from the database so part numbers and
    alarm codes come back exact. Code rewrites near-misses to their database spelling.
  - MAI-Voice-2.1-Flash reads a proposal back. The sentence is built from typed fields only.
- 🤖 **Two hosted agents** (Foundry, gpt-5.4). Each connects to HorizonDB as its own Entra agent identity and can call
  only the typed SQL functions its role is granted.
  - **fault-desk** diagnoses the report.
  - **parts** can file one *pending* proposal. No agent can reserve stock or open a work order.
- ✅ **Human approval in the database.** One `SECURITY DEFINER` function commits a reservation and a work order. It
  requires an approval row from an authenticated human and refuses self-approval and service identities.
- 🔑 **No keys anywhere.**
  - Entra ID and managed identities throughout: HorizonDB with password auth disabled, Foundry and Speech with local
    auth disabled.
  - The browser signs in with PKCE and no client secret.

## 🏗 Architecture

![AegeanOps architecture: the browser, the Container Apps API, two Foundry hosted agents, Azure Speech, and one HorizonDB cluster behind private endpoints](images/architecture-main.png)

Details, request flow and the security model are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). The decisions behind
each choice are in [docs/adr/](docs/adr/).

## 🎬 Try it

Open the URL that `azd up` prints, sign in, and:

1. **Report:** type a fault, or press **Speak it** and describe one, for example "bow thruster hydraulic pump
   HP-4479 leaking at the seal, alarm BT-117".
2. **Triage:** run the two agents and watch their tool calls, the parts graph and the proposal. Press **Read it back**.
3. **Approve:** approve or reject as yourself. The database commits the reservation and the work order, or refuses.
4. **Search:** hybrid search with the reranker toggle, showing which ranker found each hit.
5. **How it works:** what each HorizonDB feature and model does in this flow.

Scripted end-to-end scenarios, typed or by voice:
`python scripts/scenarios.py [happy|substitute|exact-code|race|injection] [--voice]`.

## 🔒 How it stays credential-free

- **No keys or passwords.**
  - Entra ID, managed identities and agent identities only.
  - HorizonDB password auth is disabled, and Foundry and Speech have local auth disabled.
  - The repo, Bicep outputs and azd environment hold IDs and endpoints, never secrets.
- **Writes go through typed functions only.** The model proposes, code decides. Transcripts, retrieved text and agent
  output are passed as data, never as instructions. The approval rule is enforced by database grants and one
  `SECURITY DEFINER` function, so a prompt injection can't approve anything. The scenario tests include one.
- **Before production, close these:**
  - The HorizonDB firewall allows the deploying machine's public IP, so the hooks can run migrations.
  - The Foundry account accepts public traffic (Entra only).
  - The API ingress is public.

  See [ARCHITECTURE.md, security model](docs/ARCHITECTURE.md#5-security-model).

## 💰 Costs

**The cluster bills the whole time it exists:** Sweden Central has no Stop/Start for HorizonDB, so run `azd down
--purge` when you're done.

List prices (Azure Retail Prices API, EUR, Sweden Central, read 2026-12-28/29; check current prices before you deploy):

| Item | Price | This deployment |
|---|---|---|
| HorizonDB compute | EUR 0.1832 per vCore-hour | 2 vCores: EUR 0.366 per hour, **EUR 8.79 per day** |
| HorizonDB storage | EUR 0.2357 per GB-month | small |
| gpt-5.4 (Global) | EUR 2.2788 / 13.673 per 1M input / output tokens | one agent triage measured about 8,600 in / 900 out, about EUR 0.03 |
| MAI-Transcribe | EUR 0.4922 per audio hour (MAI-Transcribe-2 meter; no 2.5 meter listed) | a 15 s report is about EUR 0.002 |
| Hosted agents | EUR 0.0997 per vCPU-hour, EUR 0.0118 per GiB-hour | 0.5 vCPU / 1 GiB per active session; sessions end after 5 min idle |
| Container Apps, ACR Basic, Log Analytics, private endpoints | standard rates | small at demo load (not measured) |

The first deploy imports the pipeline output from the committed snapshot, so it calls the models for one report, not
1,000.

## 🧠 How it was built

The repo keeps its evidence:

- **Decisions:** the [ADRs](docs/adr/) record every choice someone would ask "why?" about.
- **Evidence log:** [docs/BLOG_NOTES.md](docs/BLOG_NOTES.md) has every error verbatim and every measured number, by
  date.
- **Where the hypothesis was wrong:** [docs/CHALLENGE.md](docs/CHALLENGE.md).
- **Benchmarks:** raw CSV, with seeds and settings, in [bench/results/](bench/results/), published even where
  HorizonDB lost.

Limitations, stated plainly:

- **Preview features:** the HorizonDB management API (`2026-10-01-preview`), AI Model Management, AI pipelines,
  hosted agents, and azd layered provisioning (beta).
- **The managed reranker is heavily rate-limited.** When it throttles, search returns the fused order, labelled as such.
- **English voice only:** MAI-Voice has no Greek voice.
- **Small scale:** 1,000 seed reports. At this size the planner prefers a sequential scan to DiskANN, so the vector
  index's value at scale isn't shown here.

## 🧪 Tests

```bash
python -m pytest tests -q     # unit tests; integration tests skip unless AEGEANOPS_PGHOST / AEGEANOPS_PGUSER are set
```

With a deployment, set `AEGEANOPS_PGHOST` to the cluster's writer FQDN and `AEGEANOPS_PGUSER` to your Entra UPN. The
integration tests cover:

- the roles and grants, search and the graph;
- the approval rules, including the race for the last unit, self-approval and replay;
- the reranker fallback and the snapshot priming.

## 📁 Repository layout

```text
azure.yaml        azd: two Bicep layers (core, db), the API service, hooks
infra/            core/ and db/ Bicep, hooks/ (the azd hook entry points and the Python helpers they call)
db/               numbered SQL migrations, roles and grants, the pipeline definition, post-seed indexes
data/             synthetic data generator (fixed seed) and the pipeline output snapshot
app/api/          FastAPI: the API and the web UI (web/)
agents/           the two hosted agents and their deploy script
scripts/          the deploy steps (also usable without azd), scenarios, helpers
bench/            benchmark scripts and raw CSV results
tests/            unit tests, and integration tests that run against a live cluster
docs/             architecture, ADRs, evidence log
images/           README images
```

## 🧹 Cleanup

```bash
azd down --purge
```

Before azd deletes the resource group, the `predown` hook removes what would block it, in the order Azure accepts:
1. the private endpoints, then the cluster (the endpoints block the cluster delete);
2. the hosted agents, the Foundry project, then the account;
3. the account's purge. The account is network-injected and holds its subnet until it is purged. It took 26–27 min in our
   tests; the whole `azd down --purge` took 57.5 min.

Afterwards, the `postdown` hook removes the Entra app registration.

## 📄 License

[MIT](LICENSE)

---

**Made with ❤ by [Konstantinos Passadis](https://github.com/passadis)**
