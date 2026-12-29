#!/usr/bin/env bash
# Start the HorizonDB pool. az horizondb 1.0.0b14 has no power commands, so this calls the REST action directly.
# Sweden Central has no Stop/Start (fails with PowerOperationNotEnabled): there, use scripts/db-down.sh and db-up.sh.
# Usage: scripts/start.sh [resource-group] [cluster] [pool]   (defaults: the current environment)
set -euo pipefail
source "$(dirname "$0")/_common.sh"
RG=${1:-$RG}
CLUSTER=${2:-$CLUSTER}
POOL=${3:-${POOL:-${CLUSTER}-pool}}
API=2026-10-01-preview
SUB=$(az account show --subscription "$SUB" --query id -o tsv)
BASE="https://management.azure.com/subscriptions/$SUB/resourceGroups/$RG/providers/Microsoft.HorizonDb/clusters/$CLUSTER/pools/$POOL"
START=$(date +%s)
az rest --method POST --url "$BASE/start?api-version=$API" -o none
TARGET=Ready
while true; do
  STATE=$(az rest --method GET --url "$BASE?api-version=$API" --query properties.state -o tsv)
  [ "$STATE" = "$TARGET" ] && break
  sleep 15
done
echo "pool $POOL is $STATE after $(( $(date +%s) - START ))s"
