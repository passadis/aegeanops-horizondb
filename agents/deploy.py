"""Package, deploy and invoke the two hosted agents from source (Python 3.13, bundled wheels; ADR 0004).

  python agents/deploy.py package                 # Linux cp313 wheels + agent code -> $BUILD_DIR/<agent>.zip
  python agents/deploy.py deploy  [fault-desk|parts|all]
  python agents/deploy.py identities              # writes .azure/<env>/agents.env (principal IDs for the role mapping)
  python agents/deploy.py invoke  fault-desk '{"fault_id": 606}'
  python agents/deploy.py delete  [fault-desk|parts|all]

Settings come from scripts/azenv.py (azd environment, or the script state in .azure/<env>/). No secrets: Entra tokens only.
Promoted from spikes/04-agent-db/agents.py (not imported from there).
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import subprocess
import sys
import time
import zipfile

import requests
from azure.identity import AzureCliCredential

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO / "scripts"))
import azenv  # noqa: E402

STATE = azenv.state_dir()
API_V = "v1"
CRED = AzureCliCredential()
AGENTS = {
    "fault-desk": {"dir": "fault_desk", "pguser": "agent-fault-desk", "group": "agent_read", "env": "AGENT_READ_OID"},
    "parts": {"dir": "parts", "pguser": "agent-parts", "group": "agent_propose", "env": "AGENT_PROPOSE_OID"},
}


def core(key: str) -> str:
    return azenv.get(key)


def pghost() -> str:
    return azenv.get("AEGEANOPS_PGHOST")


def ep() -> str:
    return core("AEGEANOPS_FOUNDRY_PROJECT_ENDPOINT").rstrip("/")


def hdr() -> dict:
    return {"Authorization": f"Bearer {CRED.get_token('https://ai.azure.com/.default').token}", "Accept": "application/json"}


def build_dir() -> pathlib.Path:
    d = pathlib.Path(os.environ.get("BUILD_DIR", STATE / "build"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def package() -> None:
    pkgs = build_dir() / "packages"
    req = HERE / "requirements.txt"
    stamp = pkgs / ".req-sha"
    sha = hashlib.sha256(req.read_bytes()).hexdigest()
    if not stamp.exists() or stamp.read_text() != sha:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(req), "--target", str(pkgs), "--upgrade",
                        "--python-version", "3.13", "--implementation", "cp", "--only-binary=:all:",
                        "--platform", "manylinux2014_x86_64", "--platform", "manylinux_2_28_x86_64",
                        "--platform", "manylinux_2_34_x86_64"], check=True)
        stamp.write_text(sha)
    for name, a in AGENTS.items():
        z = build_dir() / f"{name}.zip"
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.write(HERE / a["dir"] / "main.py", "main.py")
            zf.write(HERE / "common" / "aegean_agent.py", "aegean_agent.py")
            zf.write(req, "requirements.txt")
            for f in sorted(pkgs.rglob("*")):
                if f.is_file() and "__pycache__" not in f.parts and f.name != ".req-sha":
                    zf.write(f, pathlib.Path("packages") / f.relative_to(pkgs))
        print(f"{z.name} {z.stat().st_size / 1e6:.1f} MB sha256 {hashlib.sha256(z.read_bytes()).hexdigest()[:12]}")


def definition(name: str) -> dict:
    a = AGENTS[name]
    return {
        "description": f"AegeanOps {name} agent (database role {a['group']})",
        "definition": {
            "kind": "hosted",
            "protocol_versions": [{"protocol": "invocations", "version": "2.0.0"}],
            "cpu": "0.5", "memory": "1Gi",
            "code_configuration": {"runtime": "python_3_13", "entry_point": ["python", "main.py"], "dependency_resolution": "bundled"},
            "session_configuration": {"idle_timeout_seconds": 300},
            "environment_variables": {
                "PYTHONNOUSERSITE": "1",
                "PGHOST": pghost(), "PGUSER": a["pguser"], "PGDATABASE": "postgres",
                "AEGEANOPS_CHAT_DEPLOYMENT": core("AEGEANOPS_CHAT_DEPLOYMENT"),
            },
        },
    }


def deploy(which: str = "all") -> None:
    for name in (AGENTS if which == "all" else [which]):
        z = (build_dir() / f"{name}.zip").read_bytes()
        meta = json.dumps(definition(name))
        exists = requests.get(f"{ep()}/agents/{name}?api-version={API_V}", headers=hdr(), timeout=60).status_code == 200
        h = hdr() | {"x-ms-code-zip-sha256": hashlib.sha256(z).hexdigest()}
        url = f"{ep()}/agents/{name}/versions?api-version={API_V}" if exists else f"{ep()}/agents?api-version={API_V}"
        if not exists:
            h["x-ms-agent-name"] = name
        t0 = time.time()
        r = requests.post(url, headers=h, files=[("metadata", (None, meta, "application/json")),
                                                 ("code", (f"{name}.zip", z, "application/zip"))], timeout=600)
        body = r.json() if r.content else {}
        print(f"{name}: POST {'version' if exists else 'create'} -> {r.status_code} in {time.time() - t0:.1f}s")
        if r.status_code >= 300:
            print(json.dumps(body, indent=1)[:3000])
            sys.exit(1)
        version = body.get("version") or ((body.get("versions") or {}).get("latest") or {}).get("version")
        while True:
            v = requests.get(f"{ep()}/agents/{name}/versions/{version}?api-version={API_V}", headers=hdr(), timeout=60).json()
            if v.get("status") in ("active", "failed"):
                break
            time.sleep(10)
        print(f"{name}: v{version} {v.get('status')} after {time.time() - t0:.0f}s")
        if v.get("status") == "failed":
            print(json.dumps(v.get("error"), indent=1)[:3000])
            sys.exit(1)
    identities()


def identities() -> None:
    lines = []
    for name, a in AGENTS.items():
        r = requests.get(f"{ep()}/agents/{name}?api-version={API_V}", headers=hdr(), timeout=60)
        if r.status_code != 200:
            continue
        oid = (r.json().get("instance_identity") or {}).get("principal_id")
        if oid:
            lines.append(f"{a['env']}={oid}")
            print(f"{name}: identity ...{oid[-4:]} -> {a['pguser']} ({a['group']})")
    (STATE / "agents.env").write_text("\n".join(lines) + "\n")


def invoke(name: str, body: str = "{}", session: str = "") -> dict:
    q = f"api-version={API_V}" + (f"&agent_session_id={session}" if session else "")
    h = hdr() | {"Content-Type": "application/json"}
    t0 = time.time()
    r = requests.post(f"{ep()}/agents/{name}/endpoint/protocols/invocations?{q}", headers=h, data=body, timeout=600)
    dt = time.time() - t0
    try:
        out = r.json()
    except ValueError:
        out = {"raw": r.text[:2000]}
    out["_http"] = r.status_code
    out["_e2e_s"] = round(dt, 3)
    out["_session"] = r.headers.get("x-agent-session-id", "")
    print(json.dumps(out, indent=1, default=str)[:6000])
    return out


def delete(which: str = "all") -> None:
    for name in (AGENTS if which == "all" else [which]):
        r = requests.delete(f"{ep()}/agents/{name}?api-version={API_V}&force=true", headers=hdr(), timeout=120)
        print("delete", name, r.status_code)


if __name__ == "__main__":
    cmd, *args = sys.argv[1:]
    {"package": package, "deploy": deploy, "identities": identities, "invoke": invoke, "delete": delete}[cmd](*args)
