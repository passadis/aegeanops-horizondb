"""db layer post-provision hook (idempotent). Promoted from spikes/01-provision/hook.py.

Steps Bicep can't express in HorizonDB 2026-10-01-preview:
  1. Log in with an Entra token (no password anywhere). The app database is `postgres`:
     AI Model Management registers its managed models only there (BLOG_NOTES 2026-12-28).
  2. Attach the custom parameter group to the pool (not accepted at pool creation).
  3. Make sure the server runs with it: static parameters (shared_preload_libraries, pg_durable.database,
     cron.database_name) need a restart. Attaching a new group usually restarts the pool by itself; the hook waits
     for that, checks the live values with SHOW (syncStatus alone has read InSync too early), and restarts if needed.
  4. Verify with SHOW; exit 1 if the preload or allow list is missing.

Every step prints elapsed seconds so results can go into docs/BLOG_NOTES.md.
Run:  python infra/hooks/db_postprovision.py --rg rg-aegeanops-m4-swc --cluster hdb-aegeanops-m4 --pool hdb-aegeanops-m4-pool --user <UPN>
Prints the writer FQDN on the last line as `host=<fqdn>`.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

import psycopg
from azure.identity import AzureCliCredential

API = "2026-10-01-preview"
APP_DB = "postgres"
# Pin the subscription explicitly; the az CLI default can change under us (BLOG_NOTES 2026-12-28).
SUBSCRIPTION = os.environ.get("AZ_SUBSCRIPTION", "")
# Token audience: HorizonDB docs don't state it (BLOG_NOTES 2026-12-28). Tried in order; the first that logs in wins.
AUDIENCES = [
    "https://ossrdbms-aad.database.windows.net/.default",
    "https://horizondb.azure.com/.default",
]


def az(*args: str) -> dict | None:
    out = subprocess.run(["az", *args, "-o", "json"], capture_output=True, text=True, shell=sys.platform == "win32")
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip())
    return json.loads(out.stdout) if out.stdout.strip() else None


def subscription_id() -> str:
    args = ["account", "show", "--query", "id"] + (["--subscription", SUBSCRIPTION] if SUBSCRIPTION else [])
    return az(*args)


def arm(method: str, url: str, body: dict | None = None) -> dict | None:
    args = ["rest", "--method", method, "--url", url]
    if body is not None:
        args += ["--body", json.dumps(body), "--headers", "Content-Type=application/json"]
    return az(*args)


def wait(pred, what: str, timeout: int = 1800, every: int = 15):
    t0 = time.monotonic()
    while True:
        ok, state = pred()
        if ok:
            print(f"  {what}: {state} after {time.monotonic() - t0:.0f}s")
            return state
        if time.monotonic() - t0 > timeout:
            raise TimeoutError(f"{what}: still {state} after {timeout}s")
        time.sleep(every)


def connect(host: str, user: str, dbname: str) -> tuple[psycopg.Connection, str]:
    cred = AzureCliCredential()
    errors = []
    for aud in AUDIENCES:
        token = cred.get_token(aud).token
        try:
            conn = psycopg.connect(host=host, port=5432, dbname=dbname, user=user, password=token,
                                   sslmode="require", autocommit=True, connect_timeout=20,
                                   application_name="aegeanops-db-hook")
            return conn, aud
        except psycopg.OperationalError as e:
            errors.append(f"{aud}: {str(e).strip()}")
    raise RuntimeError("Entra login failed for all audiences:\n" + "\n".join(errors))


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--rg", required=True)
    p.add_argument("--cluster", required=True)
    p.add_argument("--pool", required=True)
    p.add_argument("--host", help="Writer FQDN; read from the pool if omitted")
    p.add_argument("--user", required=True, help="Entra admin principal name (UPN)")
    a = p.parse_args()

    sub = subscription_id()
    base = (f"https://management.azure.com/subscriptions/{sub}/resourceGroups/{a.rg}"
            f"/providers/Microsoft.HorizonDb")
    pool_url = f"{base}/clusters/{a.cluster}/pools/{a.pool}?api-version={API}"
    pg_id = f"/subscriptions/{sub}/resourceGroups/{a.rg}/providers/Microsoft.HorizonDb/parameterGroups/{a.cluster}-pg17"

    pool = arm("GET", pool_url)
    props = pool["properties"]
    # Pools and clusters carry no FQDN; the endpoints child collection does.
    host = a.host
    if not host:
        eps = arm("GET", f"{base}/clusters/{a.cluster}/endpoints?api-version={API}")["value"]
        host = next(e["properties"]["fullyQualifiedDomainName"] for e in eps if e["properties"]["role"] == "ReadWrite")

    # 1. Entra login
    t0 = time.monotonic()
    conn, aud = connect(host, a.user, APP_DB)
    print(f"[1] Entra login OK with audience {aud} in {time.monotonic() - t0:.1f}s")
    conn.close()

    # 2. Attach custom parameter group
    current = (props.get("parameterGroup") or {}).get("parameterGroupResourceId", "")
    if current.lower() != pg_id.lower():
        t0 = time.monotonic()
        body = {"properties": {"parameterGroup": {"parameterGroupResourceId": pg_id, "applyMethod": "PendingReboot"}}}
        try:
            arm("PATCH", pool_url, body)
            how = "PATCH"
        except RuntimeError as e:
            print(f"    PATCH refused: {e}")
            full = {"location": pool.get("location"), "properties": {**props, **body["properties"]}}
            for ro in ("provisioningState", "state", "fullyQualifiedDomainName"):
                full["properties"].pop(ro, None)
            arm("PUT", pool_url, full)
            how = "PUT"
        print(f"[2] attached {pg_id.rsplit('/', 1)[-1]} via {how} in {time.monotonic() - t0:.0f}s")
        attached_now = True
    else:
        print("[2] custom parameter group already attached")
        attached_now = False

    def sync():
        pg = (arm("GET", pool_url)["properties"].get("parameterGroup") or {})
        s = pg.get("syncStatus", "?")
        return s in ("PendingReboot", "InSync", "FailedToApply"), s

    def applied():
        v = live(host, a.user)
        return v is not None and is_applied(v), ("applied" if v and is_applied(v) else "not yet")

    # 3. Judge by what the server runs (SHOW), not by syncStatus alone: on 2026-12-30 (Codespaces) the first GET after
    # the attach said InSync after 1 s while the server still ran the default group, so the restart was skipped and
    # migration 0001 failed with `extension "pg_textsearch" is not allow-listed`. Attaching a different group usually
    # restarts the pool by itself (134 s on 2026-12-28), so wait for that first, then restart if it didn't happen.
    status = wait(sync, "syncStatus after attach")
    if not applied()[0]:
        if attached_now and status != "PendingReboot":
            try:
                wait(applied, "server values after the service's own restart", timeout=600, every=20)
            except TimeoutError as e:
                print(f"    {e}")
        if not applied()[0]:
            t0 = time.monotonic()
            restart_url = f"{base}/clusters/{a.cluster}/pools/{a.pool}/restart?api-version={API}"
            for attempt in range(1, 7):   # the service may still be busy with its own update (ClusterNotReady)
                try:
                    arm("POST", restart_url)
                    break
                except RuntimeError as e:
                    if attempt == 6:
                        raise
                    print(f"    restart refused (attempt {attempt}): {str(e)[:200]}")
                    time.sleep(60)
            wait(lambda: (lambda s: (s in ("InSync", "FailedToApply"), s))(sync()[1]), "syncStatus after restart")
            try:
                wait(applied, "server values after restart", timeout=900, every=20)
            except TimeoutError:
                pass
            print(f"[3] restart + apply took {time.monotonic() - t0:.0f}s")
    else:
        print(f"[3] no restart needed (syncStatus={status}, server values applied)")

    # 4. Verify
    v = live(host, a.user)
    for name, val in (v or {}).items():
        print(f"[4] {name} = {val}")
    if not (v and is_applied(v)):
        print("    parameter group did not apply: the server is not running with the custom preload and allow lists")
        return 1
    print(f"host={host}")
    return 0


PRELOAD = {"pg_durable", "age", "pg_textsearch", "pg_cron"}   # infra/db/main.bicep, the parameter group
ALLOW = {"vector", "pg_diskann", "azure_ai", "pg_durable", "age", "pg_textsearch", "pg_cron"}


def live(host: str, user: str) -> dict[str, str] | None:
    """The values the server runs with, or None while it can't be reached (for example during a restart)."""
    try:
        conn, _ = connect(host, user, APP_DB)
    except (RuntimeError, psycopg.Error):
        return None
    vals = {}
    with conn:
        vals["postmaster start"] = str(conn.execute("select pg_postmaster_start_time()").fetchone()[0])
        for name in ("shared_preload_libraries", "azure.extensions", "pg_durable.database", "cron.database_name"):
            try:
                vals[name] = conn.execute(f"SHOW {name}").fetchone()[0]
            except psycopg.Error as e:
                vals[name] = f"ERROR {str(e).strip()}"
    return vals


def is_applied(v: dict[str, str]) -> bool:
    items = lambda s: {x.strip() for x in s.split(",")}
    return PRELOAD <= items(v["shared_preload_libraries"]) and ALLOW <= items(v["azure.extensions"])


if __name__ == "__main__":
    sys.exit(main())
