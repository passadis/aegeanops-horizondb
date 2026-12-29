#!/usr/bin/env bash
# Delete the db layer at the end of a work session (Sweden Central has no Stop/Start). Private endpoints first:
# they block the cluster delete (docs/FEEDBACK-HorizonDB-PG.md, I5). Keeps the parameter group (free) and the whole core layer.
source "$(dirname "$0")/_common.sh"
T0=$(date +%s)
for pe in pe-hdb-rw pe-hdb-ro; do
  az network private-endpoint delete --subscription "$SUB" -g "$RG" -n "$pe" 2>/dev/null && echo "deleted $pe" || echo "$pe: none"
done
if az resource show --subscription "$SUB" -g "$RG" -n "$CLUSTER" --resource-type Microsoft.HorizonDb/clusters --query id -o none 2>/dev/null; then
  az resource delete --subscription "$SUB" -g "$RG" -n "$CLUSTER" --resource-type Microsoft.HorizonDb/clusters
  echo "deleted $CLUSTER"
else echo "$CLUSTER: none"; fi
rm -f "$STATE/db.env"
echo "db-down done in $(( $(date +%s) - T0 ))s"
