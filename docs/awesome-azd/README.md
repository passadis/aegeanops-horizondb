# Awesome AZD submission (draft)

What goes into the PR to [Azure/awesome-azd](https://github.com/Azure/awesome-azd), following its contributor guide and
PR template. Not submitted yet: the template must first pass a clean `azd up` and `azd down --purge` (milestone 7, phase B).

1. **`website/static/templates.json`:** append [templates-entry.json](templates-entry.json).
2. **`website/static/templates/images/`:** add
   - `aegeanops-horizondb.png` (copy of [images/screenshot.png](../../images/screenshot.png));
   - `aegeanops-horizondb-architecture.png` (copy of [images/architecture-main.png](../../images/architecture-main.png)).
3. **`website/src/data/tags.ts`:** HorizonDB has no Azure service tag yet. Add one to `tagDefinitions`:

   ```ts
   horizondb: {
     label: "Azure HorizonDB",
     description: "Template architecture uses Azure HorizonDB",
     url: "https://learn.microsoft.com/azure/horizondb/overview/overview",
     type: "Database",
   },
   ```

   An icon (`azureIcon`) can be added if the Azure icon set has one for HorizonDB. Check before submitting.
4. **`website/src/catalog/template-use-cases.json`:** add

   ```json
   "https://github.com/passadis/aegeanops-horizondb": ["Build an AI agent", "Query a database"]
   ```
5. **PR comment:** link the template repo, and confirm that `azd up` deploys it successfully. The PR template asks for
   both.

Tag checks from the PR template:
- `community` (community-authored), `new` (newly authored), `aiapplication` (AI application). Not the legacy
  `aicollection`.
- No tag duplicated within or across the metadata arrays.
- `IaC` is `bicep`; `id` is a fresh UUID.
