"""Apply db/<stage>/NNNN_*.sql in order, as the Entra admin, with an Entra token. No passwords.

  python db/migrate.py --host <rw fqdn> --user <admin principal name> migrations
  python db/migrate.py ... pipelines        # after the reference data is loaded (data/load.py seed)
  python db/migrate.py ... post_seed        # after the initial pipeline run (indexes)
  python db/migrate.py ... migrations --force   # re-run every file (idempotency check); records new checksums

Each file runs in one transaction and is recorded in meta.schema_migrations with its SHA-256. A file that changed
after it was applied is refused unless --force is given: migrations are append-only, like BLOG_NOTES.
"""
from __future__ import annotations

import argparse
import hashlib
import pathlib
import sys
import time

import psycopg
from azure.identity import DefaultAzureCredential

DB_DIR = pathlib.Path(__file__).resolve().parent
STAGES = ("migrations", "pipelines", "post_seed")
AUDIENCE = "https://ossrdbms-aad.database.windows.net/.default"


def connect(host: str, user: str, dbname: str = "postgres") -> psycopg.Connection:
    token = DefaultAzureCredential(exclude_interactive_browser_credential=True).get_token(AUDIENCE).token
    return psycopg.connect(host=host, dbname=dbname, user=user, password=token, sslmode="require",
                           connect_timeout=20, application_name="aegeanops-migrate",
                           # A dead connection must fail fast, not hang: on 2026-12-28 a poll connection hung for
                           # ~77 min after the pipeline run had finished (BLOG_NOTES).
                           keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=3)


def ensure_meta(c: psycopg.Connection) -> None:
    with c.transaction():
        c.execute("CREATE SCHEMA IF NOT EXISTS meta")
        c.execute("""CREATE TABLE IF NOT EXISTS meta.schema_migrations (
                       stage text NOT NULL, filename text NOT NULL, sha256 text NOT NULL,
                       applied_at timestamptz NOT NULL DEFAULT now(), duration_ms integer NOT NULL,
                       PRIMARY KEY (stage, filename))""")


def apply(c: psycopg.Connection, stage: str, force: bool = False) -> list[tuple[str, str, float]]:
    ensure_meta(c)
    done = dict(c.execute("SELECT filename, sha256 FROM meta.schema_migrations WHERE stage = %s", (stage,)).fetchall())
    results = []
    for f in sorted((DB_DIR / stage).glob("[0-9][0-9][0-9][0-9]_*.sql")):
        sql = f.read_text(encoding="utf-8")
        sha = hashlib.sha256(sql.encode()).hexdigest()
        if f.name in done and not force:
            if done[f.name] != sha:
                raise SystemExit(f"{stage}/{f.name} changed after it was applied (sha {done[f.name][:12]} -> {sha[:12]}). "
                                 "Add a new migration instead, or re-run with --force in a throwaway cluster.")
            results.append((f.name, "skipped", 0.0))
            continue
        t0 = time.perf_counter()
        with c.transaction():
            c.execute(sql)
            c.execute("RESET ROLE")
            ms = int((time.perf_counter() - t0) * 1000)
            c.execute("""INSERT INTO meta.schema_migrations (stage, filename, sha256, duration_ms) VALUES (%s, %s, %s, %s)
                         ON CONFLICT (stage, filename) DO UPDATE SET sha256 = EXCLUDED.sha256, applied_at = now(),
                         duration_ms = EXCLUDED.duration_ms""", (stage, f.name, sha, ms))
        results.append((f.name, "applied", ms / 1000))
    return results


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--host", required=True)
    p.add_argument("--user", required=True, help="Entra admin principal name")
    p.add_argument("stage", choices=STAGES)
    p.add_argument("--force", action="store_true")
    a = p.parse_args()
    with connect(a.host, a.user) as c:
        c.autocommit = True  # each file gets its own explicit transaction
        for name, state, secs in apply(c, a.stage, a.force):
            print(f"{a.stage}/{name}: {state}" + (f" in {secs:.2f}s" if state == "applied" else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
