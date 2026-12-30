# Shared settings for scripts/*.sh and infra/hooks/*.sh. Sourced, not run.
# Works two ways: inside azd hooks (azd exports AZURE_ENV_NAME, AZURE_SUBSCRIPTION_ID, AZURE_LOCATION, outputs), or
# standalone with AZ_SUBSCRIPTION (name or ID) and optionally AEGEANOPS_ENV (default m4). Needs: az login.
# The deploying user's object ID and UPN come from `az ad signed-in-user show`, or from ME_JSON
# ({"oid":..., "upn":...}, kept outside the repo) when set.
set -euo pipefail
export MSYS_NO_PATHCONV=1
# Git Bash starts a script's #! interpreter with the script's POSIX path, which MSYS_NO_PATHCONV=1 leaves unconverted.
# A pip-installed Azure CLI (Scripts\az, first line "#!C:\Python313\python.exe") then fails with "can't open file
# 'C:\\c\\Python313\\Scripts\\az'" (2026-12-31, second PC). Run it as <that python> -m azure.cli instead.
# The MSI's az (Microsoft SDKs\Azure\CLI2\wbin\az) is a bash script and needs nothing.
case "$(uname -s)" in MINGW*|MSYS*)
  if AZBIN=$(command -v az 2>/dev/null); then
    AZHEAD=$(head -n 1 "$AZBIN" 2>/dev/null) || AZHEAD=""
    AZHEAD=${AZHEAD%$'\r'}
    case "$AZHEAD" in
      '#!'*[Pp]ython*)
        AZPY=${AZHEAD#\#!}; AZPY=${AZPY#\"}; AZPY=${AZPY%%\"*}; AZPY=$(cygpath -u "$AZPY")
        az() { "$AZPY" -m azure.cli "$@"; } ;;
    esac
  fi ;;
esac
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && (pwd -W 2>/dev/null || pwd))   # C:/... on Git Bash: az is a Windows program
# Python with requirements-dev.txt installed: $PY, else the repo's .venv, else python on PATH (the dev container).
if [ -n "${PY:-}" ]; then PYI=$PY
elif [ -x "$REPO/.venv/Scripts/python.exe" ]; then PYI="$REPO/.venv/Scripts/python.exe"
elif [ -x "$REPO/.venv/bin/python" ]; then PYI="$REPO/.venv/bin/python"
else PYI=python; fi
"$PYI" -c "import psycopg, requests" 2>/dev/null || {
  echo "$PYI lacks the Python packages: python -m venv .venv, then .venv/bin/pip install -r requirements-dev.txt" >&2; exit 1; }
azenv() { "$PYI" -I "$REPO/scripts/azenv.py" "$@"; }
ENV_NAME=$(azenv env-name)
SUB=$(azenv subscription); export AZ_SUBSCRIPTION=$SUB   # always explicit: the az default drifted on 2026-12-28
# Name stem: "aegean" plus the environment's 3-character suffix (AEGEANOPS_SUFFIX, set once by the core preprovision
# hook for a new azd environment), else "aegeanops" (environments made before the suffix existed, and m4).
TOK=$(azenv get AEGEANOPS_SUFFIX "")
STEM=aegeanops; [ -n "$TOK" ] && STEM=aegean$TOK
RG=${AZURE_RESOURCE_GROUP:-${RG:-rg-$STEM-$ENV_NAME-swc}}
LOCATION=${AZURE_LOCATION:-swedencentral}
EXPIRES=${EXPIRES:-$(date -u -d '+30 days' +%F 2>/dev/null || date -u -v+30d +%F)}
CLUSTER=${CLUSTER:-hdb-$STEM-$ENV_NAME}
STATE=${STATE:-$(azenv state-dir)}         # gitignored: deployment outputs (no secrets) for the other scripts
mkdir -p "$STATE"
me() {  # me oid | me upn
  if [ -n "${ME_JSON:-}" ]; then "$PYI" -I -c "import json,os,sys;print(json.load(open(os.environ['ME_JSON']))[sys.argv[1]])" "$1"
  elif [ "$1" = oid ] && [ -n "${AZURE_PRINCIPAL_ID:-}" ]; then echo "$AZURE_PRINCIPAL_ID"
  elif [ "$1" = oid ]; then az ad signed-in-user show --query id -o tsv
  else az ad signed-in-user show --query userPrincipalName -o tsv; fi
}
redact() { sed -E 's/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/<id>/g'; }
ops() {  # per-resource timings of a deployment
  az deployment operation group list --subscription "$SUB" -g "$RG" -n "$1" \
    --query "[].{type:properties.targetResource.resourceType, name:properties.targetResource.resourceName, state:properties.provisioningState, duration:properties.duration, error:properties.statusMessage.error.code}" -o table | redact
}
out() { azenv get "$2"; }   # out <layer> <OUTPUT>: env var, script state or azd .env (scripts/azenv.py)
in_azd() { [ -n "${AZURE_ENV_NAME:-}" ] && command -v azd >/dev/null 2>&1; }
azd_set() { if in_azd; then azd env set "$1" "$2" >/dev/null; fi; }   # no-op outside azd
