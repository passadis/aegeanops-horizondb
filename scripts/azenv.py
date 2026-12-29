"""One place to resolve deployment settings, for the shell scripts, the hooks and the Python tools.

The environment name is AZURE_ENV_NAME (set by azd), else AEGEANOPS_ENV, else "m4" (the environment these scripts
were developed in). A value is looked up, in order, in:
  1. the process environment (azd exports its .env into every hook);
  2. the script state in .azure/<env>/: core-outputs.json, db-outputs.json, then the db, entra and agents .env files;
  3. azd's own .azure/<env>/.env (Bicep outputs land there after `azd provision`).
Nothing here is secret: names, IDs, endpoints.

  python scripts/azenv.py get KEY [default]
  python scripts/azenv.py env-name | state-dir
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[1]


def env_name() -> str:
    return os.environ.get("AZURE_ENV_NAME") or os.environ.get("AEGEANOPS_ENV") or "m4"


def state_dir() -> pathlib.Path:
    return REPO / ".azure" / env_name()


def _dotenv(path: pathlib.Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"')
    return out


def _outputs(path: pathlib.Path) -> dict[str, str]:
    if not path.exists():
        return {}
    return {k.upper(): str(v.get("value", "")) for k, v in json.loads(path.read_text(encoding="utf-8")).items()}  # az alters case


def get(key: str, default: str | None = None) -> str:
    if os.environ.get(key):
        return os.environ[key]
    s = state_dir()
    for source in (_outputs(s / "core-outputs.json"), _outputs(s / "db-outputs.json"),
                   _dotenv(s / "db.env"), _dotenv(s / "entra.env"), _dotenv(s / "agents.env"), _dotenv(s / ".env")):
        v = source.get(key) or source.get(key.upper())
        if v:
            return v
    if default is not None:
        return default
    raise SystemExit(f"{key} not set: run the deployment first (azd up, or scripts/core-up.sh and scripts/db-up.sh)")


def subscription() -> str:
    """The subscription is always explicit (the az default drifted once): azd's, else AZ_SUBSCRIPTION."""
    sub = os.environ.get("AZURE_SUBSCRIPTION_ID") or os.environ.get("AZ_SUBSCRIPTION") or get("AZURE_SUBSCRIPTION_ID", "")
    if not sub:
        raise SystemExit("set AZ_SUBSCRIPTION (name or ID), or run through azd, which sets AZURE_SUBSCRIPTION_ID")
    return sub


if __name__ == "__main__":
    cmd, *args = sys.argv[1:] or ["env-name"]
    if cmd == "get":
        print(get(args[0], args[1] if len(args) > 1 else None))
    elif cmd == "env-name":
        print(env_name())
    elif cmd == "state-dir":
        print(state_dir().as_posix())
    elif cmd == "subscription":
        print(subscription())
    else:
        raise SystemExit(__doc__)
