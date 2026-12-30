#!/usr/bin/env bash
# Core layer (kept for the whole milestone): VNet, DNS zone, Foundry + gpt-5.4, Container Apps, ACR, monitoring.
# Idempotent: re-running redeploys the same Bicep. Usage: AZ_SUBSCRIPTION=<sub> [AEGEANOPS_ENV=<env>] scripts/core-up.sh
# (azd runs the same Bicep itself; this is the path without azd.)
source "$(dirname "$0")/_common.sh"
az group create --subscription "$SUB" -n "$RG" -l "$LOCATION" \
  --tags project=aegeanops purpose=demo expires="$EXPIRES" -o none
# Keep what later steps set on the API app (image, PGHOST, client ID) instead of resetting it.
IMG=$(az containerapp show --subscription "$SUB" -g "$RG" -n ca-aegeanops-api --query "properties.template.containers[0].image" -o tsv 2>/dev/null || true)
[ -f "$STATE/db.env" ] && source "$STATE/db.env"
[ -f "$STATE/entra.env" ] && source "$STATE/entra.env"
EXTRA=(); [ -n "$IMG" ] && EXTRA+=(apiImage="$IMG")
EXTRA+=(pgHost="${AEGEANOPS_PGHOST:-}" apiClientId="${AEGEANOPS_API_CLIENT_ID:-}" nameSuffix="$TOK")
NAME=core-$(date +%Y%m%d-%H%M%S); START=$(date +%s)
echo "deployment $NAME start $(date -u +%FT%TZ)"
set +e
az deployment group create --subscription "$SUB" -g "$RG" -n "$NAME" -f "$REPO/infra/core/main.bicep" \
  -p envName="$ENV_NAME" deployerObjectId="$(me oid)" expires="$EXPIRES" "${EXTRA[@]}" --query properties.outputs -o json > "$STATE/core-outputs.json"
RC=$?; set -e
echo "deployment $NAME end $(date -u +%FT%TZ) rc=$RC elapsed=$(( $(date +%s) - START ))s"
ops "$NAME"
[ $RC -eq 0 ] && redact < "$STATE/core-outputs.json"
exit $RC
