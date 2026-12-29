#!/usr/bin/env bash
# Entra app registration for the API (free, no secret, no certificate): one delegated scope, Faults.ReadWrite,
# v2 tokens, single tenant. The Azure CLI is pre-authorized as a client so a signed-in human can get a token with
#   az account get-access-token --scope api://<client id>/Faults.ReadWrite
# Idempotent. `scripts/entra-app.sh delete` removes it; `scripts/entra-app.sh spa` only sets the UI's redirect URI. Writes AEGEANOPS_API_CLIENT_ID and AEGEANOPS_TENANT_ID to
# .azure/<env>/entra.env (gitignored; IDs, not secrets) and, under azd, to the azd environment for the core Bicep.
source "$(dirname "$0")/_common.sh"
NAME=aegeanops-api-$ENV_NAME
AZCLI=04b07795-8ddb-461a-bbee-02f9e1bf7b46   # Microsoft Azure CLI, first-party public client
APP=$(az ad app list --display-name "$NAME" --query "[0].appId" -o tsv)
# The web UI signs in with auth code + PKCE as a single-page app: a redirect URI on the 'spa' platform, still no
# secret. `entra-app.sh spa` (re)sets it to the API's URL; api-deploy.sh calls it, as the URL exists only after core.
spa() {
  local url obj; url=$(out core AEGEANOPS_API_URL 2>/dev/null) || url=""   # script state or azd .env
  [ -n "$url" ] || { echo "no core outputs yet: SPA redirect URI not set"; return 0; }
  obj=$(az ad app show --id "$APP" --query id -o tsv)
  az rest --method PATCH --url "https://graph.microsoft.com/v1.0/applications/$obj" --headers Content-Type=application/json \
    --body "{\"spa\": {\"redirectUris\": [\"$url/\"]}}"
  echo "SPA redirect URI set to the API URL"
}
if [ "${1:-}" = spa ]; then [ -n "$APP" ] && spa; exit 0; fi
if [ "${1:-}" = delete ]; then
  [ -n "$APP" ] && az ad app delete --id "$APP" && echo "deleted $NAME"; rm -f "$STATE/entra.env"; exit 0
fi
if [ -z "$APP" ]; then
  APP=$(az ad app create --display-name "$NAME" --sign-in-audience AzureADMyOrg --query appId -o tsv)
  echo "created $NAME"
fi
OBJ=$(az ad app show --id "$APP" --query id -o tsv)
SCOPE_ID=$(az ad app show --id "$APP" --query "api.oauth2PermissionScopes[?value=='Faults.ReadWrite'].id | [0]" -o tsv)
[ -z "$SCOPE_ID" ] && SCOPE_ID=$("$PYI" -I -c "import uuid;print(uuid.uuid4())")
BODY=$(cat <<JSON
{"identifierUris": ["api://$APP"],
 "api": {"requestedAccessTokenVersion": 2,
         "oauth2PermissionScopes": [{"id": "$SCOPE_ID", "value": "Faults.ReadWrite", "type": "User", "isEnabled": true,
            "adminConsentDisplayName": "Use the AegeanOps fault desk", "adminConsentDescription": "Submit and search fault reports, approve or reject repair proposals as the signed-in user.",
            "userConsentDisplayName": "Use the AegeanOps fault desk", "userConsentDescription": "Submit and search fault reports, approve or reject repair proposals as you."}]},
 "tags": ["project=aegeanops", "purpose=demo", "expires=$EXPIRES"]}
JSON
)
az rest --method PATCH --url "https://graph.microsoft.com/v1.0/applications/$OBJ" --headers Content-Type=application/json --body "$BODY"
# Pre-authorization needs the scope to exist first: second PATCH.
az rest --method PATCH --url "https://graph.microsoft.com/v1.0/applications/$OBJ" --headers Content-Type=application/json \
  --body "{\"api\": {\"preAuthorizedApplications\": [{\"appId\": \"$AZCLI\", \"delegatedPermissionIds\": [\"$SCOPE_ID\"]}]}}"
az ad sp show --id "$APP" -o none 2>/dev/null || az ad sp create --id "$APP" -o none
spa
TENANT=$(az account show --subscription "$SUB" --query tenantId -o tsv)
printf 'AEGEANOPS_API_CLIENT_ID=%s\nAEGEANOPS_TENANT_ID=%s\n' "$APP" "$TENANT" > "$STATE/entra.env"
azd_set AEGEANOPS_API_CLIENT_ID "$APP"; azd_set AEGEANOPS_TENANT_ID "$TENANT"
echo "app registration $NAME ready (scope api://<client id>/Faults.ReadWrite; IDs in .azure/$ENV_NAME/entra.env)"
