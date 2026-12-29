#!/usr/bin/env bash
# azd: db layer postprovision. azd has deployed infra/db; db-up.sh does the rest (parameter group attach and restart,
# migrations, seed, pipeline output from the committed snapshot, indexes, identity mapping, API PGHOST).
source "$(dirname "$0")/../../scripts/_common.sh"
azd_set AEGEANOPS_CLUSTER_EXISTS true   # for the next `azd provision` (parameters are read before any db hook)
SKIP_DEPLOY=1 exec "$REPO/scripts/db-up.sh"
