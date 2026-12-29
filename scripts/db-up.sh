#!/usr/bin/env bash
# db layer, per work session: HorizonDB cluster + pool + Entra + AI Model Management + parameter group + private
# endpoints, then the data: migrations, seed, pipeline output (snapshot import, else the one approved pipeline run),
# post-seed indexes, identity mapping, and the API's PGHOST. Idempotent: every step skips what is already there.
# Usage: AZ_SUBSCRIPTION=<sub> PY=<python with requirements-dev.txt> scripts/db-up.sh   (needs scripts/core-up.sh first)
# Under azd the db layer's postprovision hook runs it with SKIP_DEPLOY=1 (azd has deployed infra/db already).
source "$(dirname "$0")/_common.sh"
POOL=$CLUSTER-pool
T0=$(date +%s); step() { echo "== $(date -u +%T) t+$(( $(date +%s) - T0 ))s $*"; }
SUBID=$(az account show --subscription "$SUB" --query id -o tsv)
VNET=/subscriptions/$SUBID/resourceGroups/$RG/providers/Microsoft.Network/virtualNetworks/vnet-aegeanops-$ENV_NAME
PE_SUBNET=$VNET/subnets/snet-pe
ZONE=/subscriptions/$SUBID/resourceGroups/$RG/providers/Microsoft.Network/privateDnsZones/privatelink.horizondb.azure.com
UPN=$(me upn)

if [ -z "${SKIP_DEPLOY:-}" ]; then   # SKIP_DEPLOY=1: azd already deployed infra/db (azure.yaml postprovision hook)
if az resource show --subscription "$SUB" -g "$RG" -n "$CLUSTER" --resource-type Microsoft.HorizonDb/clusters --query id -o none 2>/dev/null; then EXISTS=true; else EXISTS=false; fi
NAME=db-$(date +%Y%m%d-%H%M%S)
step "deploy $NAME (clusterExists=$EXISTS)"
set +e
az deployment group create --subscription "$SUB" -g "$RG" -n "$NAME" -f "$REPO/infra/db/main.bicep" \
  -p entraAdminObjectId="$(me oid)" entraAdminPrincipalName="$UPN" clientIpAddress="$(curl -s https://api.ipify.org)" \
     clusterName="$CLUSTER" location="$LOCATION" clusterExists=$EXISTS peSubnetId="$PE_SUBNET" zoneId="$ZONE" expires="$EXPIRES" \
  --query properties.outputs -o json > "$STATE/db-outputs.json"
RC=$?; set -e
step "deploy end rc=$RC"; ops "$NAME"
[ $RC -eq 0 ] || exit $RC
fi

step "post-provision hook (parameter group attach + restart)"
"$PYI" "$REPO/infra/hooks/db_postprovision.py" --rg "$RG" --cluster "$CLUSTER" --pool "$POOL" --user "$UPN" | tee "$STATE/hook.log"
H=$(grep '^host=' "$STATE/hook.log" | tail -1 | cut -d= -f2)
echo "AEGEANOPS_PGHOST=$H" > "$STATE/db.env"; azd_set AEGEANOPS_PGHOST "$H"
DB=("--host" "$H" "--user" "$UPN")

step "migrations";            "$PYI" "$REPO/db/migrate.py" "${DB[@]}" migrations
step "seed";                  "$PYI" "$REPO/data/load.py"  "${DB[@]}" seed
step "pipeline definition";   "$PYI" "$REPO/db/migrate.py" "${DB[@]}" pipelines
step "pipeline output (snapshot import)"
set +e; "$PYI" "$REPO/data/snapshot.py" "${DB[@]}" import; IRC=$?; set -e
if [ $IRC -eq 3 ]; then
  # No snapshot for this seed: a full run is ~13 min and ~EUR 4 (estimate) of model calls, so it is opt-in.
  if [ "${ALLOW_PIPELINE_RUN:-}" != 1 ]; then
    echo "no usable snapshot import: re-run with ALLOW_PIPELINE_RUN=1 once a 1,000-row pipeline run is approved"; exit 3
  fi
  step "running the pipeline (1,000 rows; ALLOW_PIPELINE_RUN=1)"
  "$PYI" "$REPO/data/load.py" "${DB[@]}" run-pipeline
  "$PYI" "$REPO/data/snapshot.py" "${DB[@]}" export
elif [ $IRC -ne 0 ]; then exit $IRC; fi
step "post-seed indexes";     "$PYI" "$REPO/db/migrate.py" "${DB[@]}" post_seed

step "identity mapping"
MAPS=(--map "id-aegeanops-api=$(az identity show --subscription "$SUB" -g "$RG" -n id-aegeanops-api --query principalId -o tsv)=api_writer")
[ -f "$STATE/agents.env" ] && source "$STATE/agents.env"   # written by agents/deploy.py identities (scripts/agents-up.sh)
[ -n "${AGENT_READ_OID:-}" ]    && MAPS+=(--map "agent-fault-desk=$AGENT_READ_OID=agent_read")
[ -n "${AGENT_PROPOSE_OID:-}" ] && MAPS+=(--map "agent-parts=$AGENT_PROPOSE_OID=agent_propose")
"$PYI" "$REPO/infra/hooks/map_identities.py" "${DB[@]}" "${MAPS[@]}"

step "API: point at this cluster"
if az containerapp show --subscription "$SUB" -g "$RG" -n ca-aegeanops-api --query name -o none 2>/dev/null; then
  az containerapp update --subscription "$SUB" -g "$RG" -n ca-aegeanops-api --set-env-vars AEGEANOPS_PGHOST="$H" -o none
fi
step "db-up done"
