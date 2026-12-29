"""Map Entra service principals to database group roles (ADR 0002, ADR 0004). Idempotent.

  python infra/hooks/map_identities.py --host <rw fqdn> --user <entra admin UPN> \
      --map id-aegeanops-api=<principal id>=api_writer [--map <login role>=<principal id>=<group> ...]

For each mapping, in database `postgres` (the only one with pgaadauth_*):
  1. create the login role with pgaadauth_create_principal_with_oid(..., 'service', false, false, <tenant>, false):
     validation on, never skipped here;
  2. grant it exactly one NOLOGIN group role and revoke any other group membership;
  3. revoke the admin's automatic membership in the new login role (a side effect of step 1, BLOG_NOTES 2026-12-28);
  4. list it in ops.service_principals, so the approval functions refuse it as an approver (0014).
Principal IDs are not printed; only their last 4 characters.
"""
from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent.parent / "db"))
import migrate  # noqa: E402

GROUPS = {"api_writer", "agent_read", "agent_propose"}


def tenant_id() -> str:
    sys.path.insert(0, str(HERE.parent.parent / "scripts"))
    import azenv
    out = subprocess.run(["az", "account", "show", "--subscription", azenv.subscription(), "--query", "tenantId", "-o", "tsv"], capture_output=True,
                         text=True, shell=sys.platform == "win32", check=True)
    return out.stdout.strip()


def map_one(c, login: str, oid: str, group: str, tenant: str) -> None:
    if group not in GROUPS:
        raise SystemExit(f"{group} is not an application group role")
    if c.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (login,)).fetchone():
        print(f"{login}: exists")
    else:
        c.execute("SELECT * FROM pg_catalog.pgaadauth_create_principal_with_oid(%s, %s, 'service', false, false, %s, false)",
                  (login, oid, tenant))
        print(f"{login}: created for principal ...{oid[-4:]}")
    q = lambda s: '"' + s.replace('"', '""') + '"'  # noqa: E731
    others = [r[0] for r in c.execute("""SELECT g.rolname FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid
                                          JOIN pg_roles u ON u.oid = m.member WHERE u.rolname = %s""", (login,)).fetchall()]
    for g in others:
        if g != group:
            c.execute(f"REVOKE {q(g)} FROM {q(login)}")
            print(f"{login}: revoked {g}")
    if group not in others:
        c.execute(f"GRANT {q(group)} TO {q(login)}")
    me = c.execute("SELECT current_user").fetchone()[0]
    if c.execute("""SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.roleid JOIN pg_roles u ON u.oid = m.member
                     WHERE r.rolname = %s AND u.rolname = %s""", (login, me)).fetchone():
        c.execute(f"REVOKE {q(login)} FROM {q(me)}")
        print(f"{login}: revoked admin membership")
    # Record it as a service identity: approve/decide refuse any approver listed here (0014).
    c.execute("SET ROLE ops_owner")
    c.execute("""INSERT INTO ops.service_principals (role_name, object_id, group_role) VALUES (%s, %s, %s)
                 ON CONFLICT (role_name) DO UPDATE SET object_id = EXCLUDED.object_id, group_role = EXCLUDED.group_role,
                                                       mapped_at = now()""", (login, oid, group))
    c.execute("RESET ROLE")
    print(f"{login}: member of {group} only; listed in ops.service_principals")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--host", required=True)
    p.add_argument("--user", required=True)
    p.add_argument("--map", action="append", default=[], help="login=principalId=group")
    a = p.parse_args()
    c = migrate.connect(a.host, a.user)
    c.autocommit = True
    tenant = tenant_id()
    for m in a.map:
        login, oid, group = m.split("=")
        map_one(c, login, oid, group, tenant)
    return 0


if __name__ == "__main__":
    sys.exit(main())
