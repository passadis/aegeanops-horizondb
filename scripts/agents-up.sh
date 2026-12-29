#!/usr/bin/env bash
# After the API is deployed: check the API is healthy, point the UI's sign-in redirect at the API URL, deploy the two hosted agents from source,
# and map their Entra agent identities to their database group roles (ADR 0004). azd runs it as the postdeploy hook;
# it also runs on its own. Idempotent.
source "$(dirname "$0")/_common.sh"
T0=$(date +%s)
# The ingress port is set before the deploy (infra/hooks/api-predeploy.sh). Fail early if the API is not up.
U=$(out core AEGEANOPS_API_URL)
for i in $(seq 1 36); do [ "$(curl -s -o /dev/null -w '%{http_code}' "$U/healthz")" = 200 ] && break; sleep 5; done
[ "$(curl -s -o /dev/null -w '%{http_code}' "$U/healthz")" = 200 ] || {
  echo "API not healthy at $U/healthz after 3 min; check 'az containerapp revision list -g $RG -n ca-aegeanops-api'" >&2; exit 1; }
"$REPO/scripts/entra-app.sh" spa
"$PYI" "$REPO/agents/deploy.py" package
"$PYI" "$REPO/agents/deploy.py" deploy all
"$PYI" "$REPO/agents/deploy.py" identities
source "$STATE/agents.env"
H=$(out db AEGEANOPS_PGHOST)
"$PYI" "$REPO/infra/hooks/map_identities.py" --host "$H" --user "$(me upn)" \
  --map "id-aegeanops-api=$(az identity show --subscription "$SUB" -g "$RG" -n id-aegeanops-api --query principalId -o tsv)=api_writer" \
  --map "agent-fault-desk=$AGENT_READ_OID=agent_read" --map "agent-parts=$AGENT_PROPOSE_OID=agent_propose"
echo "agents-up done in $(( $(date +%s) - T0 ))s: $(out core AEGEANOPS_API_URL)"
