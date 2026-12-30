# Awesome AZD submission

How to add this template to the [Awesome AZD gallery](https://azure.github.io/awesome-azd/), following its
[contributor guide](https://azure.github.io/awesome-azd/docs/contribute/), its PR template, and what its submission
workflow and tests actually do (read from `Azure/awesome-azd` on 2026-12-30).

## Before you submit

| Check | Status |
|---|---|
| `azd init -t` → `azd up` → scenarios → `azd down --purge` in a subscription that never hosted it | passed 2026-12-30 (BLOG_NOTES) |
| Same from PowerShell 7 on Windows (hooks through `infra/hooks/run-hook.ps1`) | hooks tested one by one; full run: TODO (another PC) |
| Same from GitHub Codespaces / the dev container (posix hooks) | TODO |

The maintainers review by checking that the template "successfully deploys to Azure with `azd up`" (PR template).

## Which route

The guide offers two routes. **Use the manual PR.**

The gallery's test `website/test/tags_match.test.ts` fails any entry whose tag isn't defined in
`website/src/data/tags.ts`, and there is no HorizonDB tag yet. Only a manual PR can add the tag together with the
entry. The issue-form route creates the PR with a bot, which can't edit `tags.ts`. It would need HorizonDB left out of
the entry, which hides the point of the template.

## Route A: manual PR (recommended)

Fork [Azure/awesome-azd](https://github.com/Azure/awesome-azd), create a branch, then make four changes.

1. **`website/static/templates.json`:** append [templates-entry.json](templates-entry.json) as the last element of
   the array. Every tag in it is defined in `tags.ts` (checked 2026-12-30), except `horizondb`, which step 3 adds.
   - Its `id` is a fresh UUID.
   - `tags` has exactly one of `msft` / `community`.
   - No tag appears twice in one array or across arrays. Both rules are tested.
2. **`website/static/templates/images/`:** add the two images the entry points at.
   - `aegeanops-horizondb-architecture.png`: [this folder's copy](aegeanops-horizondb-architecture.png), resized to
     1600 × 900 (525 KB; the original in `images/` is 3.2 MB; gallery images: median 93 KB, max 4.9 MB).
   - `aegeanops-horizondb.png`: a copy of [images/screenshot.png](../../images/screenshot.png) (157 KB).
3. **`website/src/data/tags.ts`:** add the HorizonDB service tag to `tagDefinitions`, next to the other `Database`
   tags. `azureIcon` is optional in the `Tag` type; add one only if the Azure icon set has a HorizonDB icon.

   ```ts
   horizondb: {
     label: "Azure HorizonDB",
     description: "Template architecture uses Azure HorizonDB",
     url: "https://learn.microsoft.com/azure/horizondb/overview/overview",
     type: "Database",
   },
   ```

4. **`website/src/catalog/template-use-cases.json`:** add the normalized repo URL with at least one use case. The
   file is an object keyed by repo URL; use the dropdown's names:

   ```json
   "https://github.com/passadis/aegeanops-horizondb": ["Build an AI agent", "Query a database"]
   ```

Optional, before opening the PR: run the gallery's tests (`cd website && npm ci && npm test`) to catch tag or JSON
mistakes.

**Open the PR** against `Azure/awesome-azd` `main`, keep the "new `azd` template" section of the PR template, and
tick its checklist:

- the entry fields (title, description, image in `website/static/templates/images`, author and author URL, source,
  tags, languages, frameworks, Azure services, models, IaC, UUID);
- `community` and `new`;
- no duplicated tags;
- the use-case mapping.

In the PR comment:

- link the template repo;
- say that `azd up` and `azd down --purge` passed from a clean `azd init -t` (date, region Sweden Central);
- note that the PR adds the `horizondb` tag;
- if you like, link the commit that made the repo azd-compatible.

## Route B: issue form (not recommended here)

[Submit an azd Template](https://github.com/Azure/awesome-azd/issues/new?template=template-submission.yml) asks for the
repo URL and one use case. The rest is auto-detected, which gets several fields wrong for this repo unless you
override them in the form:

| Field | Auto-detected as | Override with |
|---|---|---|
| Title | `aegeanops` (azure.yaml `name` wins over the README heading) | `Voice-Driven Fault Desk with Python Agents on Azure HorizonDB` |
| IaC | empty: it only looks for `infra/main.bicep`; ours is layered (`infra/core`, `infra/db`) | Bicep |
| Azure services | `aca` (from `host: containerapp`) plus topics that map: `azure-container-apps`, `azure-monitor` | `aca, aifoundry, speechservice, vnets, privateEndpoints, managedidentity, loganalytics, appinsights`. Without `horizondb`: an undefined tag fails the gallery tests |
| Screenshot, diagram | never taken from the README | `https://raw.githubusercontent.com/passadis/aegeanops-horizondb/main/images/screenshot.png` and `.../main/docs/awesome-azd/aegeanops-horizondb-architecture.png` |
| Author | `passadis`, Community | `Konstantinos Passadis` |
| Languages, frameworks | `python`, `javascript`; `fastapi` (topic) | as detected |
| Tags | `community`, `new` only | maintainers can add `aiapplication`, `ai`; models (`gpt54`) aren't set by the bot |

In "Additional Information", ask the maintainers to add a `horizondb` tag (definition above).
