"""Database access as the API's managed identity (mapped to api_writer by infra/hooks/map_identities.py).

No password, no connection string with a credential: each new connection gets a fresh Entra token. In Container
Apps, DefaultAzureCredential uses the user-assigned identity named by AZURE_CLIENT_ID; locally, the az CLI login.
Connections are recycled before the token's hour runs out.
"""
from __future__ import annotations

import os
from functools import lru_cache

import psycopg
from azure.identity import DefaultAzureCredential
from psycopg_pool import ConnectionPool

AUDIENCE = "https://ossrdbms-aad.database.windows.net/.default"  # measured to work for HorizonDB (BLOG_NOTES 2026-12-28)


@lru_cache
def _credential() -> DefaultAzureCredential:
    return DefaultAzureCredential(exclude_interactive_browser_credential=True)


class EntraConnection(psycopg.Connection):
    @classmethod
    def connect(cls, conninfo: str = "", **kwargs):  # type: ignore[override]
        kwargs["password"] = _credential().get_token(AUDIENCE).token
        return super().connect(conninfo, **kwargs)


@lru_cache
def pool() -> ConnectionPool:
    return ConnectionPool(
        connection_class=EntraConnection,
        kwargs={
            "host": os.environ["AEGEANOPS_PGHOST"], "port": 5432, "dbname": "postgres",
            "user": os.environ["AEGEANOPS_PGUSER"], "sslmode": "require", "connect_timeout": 15,
            "application_name": "aegeanops-api", "keepalives": 1, "keepalives_idle": 30,
        },
        min_size=0, max_size=int(os.environ.get("AEGEANOPS_POOL_MAX", "5")),
        max_lifetime=45 * 60, max_idle=10 * 60, open=False, check=ConnectionPool.check_connection,
    )
