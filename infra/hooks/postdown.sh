#!/usr/bin/env bash
# azd: after `azd down`, delete the API's Entra app registration (it isn't in the resource group).
exec "$(dirname "$0")/../../scripts/entra-app.sh" delete
