#!/usr/bin/env bash
# azd: core layer preprovision, the first hook of `azd up`. Checks the region and the HorizonDB resource provider,
# tags the resource group, creates the API's Entra app registration (no secret), and sets the values the db layer
# reads. They must be set here: set in the db layer's own preprovision hook they came too late (measured 2026-12-29:
# "initializing layer provision-db: missing required inputs").
# Idempotent.
# Resource names carry a 3-character random suffix (aegean<xyz>), chosen once for a new azd environment and kept in
# it, so reruns reuse the same names. An environment that already recorded a cluster name (made before the suffix
# existed) keeps its names. The core layer reads its parameters after this hook (measured 2026-12-30: the first core
# deployment received the app registration this hook creates), so the core Bicep gets the suffix on the first run.
if [ -n "${AZURE_ENV_NAME:-}" ] && [ -z "${AEGEANOPS_SUFFIX:-}" ] && [ -z "${AEGEANOPS_CLUSTER_NAME:-}" ]; then
  C=abcdefghijklmnopqrstuvwxyz0123456789; AEGEANOPS_SUFFIX=${C:RANDOM%26:1}${C:RANDOM%36:1}${C:RANDOM%36:1}
  azd env set AEGEANOPS_SUFFIX "$AEGEANOPS_SUFFIX" >/dev/null; export AEGEANOPS_SUFFIX
  echo "resource names use the suffix '$AEGEANOPS_SUFFIX' (aegean$AEGEANOPS_SUFFIX), kept in this azd environment"
fi
source "$(dirname "$0")/../../scripts/_common.sh"
if [ "$LOCATION" != swedencentral ]; then
  echo "AegeanOps is tested in Sweden Central only (HorizonDB, MAI speech, hosted agents and the managed models are all"
  echo "listed there). Run: azd env set AZURE_LOCATION swedencentral"; exit 1
fi
# Microsoft.App and Microsoft.ContainerService: required by the Foundry agent network injection (Learn: Set up private
# networking for Foundry Agent Service, troubleshooting). Usually registered already; HorizonDB usually isn't.
# The hooks call the Azure CLI, which has its own sign-in: `azd auth login` doesn't cover it.
if ! ERR=$(az account show --subscription "$SUB" --query id -o tsv 2>&1 >/dev/null); then
  echo "The Azure CLI can't use subscription $SUB. The hooks need their own sign-in (azd auth login isn't enough):"
  echo "  az login    (add --tenant <tenant ID> if the subscription is in another tenant), then re-run azd up"
  echo "Azure CLI said: $ERR"; exit 1
fi
# The API image is built locally after provisioning (about an hour in): fail now rather than then.
docker info >/dev/null 2>&1 || { echo "Docker isn't running. Start Docker Desktop (or the Docker daemon), then re-run azd up."; exit 1; }
MISSING=""
for NS in Microsoft.HorizonDb Microsoft.App Microsoft.ContainerService; do
  ST=$(az provider show --subscription "$SUB" -n "$NS" --query registrationState -o tsv 2>"$STATE/az-provider.err") || {
    echo "az provider show $NS failed: $(cat "$STATE/az-provider.err")"; exit 1; }
  ST=${ST%$'\r'}   # az on Windows can end lines with CRLF
  [ "$ST" = Registered ] || MISSING="$MISSING $NS"
done
if [ -n "$MISSING" ]; then
  echo "Resource providers not registered in this subscription:$MISSING. Register them once (free), then re-run:"
  for NS in $MISSING; do echo "  az provider register --namespace $NS --subscription \"$SUB\" --wait"; done; exit 1
fi
if [ -z "${AZURE_RESOURCE_GROUP:-}" ]; then azd_set AZURE_RESOURCE_GROUP "$RG"; fi
az group create --subscription "$SUB" -n "$RG" -l "$LOCATION" \
  --tags project=aegeanops purpose=demo expires="$EXPIRES" azd-env-name="$ENV_NAME" -o none
echo "resource group $RG ready"
if az resource show --subscription "$SUB" -g "$RG" -n "$CLUSTER" --resource-type Microsoft.HorizonDb/clusters --query id -o none 2>/dev/null; then
  EXISTS=true; else EXISTS=false; fi
azd_set AEGEANOPS_CLUSTER_NAME "$CLUSTER"
azd_set AEGEANOPS_CLUSTER_EXISTS "$EXISTS"
azd_set AEGEANOPS_ADMIN_UPN "$(me upn)"
azd_set AEGEANOPS_CLIENT_IP "$(curl -s https://api.ipify.org)"   # the only address the HorizonDB firewall lets in
echo "db layer inputs set: cluster $CLUSTER (exists: $EXISTS); firewall opened for this machine's public IP"
"$REPO/scripts/entra-app.sh"
