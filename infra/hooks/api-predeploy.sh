#!/usr/bin/env bash
# Before azd deploys the API image: point the API's ingress at 8000, the port the API listens on. The Bicep gives the
# placeholder image port 80 on the first provision. If the port changes after the deploy instead, the new revision has
# already failed its startup probes on 80 (ActivationFailed, measured 2026-12-29), and neither the port change nor a
# revision restart brings it back; only a new revision does. An ingress change creates no revision. Idempotent.
source "$(dirname "$0")/../../scripts/_common.sh"
P=$(az containerapp show --subscription "$SUB" -g "$RG" -n ca-aegeanops-api --query properties.configuration.ingress.targetPort -o tsv)
if [ "$P" != 8000 ]; then
  az containerapp ingress update --subscription "$SUB" -g "$RG" -n ca-aegeanops-api --target-port 8000 -o none
  echo "api ingress port $P -> 8000"
fi
