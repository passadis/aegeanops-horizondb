"""Shared helpers for the live integration tests (no fixtures here; see conftest.py)."""
import os

import psycopg

HOST, USER = os.environ.get("AEGEANOPS_PGHOST"), os.environ.get("AEGEANOPS_PGUSER")
LIVE = bool(HOST and USER)
DENIED = "42501"
APP_ROLES = ("api_writer", "agent_read", "agent_propose")


def one(c, sql, params=()):
    return c.execute(sql, params).fetchone()


def as_role(c, role, sql, params=()):
    """Run sql as role inside a rolled-back transaction; return rows or the SQLSTATE."""
    try:
        with c.transaction(force_rollback=True):
            c.execute(f"SET LOCAL ROLE {role}")
            cur = c.execute(sql, params)
            return cur.fetchall() if cur.description else []
    except psycopg.Error as e:
        return e.sqlstate
