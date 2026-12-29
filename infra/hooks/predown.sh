#!/usr/bin/env bash
# azd down deletes the whole resource group in one call, and two things block that: the private endpoints block the
# HorizonDB cluster delete, and the network-injected Foundry account holds its subnet until it is purged. Remove both
# sides in order first; azd then deletes what is left.
set -euo pipefail
D="$(cd "$(dirname "$0")/../../scripts" && pwd)"
"$D/db-down.sh"
"$D/core-down.sh"
