#!/usr/bin/env bash
# azd: core layer preprovision, the first hook of `azd up`. Checks the region and the HorizonDB resource provider,
# tags the resource group, creates the API's Entra app registration (no secret), and sets the values the db layer
# reads. They must be set here: azd resolves a layer's parameters when it initializes the layer, before that layer's
# own preprovision hook runs (measured 2026-12-29: "initializing layer provision-db: missing required inputs").
# Idempotent.
source "$(dirname "$0")/../../scripts/_common.sh"
if [ "$LOCATION" != swedencentral ]; then
  echo "AegeanOps is tested in Sweden Central only (HorizonDB, MAI speech, hosted agents and the managed models are all"
  echo "listed there). Run: azd env set AZURE_LOCATION swedencentral"; exit 1
fi
# Microsoft.App and Microsoft.ContainerService: required by the Foundry agent network injection (Learn: Set up private
# networking for Foundry Agent Service, troubleshooting). Usually registered already; HorizonDB usually isn't.
MISSING=""
for NS in Microsoft.HorizonDb Microsoft.App Microsoft.ContainerService; do
  ST=$(az provider show --subscription "$SUB" -n "$NS" --query registrationState -o tsv 2>/dev/null || echo NotFound)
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
