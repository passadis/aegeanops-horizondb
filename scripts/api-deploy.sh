#!/usr/bin/env bash
# Build the API image locally, push it to ACR with an Entra login (no admin user, no ACR Tasks minutes), and roll
# the Container App to it with the current PGHOST and app registration. Idempotent.
source "$(dirname "$0")/_common.sh"
T0=$(date +%s)
LOGIN=$(out core AZURE_CONTAINER_REGISTRY_ENDPOINT); ACR=${LOGIN%%.*}
TAG=$(date -u +%Y%m%d%H%M%S)
IMG=$LOGIN/aegeanops-api:$TAG
az acr login --subscription "$SUB" -n "$ACR" >/dev/null
docker build -q -t "$IMG" "$REPO/app/api"
docker push -q "$IMG"
echo "pushed aegeanops-api:$TAG in $(( $(date +%s) - T0 ))s"
[ -f "$STATE/db.env" ] && source "$STATE/db.env"
source "$STATE/entra.env"
az containerapp ingress update --subscription "$SUB" -g "$RG" -n ca-aegeanops-api --target-port 8000 -o none
az containerapp update --subscription "$SUB" -g "$RG" -n ca-aegeanops-api --image "$IMG" \
  --set-env-vars AEGEANOPS_PGHOST="${AEGEANOPS_PGHOST:-}" AEGEANOPS_API_CLIENT_ID="$AEGEANOPS_API_CLIENT_ID" \
                 AEGEANOPS_TENANT_ID="$AEGEANOPS_TENANT_ID" -o none
URL=$(out core AEGEANOPS_API_URL)
# /healthz answers from the old revision during rollout: wait until the newest revision is the ready one.
for i in $(seq 1 60); do
  R=$(az containerapp show --subscription "$SUB" -g "$RG" -n ca-aegeanops-api --query "[properties.latestRevisionName, properties.latestReadyRevisionName]" -o tsv | tr '\n\t' '  ')
  set -- $R; [ "${1:-x}" = "${2:-y}" ] && break; sleep 5
done
echo "serving revision ${1:-?}"
for i in $(seq 1 30); do curl -fsS "$URL/healthz" >/dev/null 2>&1 && break; sleep 5; done
"$REPO/scripts/entra-app.sh" spa   # the UI's sign-in redirect follows the API URL
echo "api-deploy done in $(( $(date +%s) - T0 ))s: $(curl -s "$URL/healthz")"
