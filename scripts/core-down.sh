#!/usr/bin/env bash
# Remove the Foundry side in the only order Azure accepts (BLOG_NOTES 2026-12-28, spike 4 teardown):
# hosted agents -> project -> account -> purge. The account is network-injected: until it is purged, its subnet keeps a
# service association link (legionservicelink) and the VNet, so the resource group, can't be deleted
# (InUseSubnetCannotBeDeleted). The purge took 26 min in spike 4. azd runs this from the predown hook, after db-down.sh;
# it also runs on its own. Idempotent.
source "$(dirname "$0")/_common.sh"
T0=$(date +%s)
ACC=$(out core AEGEANOPS_FOUNDRY_ACCOUNT 2>/dev/null) || { echo "no Foundry account recorded: nothing to do"; exit 0; }
PROJ=$(out core AEGEANOPS_FOUNDRY_PROJECT 2>/dev/null) || PROJ=""
API=2025-04-01-preview   # as in infra/core/main.bicep
if ID=$(az cognitiveservices account show --subscription "$SUB" -g "$RG" -n "$ACC" --query id -o tsv 2>/dev/null); then
  "$PYI" "$REPO/agents/deploy.py" delete all || echo "agents: delete failed or none; continuing"
  if [ -n "$PROJ" ] && az resource show --ids "$ID/projects/$PROJ" --api-version "$API" --query id -o none 2>/dev/null; then
    az resource delete --ids "$ID/projects/$PROJ" --api-version "$API"; echo "deleted project $PROJ"
  fi
  az cognitiveservices account delete --subscription "$SUB" -g "$RG" -n "$ACC"; echo "deleted account $ACC"
fi
if [ -n "$(az cognitiveservices account list-deleted --subscription "$SUB" --query "[?name=='$ACC'].name" -o tsv)" ]; then
  echo "purging $ACC (a network-injected account took 26 min in spike 4)"
  az cognitiveservices account purge --subscription "$SUB" -g "$RG" -n "$ACC" -l "$LOCATION"; echo "purged $ACC"
fi
echo "core-down done in $(( $(date +%s) - T0 ))s"
